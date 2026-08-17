# Spotify Playlist Tooling

Two things, built against one Spotify account:

1. **An MCP server** for interactive, judgment-heavy work — resolving track names
   to URIs, choosing between ambiguous search results, adding a specific set of
   tracks to a playlist in a specific order. Selected by evaluation, not by
   README claims.
2. **A local script toolkit** (`spotify-tools/`) for deterministic bulk work —
   export, dedupe, reorder, merge. This is the wrong job for conversational tool
   calls and is deliberately not done through them.

The built-in Spotify connector is unusable here because its playlist creation
takes a natural-language description and picks tracks itself. The requirement is
explicit control: *these* tracks, *this* order.

## Layout

```
contracts/          Phase 1. Data shapes everything downstream imports.
  track_record.py     compact projection; keeps full track objects out of context
  decision_list.py    the reviewable bridge between judgment and execution
  rubric.md           the six-criterion scorecard every candidate is graded on
  test_contracts.py   run this before any fan-out and after any contract change
evals/              Phase 2 Lane A. One scorecard per candidate server.
spotify-tools/      Phase 2 Lane B. export.py, analyze.py, apply.py
exports/            Library dumps. Gitignored — personal, large, regenerable.
RECOMMENDATION.md   Phase 3 output. Scorecard matrix, one pick, install steps.
```

## Hard constraints

These are not style preferences. Each one corresponds to a way this project can
silently corrupt a playlist.

- **Reads parallelize. Writes serialize.** Spotify's playlist mutation endpoints
  use `snapshot_id` for concurrency control. Two agents writing to the same
  playlist silently clobber each other. Every mutating operation goes through a
  single agent, one at a time. No exceptions.
- **Rate limits are per client ID, not per agent.** All parallel agents draw on
  one budget over a rolling ~30s window. Concurrency is capped at 3. Every HTTP
  client honors `Retry-After` on 429 with exponential backoff. Repeated 429s
  mean *reduce concurrency*, not retry harder.
- **Never mutate a real playlist during evaluation.** Candidates get isolated
  scratch playlists named `zz-mcp-eval-<candidate>`. Reads against the real
  library are fine and encouraged — that is where the interesting failures are.
- **Back up before any write, ever.** A full JSON export of every playlist must
  exist on disk before Phase 4 begins.
- **Never commit credentials.** `.env`, `.cache`, and token files are in
  `.gitignore` as of the first commit.
- **Deletion is never automatic.** Dry-run, human approval, then commit.
- **If a contract turns out to be wrong, fix it centrally and re-run the
  fan-out.** Agents do not patch around contracts locally.

## Positions and ordering

Positions are **0-based** everywhere, matching Spotify's `range_start` /
`insert_before` / `position`. In a decision list, `from_pos` indexes the playlist
as read; `to_pos` indexes the *final* list after removals. `resulting_order()` in
`contracts/decision_list.py` is the single definition of what a decision list
means — the analyzer and the applier both call it rather than each computing it.

`apply.py` computes the target order in memory and PUTs the full track list back
in chunks of 100. It does **not** issue N sequential moves against a mutating
index space. That is the single biggest reason the script layer exists.

## Setup

```bash
cp .env.example .env    # then fill in credentials from the developer dashboard
/opt/homebrew/bin/python3.12 contracts/test_contracts.py
```

Requires Python 3.12+ (the contracts use PEP 604 unions and `slots=True`
dataclasses). The system Python 3.9 at `/usr/bin/python3` will not run them.

## Status

| Phase | State |
|---|---|
| 0 — Human setup: app registration, scopes, OAuth | **blocked on account holder** |
| 1 — Contracts | **complete**, 37 self-checks passing |
| 2 — Fan-out: candidate evals + script toolkit | not started |
| 3 — Cross-validate pagination against export ground truth | not started |
| 4 — Serial dedupe of one real playlist | not started |
