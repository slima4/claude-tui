"""Where Claude Code keeps each project's transcripts.

Claude Code stores a session's transcript in a folder under
``~/.claude/projects`` named after the directory the session runs in, with
every character other than a letter or digit turned into "-":
``/Users/me/my app.v2`` becomes ``-Users-me-my-app-v2``. Past 200 characters
it cuts the name and appends a hash of the path.

The name cannot be turned back into the path (a "-" may have been "/", ".",
" " or "-"), so the directory a project is in is read from the "cwd" field the
transcript records on its lines.
"""

import json
import os
import re
from pathlib import Path

# Claude Code cuts a longer folder name to this length and appends a hash.
MAX_NAME_LENGTH = 200

_NOT_ALNUM = re.compile(r"[^a-zA-Z0-9]")


def projects_dir():
    """The folder holding one folder of transcripts per project."""
    return Path.home() / ".claude" / "projects"


def project_dir_name(path):
    """The folder name Claude Code gives a project in `path`, before any cut."""
    return _NOT_ALNUM.sub("-", path)


def _names_match(name, folder):
    """True when `folder` is the folder Claude Code made for uncut `name`."""
    if len(name) <= MAX_NAME_LENGTH:
        return folder == name
    return len(folder) > MAX_NAME_LENGTH and folder.startswith(name[:MAX_NAME_LENGTH])


def transcripts(folder, since=None):
    """The session transcripts in a project folder, newest first.

    With `since` (a Unix time), only those modified at or after it.
    """
    try:
        found = [p for p in Path(folder).glob("*.jsonl") if p.is_file()]
    except OSError:
        return []
    if since is not None:
        found = [p for p in found if _mtime(p) >= since]
    return sorted(found, key=_mtime, reverse=True)


def subagent_transcripts(transcript, since=None):
    """The transcripts of the subagents a session ran, newest first.

    Claude Code keeps them next to the session's own transcript, in
    ``<session-id>/subagents/``. Subagents started by other subagents are in
    the same folder. With `since` (a Unix time), only those modified at or
    after it.
    """
    return transcripts(Path(transcript).with_suffix("") / "subagents", since)


def _mtime(path):
    try:
        return path.stat().st_mtime
    except OSError:
        return 0


def project_path(transcript):
    """The directory of the project a transcript belongs to, or "".

    Every line records the session's working directory as "cwd". It changes
    when the session changes directory, and a session moved to another
    directory (the desktop app does this) takes its transcript along, keeping
    the old lines. So the project's directory is the cwd its folder is named
    after; failing that, the first cwd the transcript records.
    """
    folder = Path(transcript).parent.name
    first = ""
    try:
        with open(transcript, encoding="utf-8", errors="replace") as f:
            for line in f:
                if '"cwd"' not in line:
                    continue
                try:
                    cwd = json.loads(line).get("cwd")
                except (json.JSONDecodeError, AttributeError):
                    continue
                if not isinstance(cwd, str) or not cwd:
                    continue
                if _names_match(project_dir_name(cwd), folder):
                    return cwd
                first = first or cwd
    except OSError:
        pass
    return first


def project_dir(cwd, root=None):
    """The folder holding transcripts of sessions run in `cwd`, or None."""
    root = Path(root) if root is not None else projects_dir()
    name = project_dir_name(cwd)
    if len(name) <= MAX_NAME_LENGTH:
        folder = root / name
        return folder if folder.is_dir() else None
    # Claude Code cut the name and appended a hash of the path, which this
    # does not reproduce: find the folders with the same cut, then ask each
    # one's transcripts which directory they ran in.
    try:
        candidates = [d for d in root.iterdir()
                      if d.is_dir() and _names_match(name, d.name)]
    except OSError:
        return None
    for d in candidates:
        # The newest transcript may not have recorded a cwd yet (a session
        # that has just started): ask the newest one that has.
        for t in transcripts(d):
            recorded = project_path(t)
            if recorded:
                if recorded == cwd:
                    return d
                break
    return None


def find_transcript(cwd=None, root=None):
    """The newest transcript of a session run in `cwd` (default: here), or None."""
    folder = project_dir(cwd if cwd is not None else os.getcwd(), root)
    if folder is None:
        return None
    newest = transcripts(folder)
    return str(newest[0]) if newest else None


def session_transcripts(cwd, root=None, subdirectories=False, since=None):
    """Transcripts of sessions run in `cwd`, newest first.

    With `subdirectories`, also those of sessions run anywhere below `cwd`.
    With `since` (a Unix time), only those modified at or after it, which
    are filtered before any is opened.
    A sibling such as ``app-v2`` next to ``app`` shares the folder-name prefix,
    so each candidate is confirmed by the directory its transcript records.
    """
    root = Path(root) if root is not None else projects_dir()
    found = []
    seen = set()
    own = project_dir(cwd, root)
    if own is not None:
        found.extend(transcripts(own, since))
        seen.add(own.name)
    if subdirectories:
        base = cwd if cwd.endswith(os.sep) else cwd + os.sep
        prefix = project_dir_name(base)[:MAX_NAME_LENGTH]
        try:
            folders = [d for d in root.iterdir()
                       if d.is_dir() and d.name not in seen
                       and d.name.startswith(prefix)]
        except OSError:
            folders = []
        for d in folders:
            for t in transcripts(d, since):
                if project_path(t).startswith(base):
                    found.append(t)
    return sorted(found, key=_mtime, reverse=True)


def display_path(path):
    """`path` with the home directory written as "~"."""
    home = str(Path.home())
    if path == home:
        return "~"
    if path.startswith(home.rstrip(os.sep) + os.sep):
        return "~" + path[len(home.rstrip(os.sep)):]
    return path


def project_name(transcript):
    """Short name of a transcript's project: the last part of its directory.

    When the transcript records no directory, the folder name with the home
    directory's part taken off (``dev-my-app``), since the name can't be
    turned back into the path.
    """
    path = project_path(transcript)
    if path:
        return os.path.basename(path.rstrip(os.sep)) or path
    folder = Path(transcript).parent.name
    home = project_dir_name(str(Path.home())) + "-"
    return folder[len(home):] if folder.startswith(home) and len(folder) > len(home) else folder


def matches_project(query, folder):
    """True when a --project filter names this project folder.

    The query is compared the way Claude Code names folders, so "my app.v2"
    finds the folder for /…/my app.v2 as well as "my-app-v2" does.
    """
    return project_dir_name(query).lower() in folder.lower()
