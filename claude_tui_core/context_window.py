"""
Effective context window: how much a Claude Code session fills before it compacts.

A model's context window (1M on current models) is only the upper bound. Claude
Code compacts when the conversation approaches its *auto-compact window*, which
defaults to 400K on those models and which the user can change. Bars, compaction
ETAs and the waste model have to measure against that window: against the
model's 1M, a session about to compact at 367K reads as 37% full.
"""

import json
import os
import re

from .models import COMPACT_BUFFER, get_context_limit, get_default_auto_compact_window

MIN_AUTO_COMPACT_WINDOW = 100_000
AUTO_COMPACT_WINDOW_ENV = "CLAUDE_CODE_AUTO_COMPACT_WINDOW"
AUTO_COMPACT_PCT_ENV = "CLAUDE_AUTOCOMPACT_PCT_OVERRIDE"

# A session can run past its auto-compact window: one large turn overshoots it
# just before compaction, and some sessions (resumed past the window, started by
# an older Claude Code) are really on the model's full window. Only a clear
# overshoot is read as the second case.
_OVERSHOOT = 1.25
_MIN_PCT_FOR_ESTIMATE = 5

_JSON_CACHE = {}  # path -> ((inode, mtime_ns, size), parsed settings)


def _claude_settings_path():
    base = os.environ.get("CLAUDE_CONFIG_DIR") or os.path.join(os.path.expanduser("~"), ".claude")
    return os.path.join(base, "settings.json")


def _load_settings_file(path):
    """A Claude Code settings file as a dict, re-read when it changes."""
    try:
        st = os.stat(path)
    except OSError:
        _JSON_CACHE.pop(path, None)
        return {}
    # More than the mtime: two writes inside one tick of a coarse filesystem
    # clock share one, so a change of size or (for a save by rename) of inode
    # counts too.
    key = (st.st_ino, st.st_mtime_ns, st.st_size)
    cached = _JSON_CACHE.get(path)
    if cached and cached[0] == key:
        return cached[1]
    try:
        with open(path, "r") as f:
            data = json.load(f)
    except (OSError, ValueError):
        data = {}
    data = data if isinstance(data, dict) else {}
    _JSON_CACHE[path] = (key, data)
    return data


def _load_claude_settings():
    """Claude Code's own user settings."""
    return _load_settings_file(_claude_settings_path())


def _settings_layers(project_dir=None):
    """The Claude Code settings visible here, highest precedence first: the
    project's local and shared settings (when the project is known), then the
    user's. Managed settings and launch flags are not visible."""
    layers = []
    if project_dir:
        for name in ("settings.local.json", "settings.json"):
            layers.append(_load_settings_file(os.path.join(project_dir, ".claude", name)))
    layers.append(_load_claude_settings())
    return layers


def parse_token_count(value):
    """Parse a token count: 200000, "200000", "200k", "1M". None when unusable."""
    if isinstance(value, bool):
        return None
    scale = 1
    if isinstance(value, str):
        value = value.strip().lower().replace(",", "").replace("_", "")
        if value.endswith("k"):
            scale, value = 1_000, value[:-1]
        elif value.endswith("m"):
            scale, value = 1_000_000, value[:-1]
    elif not isinstance(value, (int, float)):
        return None
    try:
        count = int(float(value) * scale)
    except (ValueError, OverflowError):  # not a number, or inf/nan
        return None
    return count if count > 0 else None


def _settings_model_name(model_id):
    """A model ID as settings name it: no `[1m]`-style tag, no release date."""
    name = re.sub(r"\[[^\]]*\]$", "", (model_id or "").strip())
    return re.sub(r"-\d{8}$", "", name)


def claude_env_setting(name, project_dir=None):
    """A Claude Code environment setting: the process environment first, then
    the `env` blocks of the settings files, which Claude Code applies too (a
    tool in another terminal does not inherit them)."""
    value = os.environ.get(name)
    if value is not None:
        return value
    for settings in _settings_layers(project_dir):
        env = settings.get("env")
        if isinstance(env, dict) and env.get(name) is not None:
            return env[name]
    return None


