"""The compact track projection.

A full Spotify track object is ~100-200 tokens, most of it `available_markets`
(~180 country codes). The entire reason the script layer exists is to keep those
out of a context window. Everything that reads Spotify in this project projects
to `TrackRecord` at the boundary and passes TrackRecords from there on.

Serialized to TSV: one line per track.

Measured cost, on realistic data: ~127 chars, ~32 tokens per track by the
chars/4 heuristic. The original ~15-token target is not reachable while
keeping all nine fields -- the `spotify:track:` URI is 36 chars on its own, and
ISRC plus an ISO-8601 `added_at` add ~33 more. Roughly 70 chars per row are
irreducible identifiers. What the projection actually buys is a 4-6x cut
against full track objects (~150 tokens each, ~180 country codes of
`available_markets` among them), and that is the win worth having. Field
selection, not further compression, is the lever if a caller needs less: read
the TSV and drop columns.

Positions are 0-based throughout this project, matching Spotify's
`range_start` / `insert_before` / `position` parameters. Do not mix in 1-based
indexes anywhere.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, fields
from typing import Any, Iterable, Iterator, Sequence

__all__ = [
    "TrackRecord",
    "TSV_HEADER",
    "ARTIST_SEP",
    "to_tsv",
    "from_tsv",
    "estimate_tokens",
]

# Separator for the `artist_all` field inside a single TSV cell. Chosen for
# readability over strict round-trip fidelity: an artist name containing "; "
# will split wrong on re-parse. `artist_primary` is the authoritative
# single-artist field and is never ambiguous -- dedupe and matching use it.
ARTIST_SEP = "; "

# Anything a Spotify string field could contain that would corrupt a TSV row.
_TSV_KILLERS = {"\t": " ", "\r": " ", "\n": " "}


def _clean(value: Any) -> str:
    """Flatten a value to a single TSV-safe cell. None becomes empty string."""
    if value is None:
        return ""
    text = str(value)
    for bad, good in _TSV_KILLERS.items():
        text = text.replace(bad, good)
    return text.strip()


@dataclass(frozen=True, slots=True)
class TrackRecord:
    """One track in one playlist, projected down to what this project needs.

    Field order here IS the TSV column order. Do not reorder without
    regenerating every export -- `from_tsv` reads the header, but older files
    on disk will not.
    """

    uri: str
    title: str
    artist_primary: str
    artist_all: tuple[str, ...]
    album: str
    isrc: str | None
    added_at: str | None
    position: int
    duration_ms: int

    # ---- construction -------------------------------------------------

    @classmethod
    def from_playlist_item(
        cls, item: dict[str, Any], position: int
    ) -> TrackRecord | None:
        """Project one item from `GET /playlists/{id}/tracks`.

        `position` MUST be the item's absolute index in the playlist (the
        enumeration index across all pages), not a running counter of
        successfully-parsed items. Callers pass it explicitly so that skipping
        an unparseable item never shifts the positions of the tracks after it.

        Returns None when the item carries no resolvable track. This happens
        for tracks pulled from the catalog and, occasionally, for local files.
        A None return is not an error, but it is also not nothing: the caller
        must count these and report them, because a playlist containing
        unresolvable items cannot be safely rewritten with a full PUT.
        """
        track = item.get("track")
        if not isinstance(track, dict):
            return None

        uri = track.get("uri") or ""
        if not uri:
            return None

        artists = [
            name
            for name in (a.get("name") for a in track.get("artists") or [])
            if name
        ]
        album = (track.get("album") or {}).get("name") or ""
        isrc = (track.get("external_ids") or {}).get("isrc") or None

        return cls(
            uri=uri,
            title=_clean(track.get("name")),
            artist_primary=_clean(artists[0]) if artists else "",
            artist_all=tuple(_clean(a) for a in artists),
            album=_clean(album),
            isrc=_clean(isrc).upper() or None,
            added_at=_clean(item.get("added_at")) or None,
            position=position,
            duration_ms=int(track.get("duration_ms") or 0),
        )

    # ---- properties ---------------------------------------------------

    @property
    def is_local(self) -> bool:
        """Local files carry a `spotify:local:` URI and cannot be re-added."""
        return self.uri.startswith("spotify:local:")

    @property
    def is_track(self) -> bool:
        """False for podcast episodes, which playlists may legally contain."""
        return self.uri.startswith("spotify:track:")

    @property
    def is_addressable(self) -> bool:
        """Whether this URI can be passed back to a playlist write endpoint.

        A playlist containing even one non-addressable item cannot be rebuilt
        by PUTting the full track list -- the local file would be dropped
        silently. `apply.py` must refuse the full-PUT reorder path in that case.
        """
        return self.is_track or self.uri.startswith("spotify:episode:")

    @property
    def dedupe_key(self) -> tuple[str, str]:
        """Identity for dedupe. ISRC when present, normalized pair otherwise.

        ISRC identifies a *recording*, so it matches the same master across
        albums, remasters, and regional releases -- which URI equality does
        not. The fallback is deliberately lossy and is why `analyze.py` marks
        non-ISRC matches for human review rather than removing them outright.
        """
        if self.isrc:
            return ("isrc", self.isrc)
        return ("norm", f"{_normalize(self.title)}\x1f{_normalize(self.artist_primary)}")

    # ---- serialization -------------------------------------------------

    def to_tsv_row(self) -> str:
        # The common case is a single artist, where `artist_all` just repeats
        # `artist_primary`. Emit an empty cell there and reconstruct on parse.
        artist_all = (
            "" if self.artist_all == (self.artist_primary,)
            else ARTIST_SEP.join(self.artist_all)
        )
        return "\t".join(
            [
                self.uri,
                self.title,
                self.artist_primary,
                artist_all,
                self.album,
                self.isrc or "",
                self.added_at or "",
                str(self.position),
                str(self.duration_ms),
            ]
        )

    @classmethod
    def from_tsv_row(cls, row: str) -> TrackRecord:
        cells = row.rstrip("\n").split("\t")
        if len(cells) != len(fields(cls)):
            raise ValueError(
                f"expected {len(fields(cls))} TSV columns, got {len(cells)}: {row!r}"
            )
        uri, title, primary, all_artists, album, isrc, added_at, pos, dur = cells
        if all_artists:
            artists = tuple(a for a in all_artists.split(ARTIST_SEP) if a)
        else:
            artists = (primary,) if primary else ()
        return cls(
            uri=uri,
            title=title,
            artist_primary=primary,
            artist_all=artists,
            album=album,
            isrc=isrc or None,
            added_at=added_at or None,
            position=int(pos),
            duration_ms=int(dur),
        )

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["artist_all"] = list(self.artist_all)
        return d

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> TrackRecord:
        return cls(
            uri=d["uri"],
            title=d["title"],
            artist_primary=d["artist_primary"],
            artist_all=tuple(d.get("artist_all") or ()),
            album=d.get("album", ""),
            isrc=d.get("isrc") or None,
            added_at=d.get("added_at") or None,
            position=int(d["position"]),
            duration_ms=int(d.get("duration_ms") or 0),
        )


TSV_HEADER = "\t".join(f.name for f in fields(TrackRecord))


def _normalize(text: str) -> str:
    """Casefold and strip the decorations that differ between reissues.

    Deliberately conservative: it removes parenthetical/bracketed suffixes and
    punctuation, which collapses "Song (Remastered 2011)" onto "Song" -- and
    also collapses "Song (Live)" onto "Song". That second case is a false
    match, which is exactly why non-ISRC matches never auto-delete.
    """
    import re

    text = text.casefold()
    text = re.sub(r"\s*[\(\[][^\)\]]*[\)\]]\s*", " ", text)
    text = re.sub(r"\s*-\s*(remaster|remastered|live|mono|stereo|radio edit).*$", " ", text)
    text = re.sub(r"[^\w\s]", "", text)
    return re.sub(r"\s+", " ", text).strip()


def to_tsv(records: Iterable[TrackRecord], *, header: bool = True) -> str:
    lines = [TSV_HEADER] if header else []
    lines.extend(r.to_tsv_row() for r in records)
    return "\n".join(lines) + "\n"


def from_tsv(text: str) -> list[TrackRecord]:
    lines = [ln for ln in text.splitlines() if ln.strip()]
    if lines and lines[0].startswith("uri\t"):
        lines = lines[1:]
    return [TrackRecord.from_tsv_row(ln) for ln in lines]


def estimate_tokens(records: Sequence[TrackRecord]) -> float:
    """Rough tokens-per-track for the TSV form, by the ~4-chars-per-token rule.

    Not a real tokenizer -- it is a budget check, not an invoice. The target
    for this projection is ~15 tokens per track.
    """
    if not records:
        return 0.0
    return len(to_tsv(records, header=False)) / 4 / len(records)


def iter_positions(records: Iterable[TrackRecord]) -> Iterator[int]:
    return (r.position for r in records)


def dump_json(records: Sequence[TrackRecord]) -> str:
    return json.dumps([r.to_dict() for r in records], ensure_ascii=False, indent=None)
