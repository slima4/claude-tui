# Claude Code Session Stats — Post-Session Analytics

Analyzes Claude Code transcript files and generates detailed session reports with cost breakdown, main chat against subagents, token usage sparkline, file activity, compaction timeline, and tool usage statistics.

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

### Multi-session summary (`--summary`, `--days`, `--since`)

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

`--days N` picks the sessions last written to in the past N days and counts each one in full. `--since` counts only what was used from that moment on, in every session used after it, including those started earlier. It takes a local date and time, or one with an offset (`2026-12-21T01:00+02:00`). To see what filled the weekly limit, give `--since` the moment the week began. The two options can't be combined.

A response recorded in several transcripts counts once in the summary, and each response is priced by the model that wrote it. Subagents are counted by transcript name, so one that a forked session copied is still one subagent.

### JSON (`--json`)

`usage.main` and `usage.subagents` hold the responses, tokens, cost and transcript names of each group. `tokens` and `cost` are the main chat's alone, and `subagent_count` is the number of agent calls the main chat made.

### What the other tools count

The monitor, `claudetui sessions` and the `/tui:*` commands show the main chat's tokens and cost only. The sniffer counts subagent requests too, for sessions launched through it.

## Requirements

- Python 3.13+
- No external dependencies

## Prices

USD per million tokens, from the registry in `claude_tui_core/models.py`. Claude Code's main chat writes to the 1-hour cache, its subagents to the 5-minute one.

| Model | Input | 5m cache write | 1h cache write | Cache read | Output |
| ----- | ----: | -------------: | -------------: | ---------: | -----: |
| Claude Fable 5.2 | $8 | $10 | $16 | $0.20 | $40 |
| Claude Opus 5.6, 5.5 | $4 | $5 | $8 | $0.20 | $20 |
| Claude Opus 5, 4.8, 4.7, 4.6, 4.5 | $5 | $6.25 | $10 | $0.50 | $25 |
| Claude Sonnet 5.6, 5.5 | $2 | $2.50 | $4 | $0.10 | $10 |
| Claude Sonnet 5 | $2 | $2.50 | $4 | $0.20 | $10 |
| Claude Sonnet 4.6 | $3 | $3.75 | $6 | $0.30 | $15 |
| Claude Haiku 5.5 | $0.10 | $0.125 | $0.20 | $0.01 | $0.50 |
| Claude Haiku 4.5 | $1 | $1.25 | $2 | $0.10 | $5 |

The registry has a few older models as well. Haiku 5.5 costs five times as much for prompts over 100K tokens, which is not taken into account. A model without an entry is priced as Sonnet 4.6. These are API prices: on a Pro or Max plan they show relative use, not what you pay.

## License

MIT
