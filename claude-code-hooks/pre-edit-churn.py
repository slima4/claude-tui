#!/usr/bin/env python3
"""
PreToolUse Hook — High Churn File Warning

Before editing a file, checks if it's been frequently modified across
multiple sessions. Warns about high-churn files that may need
refactoring instead of more patches.

Hook event: PreToolUse (matcher: Edit|Write)
Output: Warning shown to Claude before editing.
Exit code: Always 0 (never blocks, just warns).
"""

import functools
import json
import os
import sys
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

# Run directly rather than through the claudetui dispatcher (which puts the
# shared packages on PYTHONPATH), the shared packages sit one level up: the
# repo root, or libexec in the Homebrew install.
_SHARED_ROOT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
if _SHARED_ROOT not in sys.path:
    sys.path.insert(0, _SHARED_ROOT)

from claude_tui_core.projects import session_transcripts

DAYS_LOOKBACK = 14
CHURN_THRESHOLD_SESSIONS = 3  # Warn if edited in 3+ sessions
CHURN_THRESHOLD_EDITS = 10    # Or if edited 10+ times total


def get_projects_dir():
    return Path.home() / ".claude" / "projects"


def find_project_transcripts(cwd):
    """Find recent transcripts of sessions run in cwd or below it."""
    cutoff = datetime.now(timezone.utc) - timedelta(days=DAYS_LOOKBACK)
    transcripts = []
    for jsonl_file in session_transcripts(cwd, root=get_projects_dir(),
                                          subdirectories=True):
        try:
            mtime = datetime.fromtimestamp(jsonl_file.stat().st_mtime,
                                           tz=timezone.utc)
        except OSError:
            continue
        if mtime >= cutoff:
            transcripts.append(jsonl_file)
    return transcripts


def normalize_path(path, base=""):
    """Absolute, symlink-free form of a path, a relative one taken from `base`.

    Older transcripts can record a relative path, and the same file can be
    reached through a symlink (/tmp and /private/tmp on macOS).
    """
    path = os.path.expanduser(path)
    if not os.path.isabs(path) and base:
        path = os.path.join(base, path)
    return _realpath(path)


@functools.lru_cache(maxsize=4096)
def _realpath(path):
    # Each hook run resolves every Edit/Write path in two weeks of transcripts,
    # mostly the same few files.
    return os.path.realpath(path)


def _is_target(fp, base, target):
    """Whether a recorded path names the file being edited. A malformed
    entry (not a string, an embedded NUL) names nothing."""
    if not isinstance(fp, str) or not fp:
        return False
    try:
        return normalize_path(fp, base) == target
    except ValueError:
        return False


def get_file_churn(file_path, transcripts, cwd=""):
    """Check how many sessions and total edits a file has across transcripts."""
    total_edits = 0
    sessions_with_edits = set()
    target = normalize_path(file_path, cwd)

    for t_path in transcripts:
        session_edits = 0
        session_id = ""

        try:
            with open(t_path, "r") as f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        obj = json.loads(line)
                    except json.JSONDecodeError:
                        continue

                    if not session_id and "sessionId" in obj:
                        session_id = obj["sessionId"]

                    if not isinstance(obj, dict) or obj.get("type") != "assistant":
                        continue
                    message = obj.get("message")
                    if not isinstance(message, dict):
                        continue

                    content = message.get("content", [])
                    if not isinstance(content, list):
                        continue

                    for block in content:
                        if not isinstance(block, dict) or block.get("type") != "tool_use":
                            continue
                        tool = block.get("name", "")
                        if tool not in ("Edit", "Write"):
                            continue
                        inp = block.get("input")
                        if not isinstance(inp, dict):
                            continue
                        fp = inp.get("file_path", inp.get("path", ""))
                        base = obj.get("cwd")
                        base = base if isinstance(base, str) else cwd
                        if _is_target(fp, base, target):
                            session_edits += 1

        except (FileNotFoundError, PermissionError):
            continue

        if session_edits > 0:
            total_edits += session_edits
            sessions_with_edits.add(session_id or str(t_path))

    return total_edits, len(sessions_with_edits)


def main():
    try:
        data = json.load(sys.stdin)
    except (json.JSONDecodeError, EOFError):
        return

    tool_input = data.get("tool_input", {})
    file_path = tool_input.get("file_path", tool_input.get("path", ""))
    if not file_path:
        return

    cwd = data.get("cwd", "")
    if not cwd:
        return

    transcripts = find_project_transcripts(cwd)
    if not transcripts:
        return

    total_edits, session_count = get_file_churn(file_path, transcripts, cwd)

    if session_count >= CHURN_THRESHOLD_SESSIONS or total_edits >= CHURN_THRESHOLD_EDITS:
        name = Path(file_path).name
        print(
            f"🔥 High churn: {name} has been edited {total_edits} times "
            f"across {session_count} sessions in the last {DAYS_LOOKBACK} days. "
            f"Consider if this file needs refactoring rather than more patches."
        )


if __name__ == "__main__":
    main()
