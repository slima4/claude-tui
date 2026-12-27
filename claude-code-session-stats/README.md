# Claude Code Session Stats — Post-Session Analytics

Analyzes Claude Code transcript files and generates detailed session reports with cost breakdown, token usage sparkline, file activity, compaction timeline, and tool usage statistics.

## Usage

```bash
# Analyze the most recent session
python3 session-stats.py

# Analyze a specific session by ID prefix
python3 session-stats.py abc12345

# Analyze sessions for a specific project
python3 session-stats.py --project my-project

# Summary table of all sessions from the last 7 days
python3 session-stats.py --days 7 --summary

# What every session used since a date and time
python3 session-stats.py --since "2026-12-21 01:00"

# Export as JSON
python3 session-stats.py abc12345 --json
```

## What it shows

### Single session report

- **Cost breakdown** — input, cache read, cache write, and output token costs by model pricing
- **Main chat / Subagents** — responses, tokens and cost of the main chat next to those of the subagents it ran (shown when there are any); the cost breakdown above it is the main chat's
- **Context usage sparkline** — visual chart of context window size over time
- **Activity** — user messages, turns, compaction count with timestamps, agent calls made by the main chat, tool errors
- **Tool usage** — ranked bar chart of which tools were called and how often
- **Skills & commands** — which skills and slash commands were used, ranked by frequency
- **Most active files** — files ranked by read/edit/write activity with per-operation counts
- **Avg turns between compactions** — helps gauge session efficiency

### Multi-session summary (`--summary`)

```bash
python3 session-stats.py --days 7 --summary
```

```
  Session Summary (3 sessions)
  ──────────────────────────────────────────────────────────────────────────────────────────────────────
  ID       Date         Duration  Main chat  Subagents      Total  Turns  Compact Model
  ──────────────────────────────────────────────────────────────────────────────────────────────────────
  a1b2c3d4 2026-12-23        45m $     2.31 $     0.00 $     2.31     34        0 opus 5 5
  e5f6a7b8 2026-12-22     2h 10m $    12.47 $    30.53 $    43.00    156        1 opus 5 5
  c9d0e1f2 2026-12-21        18m $     0.52 $     0.17 $     0.69     12        0 sonnet 5 5
  ──────────────────────────────────────────────────────────────────────────────────────────────────────
  Total                   3h 13m $    15.30 $    30.70 $    46.00

  Main chat / Subagents  9 subagents
  ────────────────────────────────────────────────────────────────
                  Main chat    Subagents        Total  Subagents %
  Responses             182          409          591          69%
  Input                1.1k         2.6k         3.7k          70%
  Cache read          14.2M        31.0M        45.2M          69%
  Cache write        410.0k         1.9M         2.3M          82%
  Output            171.0k       402.0k       573.0k          70%
  Cost               $15.30       $30.70       $46.00          67%
```

`--days N` picks the sessions last written to in the past N days and counts each one in full. `--since` counts only what was used from that moment on, in every session used after it, including those started earlier. It takes a local date and time, or one with an offset (`2026-12-21T01:00+02:00`).

A response recorded in several transcripts counts once in the summary, and each response is priced by the model that wrote it.

## Requirements

- Python 3.13+
- No external dependencies

## Supported models

| Model | Input | Cache Read | Output |
| ----- | ----- | ---------- | ------ |
| Claude Opus 4.6 | $15/M | $1.50/M | $75/M |
| Claude Sonnet 4.6 | $3/M | $0.30/M | $15/M |
| Claude Haiku 4.5 | $0.80/M | $0.08/M | $4/M |

## License

MIT
