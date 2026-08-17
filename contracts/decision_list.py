"""The format that bridges judgment and execution.

A decision list is produced by a read-only analyzer, reviewed by a human, and
only then executed. That review is the safety mechanism for the whole project,
so two things are enforced here rather than left to convention:

  - Every op carries a non-empty `reason`. An op you cannot explain is an op
    you cannot review.
  - The list is pinned to the `snapshot_id` it was computed against. If the
    playlist moved between analysis and application, `apply.py` must refuse.
    This is the same hazard rubric criterion 4 tests candidate servers for.

Per-op shape (as specified):

    {"op": "remove"|"keep"|"move", "uri": str, "from_pos": int,
     "to_pos": int|None, "reason": str}

Positions are 0-based. `from_pos` indexes the playlist as it was read.
`to_pos` indexes the FINAL list, after removals have been applied -- not the
original list, and not an intermediate state. See `resulting_order`.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable, Literal, Sequence

__all__ = [
    "Decision",
    "DecisionList",
    "Op",
    "DecisionError",
    "resulting_order",
]

Op = Literal["remove", "keep", "move"]
VALID_OPS: frozenset[str] = frozenset({"remove", "keep", "move"})


class DecisionError(ValueError):
    """A decision list that cannot be safely applied."""


@dataclass(frozen=True, slots=True)
class Decision:
    op: Op
    uri: str
    from_pos: int
    to_pos: int | None
    reason: str

    def __post_init__(self) -> None:
        if self.op not in VALID_OPS:
            raise DecisionError(f"unknown op {self.op!r}; expected one of {sorted(VALID_OPS)}")
        if not self.uri:
            raise DecisionError(f"empty uri at from_pos={self.from_pos}")
        if self.from_pos < 0:
            raise DecisionError(f"negative from_pos={self.from_pos} for {self.uri}")
        if not self.reason or not self.reason.strip():
            raise DecisionError(
                f"op {self.op!r} at from_pos={self.from_pos} has no reason; "
                "every op must be reviewable"
            )
        if self.op == "move":
            if self.to_pos is None:
                raise DecisionError(f"move at from_pos={self.from_pos} has to_pos=None")
            if self.to_pos < 0:
                raise DecisionError(f"negative to_pos={self.to_pos} for {self.uri}")
        elif self.to_pos is not None:
            raise DecisionError(
                f"op {self.op!r} at from_pos={self.from_pos} must have to_pos=None, "
                f"got {self.to_pos}"
            )

    def to_dict(self) -> dict[str, Any]:
        return {
            "op": self.op,
            "uri": self.uri,
            "from_pos": self.from_pos,
            "to_pos": self.to_pos,
            "reason": self.reason,
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> Decision:
        return cls(
            op=d["op"],
            uri=d["uri"],
            from_pos=int(d["from_pos"]),
            to_pos=None if d.get("to_pos") is None else int(d["to_pos"]),
            reason=d.get("reason", ""),
        )


@dataclass(slots=True)
class DecisionList:
    """A reviewable, pinned plan for exactly one playlist.

    `snapshot_id` and `source_track_count` are the guard: they describe the
    playlist state the decisions were computed against. `apply.py` re-reads the
    playlist immediately before writing and refuses if either has changed.
    """

    playlist_id: str
    playlist_name: str
    snapshot_id: str
    source_track_count: int
    decisions: list[Decision]
    generated_at: str = ""
    source_export: str = ""
    notes: str = ""

    # ---- validation ----------------------------------------------------

    def validate(self) -> None:
        """Raise DecisionError unless this list is internally consistent."""
        if not self.snapshot_id:
            raise DecisionError("snapshot_id is required; an unpinned list cannot be applied")

        seen: set[int] = set()
        for d in self.decisions:
            if d.from_pos in seen:
                raise DecisionError(f"duplicate from_pos={d.from_pos}; each position decided once")
            seen.add(d.from_pos)

        if len(self.decisions) != self.source_track_count:
            raise DecisionError(
                f"list covers {len(self.decisions)} positions but the playlist had "
                f"{self.source_track_count}; every track needs an explicit decision"
            )

        expected = set(range(self.source_track_count))
        if seen != expected:
            missing = sorted(expected - seen)[:5]
            extra = sorted(seen - expected)[:5]
            raise DecisionError(f"position coverage gap; missing={missing} unexpected={extra}")

        survivors = self.source_track_count - self.count("remove")
        for d in self.decisions:
            if d.op == "move" and d.to_pos is not None and d.to_pos >= survivors:
                raise DecisionError(
                    f"move to_pos={d.to_pos} is out of range for a final list of "
                    f"{survivors} tracks ({d.uri})"
                )

        # Surfaces the failure mode of a dedupe that removed every copy.
        for uri, ops in self._by_uri().items():
            if ops and all(o == "remove" for o in ops):
                raise DecisionError(
                    f"every copy of {uri} is marked remove; dedupe must keep one"
                )

    def _by_uri(self) -> dict[str, list[str]]:
        out: dict[str, list[str]] = {}
        for d in self.decisions:
            out.setdefault(d.uri, []).append(d.op)
        return out

    # ---- queries -------------------------------------------------------

    def count(self, op: Op) -> int:
        return sum(1 for d in self.decisions if d.op == op)

    def ops(self, op: Op) -> list[Decision]:
        return [d for d in self.decisions if d.op == op]

    @property
    def is_noop(self) -> bool:
        return self.count("remove") == 0 and self.count("move") == 0

    def summary(self) -> str:
        return (
            f"{self.playlist_name} ({self.playlist_id}): "
            f"{self.source_track_count} tracks -> "
            f"{self.source_track_count - self.count('remove')} "
            f"[remove={self.count('remove')} move={self.count('move')} keep={self.count('keep')}]"
        )

    def resulting_order(self) -> list[str]:
        return resulting_order(self.decisions)

    # ---- human review --------------------------------------------------

    def render_review(self, *, show_keeps: bool = False) -> str:
        """The text a human reads before approving. Ops that change the
        playlist come first; keeps are noise unless explicitly requested --
        except keeps whose reason flags an ambiguity, which are always shown
        because that is the whole point of recording them."""
        lines = [self.summary(), ""]

        removes = self.ops("remove")
        if removes:
            lines.append(f"REMOVE ({len(removes)})")
            lines += [f"  [{d.from_pos:>4}] {d.uri}  -- {d.reason}" for d in removes]
            lines.append("")

        moves = self.ops("move")
        if moves:
            lines.append(f"MOVE ({len(moves)})")
            lines += [
                f"  [{d.from_pos:>4}] -> [{d.to_pos:>4}] {d.uri}  -- {d.reason}"
                for d in moves
            ]
            lines.append("")

        flagged = [d for d in self.ops("keep") if _is_ambiguous(d.reason)]
        if flagged:
            lines.append(f"KEPT, NEEDS YOUR EYES ({len(flagged)})")
            lines += [f"  [{d.from_pos:>4}] {d.uri}  -- {d.reason}" for d in flagged]
            lines.append("")

        if show_keeps:
            plain = [d for d in self.ops("keep") if not _is_ambiguous(d.reason)]
            lines.append(f"KEEP ({len(plain)})")
            lines += [f"  [{d.from_pos:>4}] {d.uri}  -- {d.reason}" for d in plain]
            lines.append("")

        if self.is_noop:
            lines.append("No changes proposed.")
        return "\n".join(lines)

    # ---- persistence ---------------------------------------------------

    def to_dict(self) -> dict[str, Any]:
        return {
            "playlist_id": self.playlist_id,
            "playlist_name": self.playlist_name,
            "snapshot_id": self.snapshot_id,
            "source_track_count": self.source_track_count,
            "generated_at": self.generated_at,
            "source_export": self.source_export,
            "notes": self.notes,
            "decisions": [d.to_dict() for d in self.decisions],
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> DecisionList:
        return cls(
            playlist_id=d["playlist_id"],
            playlist_name=d.get("playlist_name", ""),
            snapshot_id=d["snapshot_id"],
            source_track_count=int(d["source_track_count"]),
            decisions=[Decision.from_dict(x) for x in d["decisions"]],
            generated_at=d.get("generated_at", ""),
            source_export=d.get("source_export", ""),
            notes=d.get("notes", ""),
        )

    def save(self, path: str | Path) -> None:
        self.validate()
        Path(path).write_text(
            json.dumps(self.to_dict(), ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )

    @classmethod
    def load(cls, path: str | Path) -> DecisionList:
        obj = cls.from_dict(json.loads(Path(path).read_text(encoding="utf-8")))
        obj.validate()
        return obj


_AMBIGUITY_MARKERS = ("ambigu", "possible", "unsure", "might", "review", "cover", "live")


def _is_ambiguous(reason: str) -> bool:
    low = reason.casefold()
    return any(m in low for m in _AMBIGUITY_MARKERS)


def resulting_order(decisions: Iterable[Decision]) -> list[str]:
    """Compute the final URI order this decision list implies.

    This is the single definition of what a decision list *means*, shared by
    the analyzer (which verifies its own output) and the applier (which PUTs
    this list back in chunks of 100). Neither computes it independently.

    Construction, deterministic:
      1. Drop every `remove`.
      2. Lay out the non-moved survivors in `from_pos` order.
      3. Insert each `move` at its `to_pos`, taking movers in ascending
         `to_pos` order, ties broken by ascending `from_pos`.

    Because the whole target order is computed here and written in one pass,
    Spotify's index-shifting reorder semantics never enter the picture. That
    is the point: N sequential moves against a mutating index space is the
    bug this project is built to avoid.
    """
    ds: Sequence[Decision] = list(decisions)
    survivors = [d for d in ds if d.op != "remove"]
    movers = sorted(
        (d for d in survivors if d.op == "move"),
        key=lambda d: (d.to_pos if d.to_pos is not None else 0, d.from_pos),
    )
    order = [d.uri for d in sorted((d for d in survivors if d.op != "move"), key=lambda d: d.from_pos)]
    for d in movers:
        idx = min(d.to_pos if d.to_pos is not None else len(order), len(order))
        order.insert(idx, d.uri)
    return order
