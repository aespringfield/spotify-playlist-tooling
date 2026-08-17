# Candidate MCP Server Rubric

Every candidate is graded against these six criteria. Each is **PASS** or **FAIL**
plus a one-to-three sentence note citing the evidence you actually observed.

Two rules that override everything else in this file:

- **Grade the tool schema and the observed behavior, never the README.** A
  README claim with no corresponding schema field or observed response is
  recorded as FAIL with the note "claimed, not observed."
- **Never write to a real playlist.** Every write in this evaluation goes to
  your own scratch playlist named `zz-mcp-eval-<candidate>`. Reads against the
  real library are fine and are where the interesting failures live.

---

## The six criteria

### 1. Pagination

Spotify pages at 50 playlists and 100 tracks. Does the server follow cursors to
exhaustion, or fetch page one and stop without saying so?

Test against the **largest playlist in the library**, not a small one. A 40-track
test proves nothing — it never crosses a page boundary.

- PASS: the returned track count equals the playlist's `tracks.total`, and equals
  the count `export.py` independently produced in Phase 3.
- FAIL: any shortfall. A server that returns exactly 100 items for a 340-track
  playlist is the canonical failure and is almost always silent about it.
- Record: reported count, `tracks.total`, and whether the server disclosed
  truncation or implied completeness.

### 2. Add-by-URI

Does the add tool accept an array of `spotify:track:...` URIs, or does it take
free text and search internally?

Internal search reinstalls the exact problem this project exists to escape.

- PASS: an input schema with an array-of-URI parameter, and an observed add of 5
  URIs that lands those 5 exact tracks.
- FAIL: text/query/description input, or a "smart" mode that may substitute
  tracks. A server accepting both passes only if the URI path can be used
  exclusively, with no search fallback on miss.
- Record: the verbatim input schema for the add tool.

### 3. Reorder exists

`PUT /playlists/{id}/tracks`. The most commonly missing of the five operations.

- PASS: a reorder tool exists and moves a range as instructed.
- FAIL: absent, or only achievable by remove-then-re-add (that is not a reorder —
  it destroys `added_at` and rewrites playlist history).
- Record: the parameter names and semantics (`range_start` / `insert_before` /
  `range_length`, or whatever the server calls them).

### 4. `snapshot_id` on delete

A server that ignores `snapshot_id` can remove the wrong tracks when the playlist
shifted between read and write — which is exactly what dedupe does.

- PASS: the remove tool accepts and forwards a `snapshot_id`.
- FAIL: no such parameter, or it is accepted and demonstrably ignored.
- Record: whether it is required, optional, or absent. Optional-and-defaulted is
  a qualified pass; note it.

### 5. Context economy

Does it return trimmed fields or support field selection, or does it dump full
track objects with `available_markets` attached?

- PASS: trimmed by default, or a field-selection parameter that works.
- FAIL: full objects with no way to narrow.
- Record: the measured token cost of reading a 200-track playlist (protocol
  below). This number is comparable across candidates and is the single most
  useful figure in the evaluation.

### 6. ISRC passthrough

`external_ids.isrc`. Without it, dedupe can only match exact URIs, and misses the
same recording across albums, remasters, and regional releases. Most servers
strip it.

- PASS: ISRC present in track read responses.
- FAIL: absent, or present only via a raw-passthrough escape hatch that the
  normal read path does not use.
- Record: sampled presence rate — ISRC is genuinely null for some tracks, so
  "missing on one track" is not proof the server strips it.

---

## Acceptance test — run in this order

Stop at the first step that fails and record how far you got. Later steps assume
earlier ones worked.

1. List every playlist owned by the account, with track counts.
2. Dump all tracks from the largest playlist, with artist and `added_at`.
3. Create `zz-mcp-eval-<candidate>`; add 5 specific tracks **by URI in a
   specified order**; read back and verify the order is exactly as specified.
4. Move tracks 10–14 to position 0. Verify by reading back.
5. Remove 2 specific tracks **by URI, not by position**. Verify by reading back.

Steps 3–5 need at least 15 tracks in the scratch playlist. Use the same 15 URIs
for every candidate — differences between candidates should come from the
servers, not from the test data. The shared fixture lives at
`evals/fixture_tracks.txt` (created in Phase 2 by the first agent to need it;
every later agent reuses that file rather than choosing its own tracks).

## Token measurement protocol

Comparable numbers require an identical procedure:

1. Read exactly 200 tracks from one playlist, using the server's default read
   path with no field narrowing.
2. Take the raw tool-result payload as returned to the model.
3. Tokens ≈ characters / 4. Report **total** and **per-track**.
4. If the server supports field selection, report a second number with it
   enabled, and say what you selected.

The baseline for comparison is this project's own `track_record` TSV projection,
which targets ~15 tokens per track.

## Scope check — a hard gate, not a criterion

The account is authorized for exactly four scopes:

```
playlist-read-private  playlist-read-collaborative
playlist-modify-private  playlist-modify-public
```

If a candidate requests anything beyond these — `user-library-*`,
`user-read-playback-state`, `streaming`, `user-top-read`, anything at all — **do
not install it.** Record the requested scope set, mark the candidate BLOCKED,
and stop. This gate is checked *before* installation, by reading the server's
auth configuration and documented scope list.

## Maintenance check — run before spending a slot

Check the repo's last commit date first. Kill any candidate that is clearly
unmaintained before spending an evaluation slot on it. Record the last commit
date, open-issue count, and whether it acknowledges the Feb 2026 API changes.
"Unmaintained" is a judgment call: state the date you found and the call you made.

---

## Scorecard template

Copy this into `evals/<candidate>.md` verbatim and fill it in. Leave no cell
blank — `N/T` (not tested, with reason) is an acceptable value; silence is not.

```markdown
# <candidate>

- Repo / package:
- Last commit:
- Transport:
- Scopes requested:
- Scope gate: OK | BLOCKED
- Installed: yes | no (why)

## Scorecard

| # | Criterion              | Verdict | Note |
|---|------------------------|---------|------|
| 1 | Pagination             |         |      |
| 2 | Add-by-URI             |         |      |
| 3 | Reorder exists         |         |      |
| 4 | snapshot_id on delete  |         |      |
| 5 | Context economy        |         |      |
| 6 | ISRC passthrough       |         |      |

## Acceptance test

| Step | Result | Evidence |
|------|--------|----------|
| 1 list playlists      | | |
| 2 dump largest        | | |
| 3 add 5 by URI, order | | |
| 4 move 10-14 to 0     | | |
| 5 remove 2 by URI     | | |

## Token measurement

- 200-track read, default path: ____ total / ____ per track
- With field selection: ____ total / ____ per track (selected: ____)

## Raw tool schemas

<verbatim input schemas for the list / get / add / reorder / remove tools>

## Phase 3 cross-validation

- Per-playlist counts vs `export.py`: (filled in during Phase 3)

## What it can't do

<honest list>
```
