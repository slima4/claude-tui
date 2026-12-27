# AGENTS.md

## Quick Commands

```bash
python3 claudetui.py monitor         # test monitor
python3 claudetui.py chart           # test efficiency chart
python3 claudetui.py mode custom      # test configurator TUI
python3 claudetui.py --help           # test dispatcher
python3 claudetui.py stats --days 7   # test session stats
PYTHONPATH=. python3 claude-code-monitor/test_monitor.py -v           # monitor tests
PYTHONPATH=. python3 claude-code-sniffer/test_sniffer.py -v           # sniffer tests
PYTHONPATH=. python3 claude-code-statusline/test_statusline.py -v     # statusline tests
PYTHONPATH=. python3 test_claudetui.py -v                             # dispatcher and session stats tests
PYTHONPATH=. python3 claude_tui_core/test_core.py -v                  # core tests
PYTHONPATH=. python3 claude_tui_components/test_components.py -v      # component tests
PYTHONPATH=. python3 claude-code-commands/tui/test_lib.py -v          # slash-command tests
```

## Testing

Run all seven suites from the repo root before and after refactoring.

## Gotchas (hard-won knowledge)

- **`python3 claudetui.py uninstall`** removes the repo directory! Use with caution - it deletes the git repo folder

- **Usage API rate limiting**: The OAuth usage API frequently returns 429 errors. `claude_tui_core/network.py` handles exponential backoff (2min → 4min → 8min) and preserves cache.

- **Model Data**: Centralized in `claude_tui_core/models.py`. Prices are matched by substring, first match wins: a new model goes above the broader key its ID contains (`claude-opus-5-6` above `claude-opus-5`).
- **Status Page / Usage**: Centralized logic in `claude_tui_core/network.py`.
- **Widget API**: `widget_fn(frame, ratio) -> list[str]` must return exactly 3 rows.

## Local Development

Test tools directly without modifying `~/.claude/settings.json`:
```bash
python3 claudetui.py monitor
python3 claudetui.py chart
```

To test statusline locally, edit `~/.claude/settings.json` to point to your repo path instead of installed path.

## Release

1. Bump `_FALLBACK_VERSION` in `claudetui.py`
2. Commit, tag (`git tag v0.X.Y`), push with `--tags`

## Key Files

- Entry point: `claudetui.py` (routes subcommands to tools)
- Shared UI Library: `claude_tui_components/` (holds `build_progress_bar`, `build_sparkline`, ANSI colors, string utils)
- Shared Logic Core: `claude_tui_core/` (models, network, settings/hot-reload)
- Each tool in its own directory, self-contained with README
- Config: `~/.claude/claudeui.json` (hot-reloads, no restart needed)
- Tests: one suite per tool or shared package, listed under Quick Commands