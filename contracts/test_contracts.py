"""Self-tests for the Phase 1 contracts.

Run before any fan-out and after any contract change:

    python3 contracts/test_contracts.py

If a contract turns out to be wrong, it gets fixed here and centrally --
never patched around inside a downstream script.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from contracts.decision_list import (  # noqa: E402
    Decision,
    DecisionError,
    DecisionList,
    resulting_order,
)
from contracts.track_record import (  # noqa: E402
    TrackRecord,
    estimate_tokens,
    from_tsv,
    to_tsv,
)

FAILS: list[str] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    if cond:
        print(f"  ok   {name}")
    else:
        print(f"  FAIL {name} {detail}")
        FAILS.append(name)


def expect_raises(name: str, fn, exc=DecisionError) -> None:
    try:
        fn()
    except exc:
        print(f"  ok   {name}")
    except Exception as e:  # noqa: BLE001
        print(f"  FAIL {name} (raised {type(e).__name__}: {e})")
        FAILS.append(name)
    else:
        print(f"  FAIL {name} (no error raised)")
        FAILS.append(name)


# --- fixtures --------------------------------------------------------------

API_ITEM = {
    "added_at": "2024-03-01T12:00:00Z",
    "is_local": False,
    "track": {
        "uri": "spotify:track:4cOdK2wGLETKBW3PvgPWqT",
        "name": "Never Gonna Give You Up - Remastered 2011",
        "artists": [{"name": "Rick Astley"}, {"name": "Some\tGuest"}],
        "album": {"name": "Whenever You Need Somebody"},
        "external_ids": {"isrc": "gbarl9300135"},
        "duration_ms": 213573,
        "type": "track",
    },
}


def rec(pos: int, uri: str, isrc: str | None = None, title: str = "T") -> TrackRecord:
    return TrackRecord(
        uri=uri,
        title=title,
        artist_primary="A",
        artist_all=("A",),
        album="Alb",
        isrc=isrc,
        added_at="2024-01-01T00:00:00Z",
        position=pos,
        duration_ms=1000,
    )


# --- track_record ----------------------------------------------------------

print("track_record")

r = TrackRecord.from_playlist_item(API_ITEM, position=7)
assert r is not None
check("projects from API item", r.uri.endswith("4cOdK2wGLETKBW3PvgPWqT"))
check("position is the one passed in", r.position == 7)
check("isrc uppercased", r.isrc == "GBARL9300135")
check("tabs stripped from artist names", "\t" not in r.to_tsv_row().split("\t")[3])
check("column count is stable", len(r.to_tsv_row().split("\t")) == 9)

check(
    "None track returns None",
    TrackRecord.from_playlist_item({"added_at": "x", "track": None}, 3) is None,
)
check(
    "missing uri returns None",
    TrackRecord.from_playlist_item({"track": {"name": "x"}}, 3) is None,
)

back = TrackRecord.from_tsv_row(r.to_tsv_row())
check("tsv round-trip preserves uri/pos/isrc",
      (back.uri, back.position, back.isrc) == (r.uri, r.position, r.isrc))

many = [rec(i, f"spotify:track:{i:022d}") for i in range(200)]
tsv = to_tsv(many)
check("from_tsv skips header and round-trips", len(from_tsv(tsv)) == 200)

# Token budget, measured on realistic field widths rather than stub values --
# a stub-sized row flatters the projection and hides regressions.
realistic = [
    TrackRecord(
        uri=f"spotify:track:{i:022d}",
        title="Everything In Its Right Place",
        artist_primary="Radiohead",
        artist_all=("Radiohead",),
        album="Kid A",
        isrc="GBAYE0000401",
        added_at="2023-11-04T18:22:31Z",
        position=i,
        duration_ms=251946,
    )
    for i in range(200)
]
per = estimate_tokens(realistic)
check(f"stays under budget (measured {per:.1f} tok/track)", per < 40, f"got {per:.1f}")
check("well under a full track object (~150 tok)", per < 50)

# Single-artist rows collapse the redundant artist_all cell but round-trip.
solo = realistic[0]
check("solo artist_all cell is elided", solo.to_tsv_row().split("\t")[3] == "")
check("elided artist_all reconstructs",
      TrackRecord.from_tsv_row(solo.to_tsv_row()).artist_all == ("Radiohead",))
duo = TrackRecord.from_playlist_item(API_ITEM, 0)
assert duo is not None
check("multi-artist round-trips intact",
      TrackRecord.from_tsv_row(duo.to_tsv_row()).artist_all == duo.artist_all)

local = rec(0, "spotify:local:a:b:c:d")
check("local detected", local.is_local and not local.is_addressable)
check("episode is addressable", rec(0, "spotify:episode:abc").is_addressable)

a = rec(0, "spotify:track:aaa", isrc="US1234567890")
b = rec(1, "spotify:track:bbb", isrc="us1234567890".upper())
check("same isrc -> same dedupe key", a.dedupe_key == b.dedupe_key)

c = rec(0, "spotify:track:ccc", title="Song (Remastered 2011)")
d = rec(1, "spotify:track:ddd", title="Song")
check("normalized fallback collapses remaster suffix", c.dedupe_key == d.dedupe_key)

e = rec(0, "spotify:track:eee", isrc="US1", title="Song")
f = rec(1, "spotify:track:fff", title="Song")
check("isrc key never collides with norm key", e.dedupe_key != f.dedupe_key)

# --- decision_list ---------------------------------------------------------

print("\ndecision_list")

expect_raises("reason is required",
              lambda: Decision(op="remove", uri="spotify:track:a", from_pos=0,
                               to_pos=None, reason="  "))
expect_raises("move requires to_pos",
              lambda: Decision(op="move", uri="spotify:track:a", from_pos=0,
                               to_pos=None, reason="r"))
expect_raises("keep rejects to_pos",
              lambda: Decision(op="keep", uri="spotify:track:a", from_pos=0,
                               to_pos=2, reason="r"))
expect_raises("unknown op rejected",
              lambda: Decision(op="delete", uri="spotify:track:a", from_pos=0,
                               to_pos=None, reason="r"))


def dl(decisions: list[Decision], total: int | None = None) -> DecisionList:
    return DecisionList(
        playlist_id="pid",
        playlist_name="Test",
        snapshot_id="snap123",
        source_track_count=len(decisions) if total is None else total,
        decisions=decisions,
    )


keep4 = [Decision("keep", f"spotify:track:{i}", i, None, "unique") for i in range(4)]
dl(keep4).validate()
print("  ok   well-formed list validates")

expect_raises("gap in position coverage rejected",
              lambda: dl(keep4, total=5).validate())

expect_raises("duplicate from_pos rejected",
              lambda: dl([Decision("keep", "spotify:track:a", 0, None, "r"),
                          Decision("keep", "spotify:track:b", 0, None, "r")],
                         total=2).validate())

expect_raises("unpinned list rejected", lambda: DecisionList(
    playlist_id="p", playlist_name="n", snapshot_id="",
    source_track_count=1,
    decisions=[Decision("keep", "spotify:track:a", 0, None, "r")]).validate())

expect_raises("removing every copy rejected",
              lambda: dl([Decision("remove", "spotify:track:x", 0, None, "dup"),
                          Decision("remove", "spotify:track:x", 1, None, "dup")]).validate())

expect_raises("move past end of final list rejected",
              lambda: dl([Decision("remove", "spotify:track:a", 0, None, "dup"),
                          Decision("keep", "spotify:track:b", 1, None, "k"),
                          Decision("move", "spotify:track:c", 2, 5, "m")]).validate())

# resulting_order semantics
order = resulting_order([
    Decision("keep", "u0", 0, None, "k"),
    Decision("remove", "u1", 1, None, "dup"),
    Decision("keep", "u2", 2, None, "k"),
    Decision("move", "u3", 3, 0, "to front"),
])
check("removes dropped, move lands at to_pos", order == ["u3", "u0", "u2"], f"got {order}")

order2 = resulting_order([
    Decision("move", "a", 0, 1, "m"),
    Decision("move", "b", 1, 0, "m"),
    Decision("keep", "c", 2, None, "k"),
])
check("two movers resolve by to_pos then from_pos",
      order2 == ["b", "a", "c"], f"got {order2}")

check("no-op list preserves original order",
      resulting_order([Decision("keep", f"u{i}", i, None, "k") for i in range(5)])
      == [f"u{i}" for i in range(5)])

dedupe = dl([
    Decision("keep", "spotify:track:a", 0, None, "earliest added_at"),
    Decision("remove", "spotify:track:a", 1, None, "ISRC dup of pos 0"),
    Decision("keep", "spotify:track:b", 2, None, "possible live version, ambiguous"),
])
dedupe.validate()
check("resulting order matches surviving count",
      len(dedupe.resulting_order()) == dedupe.source_track_count - dedupe.count("remove"))

review = dedupe.render_review()
check("review shows removes with reasons", "ISRC dup of pos 0" in review)
check("review surfaces ambiguous keeps", "NEEDS YOUR EYES" in review)
check("review hides plain keeps by default", "earliest added_at" not in review)

import json as _json  # noqa: E402
rt = DecisionList.from_dict(_json.loads(_json.dumps(dedupe.to_dict())))
rt.validate()
check("json round-trip preserves ops",
      [d.to_dict() for d in rt.decisions] == [d.to_dict() for d in dedupe.decisions])

print()
if FAILS:
    print(f"FAILED: {len(FAILS)} check(s): {', '.join(FAILS)}")
    sys.exit(1)
print("All contract checks passed.")
