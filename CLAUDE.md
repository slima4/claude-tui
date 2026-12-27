# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

ClaudeTUI is a collection of standalone utilities for Claude Code. Each tool lives in its own subdirectory with its own README.

### Top-Level Scripts

- `claudetui.py` — CLI dispatcher. Routes all `claudetui *` subcommands to the correct tool. Detects version from git tags, falls back to `_FALLBACK_VERSION`. Also implements the `sniff` launcher (auto-detects sniffer port, sets `ANTHROPIC_BASE_URL`, execs `claude`).
- `claude-ui-mode.py` — Statusline mode switcher. `claudetui mode full|compact|custom`. The `custom` subcommand launches a curses TUI for toggling components.
- `install.sh` / `uninstall.sh` — Configures `~/.claude/settings.json` (statusLine, hooks), installs commands to `~/.claude/commands/tui/`, symlinks `claudetui` to PATH.

## Tools

### claude-code-statusline

Real-time status bar for Claude Code. Single-file script.

- Entry point: `claude-code-statusline/statusline.py`
- Reads session JSON from stdin (provided by Claude Code's `statusLine` feature)
- Context size, used tokens, session cost, duration, and rate-limit usage are read directly from the stdin JSON (`context_window.*`, `cost.*`, `rate_limits.*`) — not recomputed
- Parses the transcript JSONL file only for what stdin does not provide: compaction events, tool calls, errors, turns, cache ratio, thinking blocks, and context history/growth
- Three modes: `full` (3-line), `compact` (1-line), `custom` (configurable). Switch via `claudetui mode`
- Custom config: `~/.claude/claudeui.json` under `"custom"` key, with `is_visible(line, component)` helper
- Pluggable widget system (3x7 grid): `matrix`, `hex`, `bars`, `progress`, `none`
- Context window: the bar measures against the **auto-compact window** (where the session compacts), not the model's window. stdin `context_window.context_window_size` is the model's window (1M); the auto-compact window is resolved by `claude_tui_core/context_window.py` and stored as `context_limit` (the model's own window is kept as `model_context_limit`)
- Context fill ratio: `total_input_tokens / context_limit`. stdin `used_percentage` is a whole number counted against the auto-compact window, so it is not used for the ratio (only as the fallback when no token count has arrived); `window_from_used_percentage()` uses it to confirm which window the session is on — the expected one, the model's full window, or a custom size
- Terminal width: read from the `COLUMNS` env var Claude Code sets (stdout is captured, so ioctl/tput cannot detect it)
- `install.sh` sets `refreshInterval` on the `statusLine` config so duration, rate-limit reset countdowns, and git state stay fresh while the session is idle
- Rate-limit usage (5h / 7d): read from stdin `rate_limits` (Pro/Max only); no OAuth call from the statusline. A window the plan does not have is absent or null (weekly-only plans send no `five_hour`) and draws no bar. Model-scoped limits are not in stdin; the statusline shows them from the usage cache the monitor writes (`cached_scoped_limits()`, file only, while under 30 minutes old), on the weekly bar's line (each on its own row when they don't fit side by side)
- Compact mode fits its one line to `COLUMNS` less the right-edge buffer (`_fit_plan_bars()` in `render.py`): plan bars shrink to 10 cells, then model-scoped limits drop their names, then the plan bar furthest from its limit is dropped
- Fitting counts terminal columns, not characters: `display_width()` / `truncate()` in `claude_tui_components/utils.py` count wide characters (`⚡`) and `⏱` as two columns. Full-mode lines leave room for the widget column (`DisplayState.widget_column`, 0 with widget `none`)
- Compaction prediction: fixed 33k buffer model (`context_limit - COMPACT_BUFFER`), not percentage-based
- Progress bar: smooth true-color RGB gradient (`_lerp_rgb`) across 5 color stops (green→teal→yellow→peach→pink); percentage color scales relative to compaction ceiling

### claude-code-session-stats

Post-session analytics tool. Single-file script.

- Entry point: `claude-code-session-stats/session-stats.py`
- CLI tool — parses transcript JSONL files from `~/.claude/projects/`
- Generates cost breakdown, token sparkline, tool usage, file activity reports
- Main chat / Subagents: the session report and the summary show both groups' responses, tokens and cost (`session_usage()` in `claude_tui_core/models.py`). `report["usage"]` holds both; `report["tokens"]` and `report["cost"]` are the main chat's alone
- `--days N` picks sessions by when they were last written to and counts each in full; `--since DATETIME` counts only lines written from then on, in every session used after it by its main chat or a subagent. Mutually exclusive
- The summary passes one `ResponseCounter` to all sessions, since sessions can share responses
- "Agent calls" is the launches made by the main chat; the number of subagents is distinct transcript names, which includes subagents started by other subagents
- The only transcript-based tool that reads subagent transcripts: monitor, session manager and slash commands count the main chat only

### claude-code-session-manager

Session browser and manager. Single-file script.

- Entry point: `claude-code-session-manager/session-manager.py`
- Subcommands: `list`, `show`, `resume`, `diff`, `export`
- Reads from `~/.claude/projects/` directory structure

### claude-code-commands

Custom slash commands for in-session analytics. Markdown files installed to `~/.claude/commands/tui/`.

- Commands: `session` (full report), `cost` (spending breakdown), `perf` (tool efficiency), `context` (growth curve)
- Each command instructs Claude to read the current transcript JSONL and present formatted analysis
- No external dependencies — commands are pure markdown prompts
- Transcript of the current directory's newest session found by `find_transcript()` (`claude_tui_core/projects.py`)

### claude-code-monitor

Live session dashboard for a separate terminal.

- Entry point: `claude-code-monitor/monitor.py`
- Shared library: `claude-code-monitor/lib.py` (transcript parsing, formatting, constants, pricing)
- Chart module: `claude-code-monitor/chart.py` (efficiency chart rendering and segment building)
- Tests: `claude-code-monitor/test_monitor.py` (see Testing section for how to run)
- Watches transcript file for changes, refreshes on file change
- Args: none (auto-detect), `<session-id>`, `--list`, or `--chart [session-id]`
- Hotkeys: `s` stats, `d` details, `l` log viewer, `w` efficiency chart, `e` export, `o` sessions, `c` config, `i` Claude status, `?` help
- Efficiency chart: `w` hotkey or `claudetui chart` standalone — 4-component bar chart: system (cyan), summary (yellow), useful (green), headroom (gray). Press `?` for info overlay. Live updates via transcript file polling
- Log viewer: `f` cycles filter (all/errors/bash/edits/search/agents/skills/compactions), `a` toggles live auto-scroll
- Agent tracking: logs spawns/completions in event log; CURRENT section shows active/total agents per turn
- Skill tracking: logs skill invocations in event log; CURRENT section shows active skill while running
- Context window: `r["context_limit"]` is the auto-compact window for the transcript's model (`get_auto_compact_window()`); it widens to the model's window (`r["model_context_limit"]`) once a segment clearly outgrows it (`widen_for_overshoot()`). Each compaction event records the window its segment ran in as `evt["limit"]`, which the waste model and efficiency chart use for headroom
- Plan usage bars: `S` (5h) and `W` (7d) from the usage API, plus one bar per model- or surface-scoped limit in its `limits` list (`format_usage_scoped()`), e.g. `F 84% … Fable weekly`
- Compaction prediction: fixed 33k buffer model; progress bar colors scale to compaction ceiling

### claude-code-sniffer

API call interceptor proxy. Single-file script (imports the shared `claude_tui_core`).

- Entry point: `claude-code-sniffer/sniffer.py`
- Transparent HTTP proxy using `ANTHROPIC_BASE_URL=http://localhost:PORT`
- Receives plain HTTP from Claude Code, forwards to `https://api.anthropic.com` over HTTPS
- Upstream is configurable (`Upstream` / `parse_upstream` in `sniffer.py`): `--upstream URL`, else `CLAUDETUI_UPSTREAM`, else an inherited `ANTHROPIC_BASE_URL`, else the Anthropic default. Handles http/https, non-default ports, and base path prefixes (prefix is prepended to the incoming path). Refuses/ignores an upstream pointing at its own listen port
- Gateway extras: `CLAUDETUI_UPSTREAM_TOKEN` injects `Authorization: Bearer` when the client sent none; `--insecure` / `CLAUDETUI_UPSTREAM_INSECURE` skips upstream TLS verification. Both apply only to a custom upstream — ignored (env) or fatal (flag) when the upstream is the Anthropic default, so a stale export can't weaken the Anthropic path
- Captures raw request/response bodies, HTTP headers, latency, SSE streaming events
- Console shows: tokens, cost, latency, traffic size, cache ratio, content block types, tool names, sub-agents
- Content block types: `T`=thinking, `t`=text, `U`=tool_use, `S`=server_tool_use, `W`=web_search_tool_result, `M`/`m`=mcp
- Sub-agent tracking: detects sub-agents by the `Agent` tool missing from the request tool list (session IDs are shared); groups by model + system_length for labeling. A sub-agent that can start its own has the tool and is taken for the main session
- Compaction detection: main-session only (sub-agents ignored), per-session-ID to avoid false positives across sessions; triggers on >50% message count drop or >70% body size drop
- Logs to `~/.claude/api-sniffer/sniffer-{timestamp}.jsonl`
- CLI: `claudetui sniffer [--port PORT] [--upstream URL] [--insecure] [--full] [--no-redact] [--quiet]`
- Launch helper: `claudetui sniff [--port PORT] [claude args...]` — auto-detects sniffer port, falls back to direct launch
- Multi-port: each sniffer writes `~/.claude/api-sniffer/.port.{PORT}`, cleaned up on shutdown
- API keys redacted from logs by default; log files created with `0o600` permissions

### claude-code-hooks

Claude Code hooks for automatic in-session context. Three hook scripts:

- `claude-code-hooks/session-heatmap.py` — SessionStart: shows file activity hotspots from sessions run in the project directory or below it (not in sibling directories that share its name prefix)
- `claude-code-hooks/post-edit-deps.py` — PostToolUse (Edit|Write): shows reverse dependencies
- `claude-code-hooks/pre-edit-churn.py` — PreToolUse (Edit|Write): warns about high-churn files
- Configured via `hooks` in `~/.claude/settings.json`

### Shared Settings (`claude_tui_core/settings.py`)

- Config file: `~/.claude/claudeui.json` — shared between statusline and monitor
- Hot-reloads: Core module re-reads on file change via `mtime` check, no restart needed
- Loader: `load_settings()` / `get_setting(*keys, default=...)` in `claude_tui_core/settings.py`

### Projects (`claude_tui_core/projects.py`)

- Claude Code keeps a session's transcript in `~/.claude/projects/<folder>/`, where the folder is the session's directory with **every character other than a letter or digit** turned into `-` (`/Users/me/my app.v2` → `-Users-me-my-app-v2`); past 200 characters it cuts the name and appends a hash, which `project_dir()` finds by the cut and confirms by the transcript's `cwd`
- The folder name can't be turned back into a path (a `-` may have been `/`, `.`, space or `-`). Names and paths shown to the user come from the `cwd` the transcript records (`project_path()`, `project_name()`), never from decoding the folder name
- `find_transcript(cwd)` (monitor, slash commands), `session_transcripts(cwd, subdirectories=True)` (hooks), `matches_project()` (`--project` filters, compared the way folders are named)
- A session's subagents have their own transcripts in `<folder>/<session-id>/subagents/`, including those started by other subagents: `subagent_transcripts(transcript)`. The main transcript holds only the calls that launched them, not their usage

### Context Window (`claude_tui_core/context_window.py`)

- A model's context window (1M on current models) is only the upper bound. Claude Code compacts at its **auto-compact window**, 400K by default on those models (`MODEL_AUTO_COMPACT_WINDOW` in `models.py`), so with the fixed 33k buffer compaction lands near 367K
- `get_auto_compact_window(model_id)` follows Claude Code's precedence: `CLAUDE_CODE_AUTO_COMPACT_WINDOW` (environment, then the `env` block of `~/.claude/settings.json`), then `modelSettings.<model>.autoCompactWindow`, then top-level `autoCompactWindow`, then the model default; never more than the model's window
- `compaction_ceiling(window)` is where a session in that window compacts: the window less `COMPACT_BUFFER`, earlier when `CLAUDE_AUTOCOMPACT_PCT_OVERRIDE` asks for it. The statusline, monitor and slash-command predictions all count turns left to it, not to the window
- Project settings (`.claude/settings.local.json`, then `.claude/settings.json`) are read ahead of the user's when the project is known: the statusline takes it from stdin `workspace`, the monitor and slash commands from the transcript's `cwd`. Managed settings and a window set for one launch are not visible; the statusline recovers those from stdin `used_percentage`, and transcript-based tools fall back to the model's window when a segment overshoots by more than 25%
- Tests set `CLAUDE_CONFIG_DIR` to an empty directory so they don't read the developer's own Claude Code settings

### Pricing and Token Totals (`claude_tui_core/models.py`)

- `MODEL_PRICING` is matched by substring, first match wins: keep a specific key (`claude-fable-5-2`) above the family key it contains (`claude-fable-5`). A new model without an entry silently takes the family's price, so add one for each release, with its alias in `FUZZY_PRICING_ALIASES`
- Bare aliases (`opus`, `sonnet`) also catch unlisted IDs that contain the word; they are not "the latest model"
- Cache writes are priced by TTL: `usage.cache_creation` splits them into 5-minute (1.25x input, the `cache_write` rate) and 1-hour (2x input) tokens. The main chat writes to the 1-hour cache, subagents to the 5-minute one. Use `split_cache_creation()` + `cache_write_cost()`; totals carry the 1-hour share as `cache_creation_1h`
- A `compact_boundary` marker records the exact context size before compaction (`compactMetadata.preTokens`); `compaction_pre_tokens()` reads it, and the parsers fall back to the last response's snapshot when it is missing
- Claude Code writes one transcript line per content block, each repeating the whole response's `usage`. Use `ResponseCounter` (`claude_tui_core/models.py`) — `new_response()`, `new_thinking()`, `add_usage()` — or every response is counted two or three times. Sparkline bars and per-response rows follow the same rule (one per `message.id`). Context size is a snapshot of the latest line and needs no such care, except that a synthetic assistant line (an error or interrupted request, model `<synthetic>`) carries all-zero usage and is not a snapshot
- `session_usage(transcript, subagents, since, counter)` returns `{"main", "subagents"}` usage groups, each response priced by its own model; `total_usage()` adds groups up. Share one `counter` between calls whose results are summed
- A forked session gets a copy of its parent's subagent transcripts, whose lines keep the parent's `sessionId`. `session_usage()` counts them for the parent, and for the fork only when the parent's transcript is gone; adding up per-file totals counts them twice

### Claude Status Page Integration (`claude_tui_core/network.py`)

- API: Atlassian Statuspage v2 (`https://status.claude.com/api/v2/summary.json`)
- Cache: `~/.claude/api-status-cache.json` with background refresh support
- Indicator: shows status indicator on line2/monitor header when not operational

### Plan Usage Integration (`claude_tui_core/network.py`)

- API: OAuth usage endpoint (`https://api.anthropic.com/api/oauth/usage`)
- Response: `five_hour` / `seven_day` windows (either can be null) plus a `limits` list holding every limit the plan enforces, including model-scoped ones (`kind: "weekly_scoped"`, `scope.model.display_name`); the cache keeps the list
- Auth: Redundant token sources (Env, Credentials JSON, macOS Keychain)
- Implementation: Centralized `fetch_usage()` and `format_usage_*` helpers

## Testing

Run from the repo root with `PYTHONPATH=.` so the suites can import the shared
`claude_tui_core` / `claude_tui_components` packages:

```bash
PYTHONPATH=. python3 claude-code-monitor/test_monitor.py -v      # monitor: parsing, waste model, chart
PYTHONPATH=. python3 claude-code-sniffer/test_sniffer.py -v      # sniffer: formatters, SSE, session tracker, compaction
PYTHONPATH=. python3 claude-code-statusline/test_statusline.py -v # statusline: input parsing, rendering, context limits
PYTHONPATH=. python3 test_claudetui.py -v                        # dispatcher: version detection, sniffer discovery, installed wrapper, tools run without PYTHONPATH, session stats
PYTHONPATH=. python3 claude_tui_core/test_core.py -v             # core: pricing, cache-write TTL, usage counting, main chat vs subagents, auto-compact window, usage bars, project lookup
PYTHONPATH=. python3 claude_tui_components/test_components.py -v # components: progress bars, sparklines, lines
PYTHONPATH=. python3 claude-code-commands/tui/test_lib.py -v     # slash-command lib: transcript parsing, cost, context window
```

`tests.yml` runs all seven suites plus the syntax check on every push to main
and every PR, on Linux and macOS.

Quick syntax check for all tools:
```bash
python3 -c "import py_compile; [py_compile.compile(f, doraise=True) for f in ['claude-code-statusline/statusline.py', 'claude-code-monitor/lib.py', 'claude-code-monitor/monitor.py', 'claude-code-monitor/chart.py', 'claude-code-sniffer/sniffer.py', 'claude-code-commands/tui/lib.py', 'claudetui.py']]"
```

Run tests before and after refactoring to verify no regressions.

## Local Development

Each entry point puts the directory above it (the repo root, or `libexec` in the Homebrew install) on `sys.path`, so every tool and hook also runs as plain `python3 <script>` without the dispatcher's `PYTHONPATH`. To test local changes to the statusline or hooks, update `~/.claude/settings.json` to point to your local repo instead of the installed path:

```json
{
  "statusLine": {
    "type": "command",
    "command": "python3 /path/to/your/repo/claude-code-statusline/statusline.py"
  }
}
```

The same applies to hook commands — replace the installed path with your local repo path. Remember to restore the original path when done testing (or re-run `./install.sh`).

`claudetui` and its subcommands can be tested directly without changing settings:
```bash
python3 claudetui.py monitor         # test the monitor
python3 claudetui.py chart           # test efficiency chart standalone
python3 claudetui.py mode custom     # test the configurator TUI
python3 claudetui.py mode --help     # test CLI
python3 claudetui.py --help          # test dispatcher
```

## Release Workflow

1. Bump `_FALLBACK_VERSION` in `claudetui.py`
2. If you added/renamed/removed a `claude_tui_*` shared package, update `.brew-manifest.json` to match (the `manifest-check.yml` CI fails otherwise)
3. Commit, tag (`git tag v0.X.Y`), push with `--tags`
4. `release.yml` fires automatically: creates the GitHub Release, computes the tarball SHA256, opens a PR against `slima4/homebrew-claude-tui` with the bumped url + sha256
5. Wait for the tap PR's `Test formula` checks to go green, then merge

Version is auto-detected from git tags at runtime; fallback used for curl/brew installs.

## Brew packaging contract

The Homebrew formula lives at [`slima4/homebrew-claude-tui`](https://github.com/slima4/homebrew-claude-tui). Two things to know when changing this repo:

- **`.brew-manifest.json`** enumerates every top-level `claude_tui_*` shared package. The formula reads it at install time to know what to import-test. If you add `claude_tui_widgets/`, also add `"claude_tui_widgets"` to `shared_packages` in the manifest. The `manifest-check.yml` workflow enforces this on every push/PR.
- **The formula installs both `claude-code-*` and `claude_tui_*` directories** under `libexec/`. The dispatcher (`claudetui.py`) injects `libexec` into `PYTHONPATH` so subcommands can import the shared packages. Don't move files between top-level dirs without checking the formula.

## Gotchas

- **`python3 claudetui.py uninstall`** removes the repo directory!
- **Wrapper scrubs `PYTHONHOME`/`PYTHONPATH`**: the `claudetui` wrapper runs Python without them, since an inherited value points at someone else's interpreter and aborts startup. The originals travel in `CLAUDETUI_ORIG_PYTHONHOME` / `CLAUDETUI_ORIG_PYTHONPATH`, and the two places that launch `claude` — `claudetui sniff` and `claudetui sessions resume` — restore them first (`_restore_python_env()` in `claudetui.py`, an inline copy in `session-manager.py`). The wrapper is written twice — `install.sh` and the brew formula in the tap — so change both together.
- **OAuth Rate Limiting**: Usage API frequently returns 429. `claude_tui_core/network.py` handles exponential backoff (2min → 4min → 8min) and preserves cache.
- **Widget API**: Widget functions have signature `widget_fn(frame, ratio) -> list[str]` returning exactly 3 rows.
- **Model Registry**: Centralized in `claude_tui_core/models.py`. Sniffer uses a fuzzy-matching wrapper to support abbreviated model IDs.

- Shared UI elements (progress bars, sparklines, string truncation, and colors) are centralized in `claude_tui_components/`.
- Shared domain logic (models, pricing, network, settings) is centralized in `claude_tui_core/`.
- Both core libraries are injected via `PYTHONPATH` during subprocess execution in `claudetui.py`.
- Python 3.13+, stdlib only — no external dependencies
- All tools parse Claude Code's JSONL transcript format from `~/.claude/projects/`
- MIT licensed