def configured_auto_compact_window(model_id, project_dir=None):
    """The auto-compact window the user set, or None when the session is on the default.

    Follows Claude Code's precedence: the environment variable, then the
    per-model entry `/autocompact` saves under `modelSettings`, then the
    top-level `autoCompactWindow`. The project's settings files (when
    `project_dir` is given) are read ahead of the user's; managed settings and
    a window set for one launch are not visible here.
    """
    layers = _settings_layers(project_dir)
    from_env = parse_token_count(claude_env_setting(AUTO_COMPACT_WINDOW_ENV, project_dir))
    if from_env is not None:
        # Claude Code raises a too-small value to its minimum instead of ignoring it.
        return max(from_env, MIN_AUTO_COMPACT_WINDOW)

    # Claude Code merges the files, so a per-model entry in any of them comes
    # before a top-level value in any of them; within each, the higher file wins.
    name = _settings_model_name(model_id) if model_id else None
    for settings in layers:
        per_model = settings.get("modelSettings")
        if not (isinstance(per_model, dict) and name):
            continue
        # Entries are saved under the model's canonical name, while the live
        # ID may carry a date or [1m] suffix. The names must be equal: an entry
        # for claude-opus-5 says nothing about claude-opus-5-5.
        for key, entry in per_model.items():
            if not isinstance(key, str) or _settings_model_name(key) != name:
                continue
            if isinstance(entry, dict) and "autoCompactWindow" in entry:
                if entry["autoCompactWindow"] == "auto":
                    return None
                saved = parse_token_count(entry["autoCompactWindow"])
                if saved is not None and saved >= MIN_AUTO_COMPACT_WINDOW:
                    return saved

    for settings in layers:
        top_level = parse_token_count(settings.get("autoCompactWindow"))
        if top_level is not None and top_level >= MIN_AUTO_COMPACT_WINDOW:
            return top_level
    return None


def get_auto_compact_window(model_id, context_limit=None, project_dir=None):
    """The window a session on this model is expected to compact in.

    The configured setting when there is one (project settings first, when
    `project_dir` is given, then the user's), else Claude Code's default for
    the model, and never more than the model's own context window.
    """
    if context_limit is None:
        context_limit = get_context_limit(model_id or "")
    window = configured_auto_compact_window(model_id or "", project_dir)
    if window is None:
        window = get_default_auto_compact_window(model_id or "", context_limit)
    return min(window, context_limit) if context_limit > 0 else window


def compaction_ceiling(window, project_dir=None):
    """Context size at which a session in `window` compacts.

    The window less COMPACT_BUFFER, or earlier when
    CLAUDE_AUTOCOMPACT_PCT_OVERRIDE (environment, else the `env` blocks of
    the project's and the user's settings) sets a lower percentage.
    """
    ceiling = window - COMPACT_BUFFER
    pct = auto_compact_pct(project_dir)
    if pct is not None:
        ceiling = min(ceiling, window * pct / 100)
    return ceiling


def auto_compact_pct(project_dir=None):
    """CLAUDE_AUTOCOMPACT_PCT_OVERRIDE as a whole percentage 1-100, or None."""
    value = claude_env_setting(AUTO_COMPACT_PCT_ENV, project_dir)
    text = str(value).strip() if value is not None else ""
    # isdigit() alone accepts superscripts and other digits int() rejects.
    if not (text.isascii() and text.isdigit()):
        return None
    pct = int(text)
    return pct if 1 <= pct <= 100 else None


def compaction_pre_tokens(entry):
    """The context size Claude Code recorded on a compaction marker, or None.

    `compact_boundary` entries carry it as compactMetadata.preTokens; older
    transcripts and `summary` entries do not, and the last response's
    snapshot stands in for it.
    """
    meta = entry.get("compactMetadata") if isinstance(entry, dict) else None
    value = meta.get("preTokens") if isinstance(meta, dict) else None
    if isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0:
        return int(value)
    return None


def widen_for_overshoot(window, context_limit, peak_tokens):
    """Fall back to the model's window once a session has clearly outgrown `window`."""
    if window < context_limit and peak_tokens > window * _OVERSHOOT:
        return context_limit
    return window


def window_from_used_percentage(tokens, used_percentage, expected, context_limit):
    """Resolve the window a live session is on from Claude Code's own percentage.

    The status line input reports `used_percentage` as input tokens over the
    session's auto-compact window (Claude Code 2.1.336+; over the full context
    window before that). It is a whole number, so it cannot give the window
    exactly, but it can confirm one: the expected window first, then the
    model's full window. A window set for one launch matches neither, and is
    estimated from the percentage instead.
    """
    if isinstance(used_percentage, bool) or not isinstance(used_percentage, (int, float)):
        return expected
    if not tokens or used_percentage <= 0:
        return expected

    def fits(window):
        return window > 0 and abs(tokens * 100 / window - used_percentage) < 1

    for candidate in (expected, context_limit):
        if fits(candidate):
            return candidate
    if used_percentage >= 100 and tokens >= expected:
        return expected  # a full bar says the window is no larger, not how large
    if used_percentage < _MIN_PCT_FOR_ESTIMATE:
        return expected  # one point of rounding is too much of so small a figure
    estimate = int(round(tokens * 100 / used_percentage / 10_000)) * 10_000
    estimate = max(MIN_AUTO_COMPACT_WINDOW, estimate)
    return min(estimate, context_limit) if context_limit > 0 else estimate
