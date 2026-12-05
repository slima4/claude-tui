# Claude Code Monitor — Live Session Dashboard

A standalone terminal dashboard that monitors your active Claude Code session in real time.

![Session Dashboard](../assets/session-dashboard.png)

```
1001000110100101101001011001101001100101101001011001101001100101
────────────────────────────────────────────────────────────────
  ● claude-opus-4-6  │  90980d3d  │  2h 15m 03s  │  ACTIVE  │  ⏱ 12s

  CONTEXT
  ████████████████████░░░░  53.2%  106.4k/200.0k
  ▁▂▃▃▄▅▅▆▆▇▇↓▂▃▃▄▄▅▅▆▆▇↓▁▂▃▃▄▄▅▅▆
  Compactions: 2  │  Turns left: ~31  │  Since compact: 28

  ACTIVITY
  12 files edited  │  3 new  │  +247 / -89 lines
  42 reads  │  28 edits  │  6 bash  │  2 agents

  CURRENT
  12 tools  │  Edit:5  Read:4  Bash:3
  read monitor.py → edit monitor.py → bash python3 │ monitor.py×5
  monitor.py(4r/5e) README.md(1r/1e)
  0 errors  │  1 thinking

  SESSION
  53 turns  │  312 tools  │  Bash:98  Edit:87  Read:72
  statusline.py(42r/38e) monitor.py(31r/31e) README.md(20r/25e)
  3 errors  │  12 thinking (4%)  │  98% cache  │  2 agents

  LOG
  14:32:01  read monitor.py
  14:32:03  edit monitor.py
  14:32:05  bash python3
  14:32:10  ⚡ compaction #2
  14:32:15  error: File not found

  ────────────────────────────────────────────────────────────
  stats  details  log  export  sessions  config  ?help  quit
```

## Usage

```bash
# Auto-detect the active session in current directory
python3 claude-code-monitor/monitor.py

# Monitor a specific session by ID
python3 claude-code-monitor/monitor.py abc12345

# List recent sessions
python3 claude-code-monitor/monitor.py --list

# Efficiency chart (standalone)
python3 claude-code-monitor/monitor.py --chart
python3 claude-code-monitor/monitor.py --chart abc12345

# Or via claudetui CLI
claudetui chart
```

Run it in a separate terminal while Claude Code is working.

## Keyboard Shortcuts

| Key | Action |
|-----|--------|
| `s` | Run **session-stats** — full breakdown, token sparkline, tool usage |
| `d` | Run **session-manager show** — detailed session view |
| `l` | **Event log** — scrollable log with filtering and live auto-scroll |
| `w` | **Efficiency chart** — token waste per segment, `v` to toggle horizontal/vertical |
| `e` | **Export** session as markdown file |
| `o` | Run **session-manager list** — browse sessions for this project |
| `c` | **Settings panel** — compaction threshold, auto-compact toggle, sparkline config |
| `?` | Toggle **help overlay** with all features and shortcuts |
| `q` | Quit the monitor |

Press any key after viewing a report to return to the live dashboard.

## Features

- **Matrix rain header** — animated binary rain at 100ms, smooth cursor-positioned updates
- **Turn timer** — `⏱ 12s` shows how long Claude has been working on the current response, color-coded by duration
- **Live duration** — elapsed time updates every second
- **Activity indicator** — `● ACTIVE` / `● WORKING` / `○ IDLE 30s` based on transcript staleness
- **Token breakdown bar** — visual bar showing input/cache/output proportions with percentages
- **Current vs Session** — split activity view: current turn (this question/answer) and full session totals
- **Mini event log** — last 8 timestamped events: tool calls, errors, compactions
- **Full log viewer** — `l` opens scrollable log with `f` to filter (all/errors/bash/edits/search/agents/skills/compactions) and `a` for live auto-scroll
- **Green pulse** — separator flashes bright green when new data arrives
- **Compaction alert** — `⚡ JUST COMPACTED` highlight after compaction events
- **Activity tracking** — files edited, new files created, lines added/removed, tool breakdown
- **Live tool trace** — last 5 tool calls shown as `read file → edit file → bash python3`
- **Last error message** — displayed inline with word wrapping
- **Terminal resize** — adapts bar width, sparkline, and layout to terminal size
- **Auto-follow** — detects and switches to new sessions when current one goes idle
- **Project-scoped sessions** — `o` key shows only sessions for the current project, not all projects
- **Interactive hotkeys** — launch stats, details, sessions, export without leaving the monitor
- **Help overlay** — press `?` for full feature and shortcut reference
- **Alternate screen buffer** — clean terminal, tool output stays in normal scrollback
- **Per-turn token sparkline** — shows output tokens per turn (scaled to peak), recent turns at full resolution, compaction markers (`↓`)
- **Compaction prediction** — estimated turns until next auto-compaction
- **Auto-compact window** — context bar and predictions measure against the window the session compacts in (400K by default on 1M models, or your `/autocompact` setting), not the model's full window
- **Plan usage bars** — session (`S`) and weekly (`W`) limits, plus a bar for each model-scoped limit your plan has (e.g. `F 84% ⏱ 40h17m Fable weekly`)
- **Agent tracking** — logs agent/subagent spawns and completions in the event log; CURRENT section shows active/total agents per turn
- **Skill tracking** — logs skill and slash command invocations in the event log; CURRENT section shows active skill while running
- **Efficiency chart** — `w` hotkey or `claudetui chart` standalone; horizontal/vertical bar chart showing 4-component token breakdown per segment: system (cyan), summary (yellow), useful (green), headroom (gray). Press `?` for metric explanations. Live updates as the session progresses
- **Context efficiency score** — real-time percentage showing useful vs wasted tokens (summaries + headroom)
- **EMA compaction predictor** — exponential moving average weighted on recent user turns for more accurate "turns left" prediction

## Settings

Shared config file at `~/.claude/claudeui.json` (hot-reloads while running):

```json
{
  "sparkline": {
    "mode": "tail",
    "merge_size": 2
  }
}
```

| Setting | Values | Description |
|---------|--------|-------------|
| `sparkline.mode` | `"tail"` (default), `"merge"` | `tail` shows last N turns at full resolution; `merge` combines turns into buckets |
| `sparkline.merge_size` | number (default: `2`) | How many turns to merge per bar in merge mode |

## Testing

```bash
python3 claude-code-monitor/test_monitor.py -v
```

35 tests covering transcript parsing, waste model, segment building, chart rendering, and format helpers.

## Requirements

- Python 3.13+, stdlib only — no external dependencies
- Optional: sibling tools (`claude-code-session-stats/`, `claude-code-session-manager/`) for hotkey integration
