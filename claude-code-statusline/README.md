# Claude Code Status Line — Context Window Monitor

![Compact mode](../assets/statusline-compact.png)

To run in compact mode, select it with `claudetui mode compact`.

A lightweight Python script that adds a real-time context window usage indicator to [Claude Code](https://docs.anthropic.com/en/docs/claude-code)'s status line.

```
 0100101 ▏▮▮▮▮▮▮▮▮▮▮▏▯▯▯▯▯▯▯▯▯▯▯┆▯▕ C 42% ⚡169.6k/400.0k ⋮ ETA 27 turns ⋮ Fable 5.2 ⋮ ▆▆▇▇▇▇▇▇▇▇▇▇▇▇▇▇▇███ ⋮ $4.87 ⋮ ⏱ 36m ⋮ CMP 0x ⋮ 100% eff ⋮ #a1b2c3d4
 1110111 ▏▮▮▮▌▯▯▯▯▯▯▯▯▯▯▯▯▯▯▯▯▯▯▯▯▕ S 15% ⏱ 2h09m ⋮ main ⋮ TRN 18 ⋮ FIL 5 ⋮ ERR 0 ⋮ CAC 99% ⋮ THK 18 ⋮ ~$0.27/turn
 0011100 ▏▮▮▮▮▮▮▮▮▮▮▮▍▯▯▯▯▯▯▯▯▯▯▯▯▕ W 48% ⏱ 51h11m
         read app2.py → edit app2.py ⋮app2.py×1
```

Three-line layout:

- **Line 1** — context bar (progress + tokens), compaction prediction, model, sparkline, cost, duration, compactions, session ID
- **Line 2** — 5-hour usage bar, then project telemetry: git branch, turns, files, errors, cache, thinking, cost/turn
- **Line 3** — weekly usage bar and any model-scoped limit beside it (on a row of its own when they don't fit side by side), then tool trace + file edits

Two modes available — **full** (3-line, default) and **compact** (1-line):

```
 Fable 5.2 ⋮ ▏▮▮▮▮▮▮▮▮▮▮▏▯▯▯▯▯▯▯▯▯▯▯┆▯▕ C 42% ⚡169.6k/400.0k ⋮ ▏▮▮▮▌▯▯▯▯▯▯▯▯▯▯▯▯▯▯▯▯▯▯▯▯▕ S 15% ⏱ 2h09m ⋮ ▏▮▮▮▮▮▮▮▮▮▮▮▍▯▯▯▯▯▯▯▯▯▯▯▯▕ W 48% ⏱ 51h11m
```

A plan without a 5-hour limit sends no 5-hour window, and its bar is left out.

Compact mode fits the line to the terminal (less the right-edge buffer). When it runs short of room, the plan bars shrink, then model-scoped limits drop their names (`F 88% ⏱ 71h59m`), then the plan bar furthest from its limit goes, so the limits closest to their cap stay longest.

Switch anytime: `claudetui mode compact` / `claudetui mode full` (restart Claude Code after).

Full mode — three-line layout with Matrix binary rain animation on the left:

- **Matrix rain** — animated 3×7 binary rain with true RGB Matrix colors (`#003B00` dark trail, `#03A062` classic green, `#00FF41` bright phosphor). Each character keeps its color as it falls down. Advances one frame per tool call.
- **Line 1** — context bar (progress + percentage + tokens), compaction prediction, model, sparkline, cost, duration, compactions, session ID
- **Line 2** — 5-hour usage bar (progress + percentage + reset time), then project telemetry: git branch, turns, files, errors, cache ratio, thinking count, cost/turn, agents
- **Line 3** — weekly usage bar (progress + percentage + reset time) and any model-scoped limit, then tool trace + file edits

## Features

- **Context usage** — progress bar measured against the auto-compact window, with a `┆` tick where the session compacts
- **Session usage** — 5-hour limit progress bar with percentage and reset time (Pro/Max plans that have one)
- **Weekly usage** — weekly plan limit progress bar with percentage and reset time
- **Per-turn token sparkline** — shows output tokens per turn (scaled to peak); recent turns at full resolution, compactions marked with `↓`
- **Session cost** — Claude Code's own cost estimate for the session
- **Cost per turn** — average cost per conversation turn
- **Session duration** — how long since the first message
- **Compact count** — how many times auto-compaction has fired
- **Compaction prediction** — estimated turns until next compaction, color-coded (green >30, yellow >15, orange >5, red ≤5)
- **Turn count** — number of user messages in the session
- **Thinking count** — how many responses used extended thinking
- **Working files** — number of unique files Claude has read or edited
- **Cache hit ratio** — percentage of input tokens served from cache (green ≥70%, yellow ≥40%, orange <40%)
- **Git diff stats** — `+lines -lines` changed in the working tree
- **Tool errors** — count of failed tool calls this session
- **Sub-agent count** — number of spawned sub-agents (shown when > 0)
- **Live activity trace** — last 6 tool calls with file targets, plus edit counts per file this turn
- **Matrix rain animation** — binary rain with true RGB Matrix palette, animated per tool call
- **Model name**, **git branch**, and **session ID**

## Why?

Claude Code measures a conversation against its auto-compact window: 400K tokens by default on models with a 1M context window, or whatever you set. It compacts about 33K before the window fills (near 367K by default), or earlier if `CLAUDE_AUTOCOMPACT_PCT_OVERRIDE` says so, and until then gives little sign of how close you are. This status line helps you:

- Decide when to `/compact` or start a new session
- Track how much a session is costing you
- See how many compactions have happened (high count = consider a fresh session)
- Understand how many files are in play

## Requirements

- Python 3.13+
- Claude Code with `statusLine` support

No external dependencies — stdlib only.

## Installation

### Option 1: Clone the repository

```bash
git clone https://github.com/slima4/claude-tui.git
```

Add to your Claude Code settings (`.claude/settings.local.json` in your project, or `~/.claude/settings.json` globally):

```json
{
  "statusLine": {
    "type": "command",
    "command": "python3 /absolute/path/to/claude-tui/claude-code-statusline/statusline.py"
  }
}
```

### Option 2: Copy the script

Download `statusline.py` anywhere you like and point the config at it:

```json
{
  "statusLine": {
    "type": "command",
    "command": "python3 ~/.claude/scripts/statusline.py"
  }
}
```

## How it works

Claude Code passes session metadata as JSON via stdin to status line commands. The script:

1. Reads the session JSON: model, context size, cost, duration, plan usage (`rate_limits`), transcript path, session ID
2. Resolves the auto-compact window the context is measured against: your `CLAUDE_CODE_AUTO_COMPACT_WINDOW` or `autoCompactWindow` setting, else Claude Code's default for the model, cross-checked against Claude Code's own percentage
3. Parses the transcript only for what stdin does not carry: compactions, turns, tool calls, errors, cache ratio, thinking, and context growth
4. Renders the status bar with a live activity trace

## Customize

Toggle individual components, pick a widget, or apply a preset — all from an interactive TUI:

```bash
claudetui mode custom
```

<p align="center">
  <img src="../assets/configurator.png" alt="Statusline Configurator" width="600">
</p>

Or use CLI flags for non-interactive configuration:

```bash
claudetui mode custom -p focused          # apply preset
claudetui mode custom -w hex              # change widget
claudetui mode custom --hide model,cost   # hide specific components
claudetui mode custom -l                  # list current config
```

Three presets included: **all** (everything visible), **minimal** (essentials only), **focused** (hides noise like model, cost, session ID).

## Widgets

The left-side animation area is pluggable. Set the `STATUSLINE_WIDGET` env var to switch:

| Widget | Description |
| ------ | ----------- |
| `matrix` | Binary rain with true RGB Matrix colors (default) |
| `hex` | Hex rain with true RGB Matrix colors |
| `bars` | Equalizer bars pulsing in a wave pattern |
| `progress` | Vertical context usage meter (color matches context bar) |
| `none` | No widget — just the status lines |

```json
{
  "statusLine": {
    "type": "command",
    "command": "STATUSLINE_WIDGET=bars python3 /path/to/statusline.py"
  }
}
```

## Settings

Shared config file at `~/.claude/claudeui.json` (hot-reloads):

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

## Debugging

`statusline.py` runs frequently (every Claude Code status refresh), so debug output is disabled by default.

To temporarily enable diagnostics, set:

```bash
STATUSLINE_DEBUG=1
```

When enabled, internal warnings are written to **stderr** with a `[statusline]` prefix. This can help diagnose cache/lock, parsing, or API fallback issues without changing normal statusline output.

## Context bar color thresholds

The bar itself runs a smooth green → pink gradient. The percentage is colored by how far the session is toward the point where it compacts (the window less a 33K buffer, about 92% of a 400K window):

| Share of the way to compaction | Color  | Meaning                        |
| ------------------------------ | ------ | ------------------------------ |
| < 60%                          | Green  | Plenty of room                 |
| < 85%                          | Yellow | Getting busy, plan accordingly |
| < 95%                          | Orange | Consider compacting soon       |
| ≥ 95%                          | Red    | Compaction is imminent         |

## Limitations

- An auto-compact window set only for one launch, or in managed settings, is not read directly; the statusline infers it from Claude Code's own percentage. User and project settings are read
- Model-scoped limits (such as a separate weekly limit for one model) are not in the stdin JSON. The statusline shows them next to the weekly bar from the usage cache `claudetui monitor` keeps, while that cache is under 30 minutes old
- After auto-compaction, the numbers may not reset immediately until the next API response
- Cost is Claude Code's own estimate — actual billing may differ slightly

## Credits

Inspired by the discussion in [anthropics/claude-code#516](https://github.com/anthropics/claude-code/issues/516) and the community solutions shared there.

## License

MIT
