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

**Two different playlists are in play, and they never mix:**

- Steps 1–2 are **reads against the real library**. Nothing is written. This is
  where pagination either works or silently lies.
- Steps 3–6 are **writes against a scratch playlist that starts empty**. It is
  populated only with the shared fixture tracks below. Nothing from the real
  library is ever copied into it, and no real playlist is ever written to.

| Step | Target | Operation |
|------|--------|-----------|
| 1 | real library | List every playlist owned by the account, with track counts. |
| 2 | real, largest playlist | Dump **all** tracks, with artist and `added_at`. Read-only. Compare the count to `tracks.total`. |
| 3 | scratch (empty) | Create `zz-mcp-eval-<candidate>`. Add fixture tracks 1–5 **by URI in that exact order**. Read back; the order must match exactly. |
| 4 | scratch (5 tracks) | Add fixture tracks 6–15 to reach 15. This step exists to make step 5 possible; it is not itself graded, but note any failure. |
| 5 | scratch (15 tracks) | Move tracks 10–14 to position 0. Verify by reading back. |
| 6 | scratch (15 tracks) | Remove 2 specific tracks **by URI, not by position**. Verify by reading back. |

Step 2's count is the number Phase 3 cross-validates against `export.py`. Record
it exactly, alongside the playlist's `tracks.total` as the server reported it.

### The shared fixture

Steps 3–6 need 15 tracks, and every candidate uses **the same 15 URIs** —
differences between candidates must come from the servers, not from the test
data. They are ordinary catalog tracks chosen for convenience; their identity
does not matter, only that they are identical across evaluations and that none
is a local file.

The fixture lives at `evals/fixture_tracks.txt`, one `spotify:track:...` URI per
line, in fixture order. The first Lane A agent to need it creates it; every
later agent **reads that file** rather than picking its own tracks. An agent
that cannot find the file waits for it rather than inventing a substitute.

### Scratch playlist hygiene

One scratch playlist per candidate, named `zz-mcp-eval-<candidate>`, created by
that candidate's agent and used by no one else. Two agents sharing a scratch
playlist would clobber each other through `snapshot_id` exactly the way the
concurrency constraint warns about. Leave the playlists in place when done —
they are the evidence, and Phase 3 may want to re-read them.

## Token measurement protocol

Comparable numbers require an identical procedure:

1. Read exactly 200 tracks from one playlist, using the server's default read
   path with no field narrowing.
2. Take the raw tool-result payload as returned to the model.
3. Tokens ≈ characters / 4. Report **total** and **per-track**.
4. If the server supports field selection, report a second number with it
   enabled, and say what you selected.

The baseline for comparison is this project's own `track_record` TSV projection,
measured at **~32 tokens per track** on realistic data. A full Spotify track
object runs ~150. A server landing near 32 is doing real projection work; one
near 150 is handing back raw objects, whatever its README says.

Use the **real largest playlist** for this measurement, not the 15-track
scratch playlist — a short read is dominated by envelope overhead and gives a
per-track figure that does not generalize.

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
| 1 list playlists         | | |
| 2 dump largest (read)    | | |
| 3 add 5 by URI, in order | | |
| 4 top up to 15           | | |
| 5 move 10-14 to 0        | | |
| 6 remove 2 by URI        | | |

- Largest playlist: name ____ / server-reported count ____ / `tracks.total` ____
- Scratch playlist: `zz-mcp-eval-____` (id ____)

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
