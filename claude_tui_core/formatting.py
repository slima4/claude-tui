"""Display formatting for API status and usage data."""

from datetime import datetime, timezone

from .settings import get_setting

# Constants
UTC_OFFSET = "+00:00"

# ANSI colors (kept local to avoid coupling to components layer)
GREEN = "\033[92m"
YELLOW = "\033[93m"
ORANGE = "\033[38;5;208m"
RED = "\033[91m"
GRAY = "\033[90m"
RESET = "\033[0m"

_SEVERITY_RANK = {
    "operational": 0,
    "degraded_performance": 1,
    "partial_outage": 2,
    "major_outage": 3,
}

_SEVERITY_DISPLAY = {
    "degraded_performance": (YELLOW, "degraded"),
    "partial_outage": (ORANGE, "partial outage"),
    "major_outage": (RED, "outage"),
}

_OVERALL_DISPLAY = {
    "minor": (YELLOW, "degraded"),
    "major": (ORANGE, "outage"),
    "critical": (RED, "outage"),
}


def _find_worst_component(components):
    """Find the most severe component status."""
    worst, worst_name = "operational", ""
    worst_rank = 0
    for name, st in components.items():
        rank = _SEVERITY_RANK.get(st, 0)
        if rank > worst_rank:
            worst, worst_name, worst_rank = st, name, rank
    return worst, worst_name


def format_api_status(status_data):
    """Format status data into a colored display string."""
    if not status_data:
        return ""

    components = status_data.get("components", {})
    overall = status_data.get("status", "none")
    worst, worst_name = _find_worst_component(components)

    if worst == "operational" and overall == "none":
        show_when_ok = get_setting("status", "show_when_operational", default=False)
        return f"{GREEN}●{RESET} {GRAY}ok{RESET}" if show_when_ok else ""

    if worst in _SEVERITY_DISPLAY:
        color, label = _SEVERITY_DISPLAY[worst]
        if worst != "degraded_performance" and "Code" in worst_name:
            label = f"Code {label.split()[0]}"
        return f"{color}▲ {label}{RESET}"

    if overall in _OVERALL_DISPLAY:
        color, label = _OVERALL_DISPLAY[overall]
        return f"{color}▲ {label}{RESET}"

    return ""


def _format_reset_countdown(reset_iso: str) -> str:
    """Format ISO reset timestamp into a compact countdown label."""
    if not isinstance(reset_iso, str) or not reset_iso:
        return ""
    try:
        reset_dt = datetime.fromisoformat(reset_iso.replace("Z", UTC_OFFSET))
    except ValueError:
        return ""

    diff = (reset_dt - datetime.now(timezone.utc)).total_seconds()
    if diff <= 0:
        return ""

    h, m = int(diff // 3600), int((diff % 3600) // 60)
    return f"{h}h{m:02d}m" if h > 0 else f"{m}m"


def _format_usage_bar(usage_data, key, pct_label, length=20):
    """Format a usage window as a progress bar line."""
    from claude_tui_components.lines import build_bar_line

    if not isinstance(usage_data, dict):
        return ""
    # A window can be missing or null: weekly-only plans report `five_hour`
    # as null, and Claude Code drops a window once it resets. Draw nothing
    # then, rather than a 0% bar for a limit that does not exist.
    window = usage_data.get(key)
    if not isinstance(window, dict):
        return ""
    pct = window.get("utilization")
    if not isinstance(pct, (int, float)):
        return ""

    ratio = max(0.0, min(pct / 100.0, 1.0))
    countdown = _format_reset_countdown(window.get("resets_at", ""))
    return build_bar_line(ratio, length, pct_label=pct_label, icon="⏱" if countdown else "", suffix=countdown)


def format_usage_session(usage_data, length=20):
    """Format session (5-hour) usage for display."""
    return _format_usage_bar(usage_data, "five_hour", "S", length)


def format_usage_weekly(usage_data, length=20):
    """Format weekly (7-day) usage for display."""
    return _format_usage_bar(usage_data, "seven_day", "W", length)


def _scope_name(scope):
    """Human name of what a scoped limit covers: a model family or a surface."""
    if not isinstance(scope, dict):
        return ""
    for key in ("model", "surface"):
        target = scope.get(key)
        if isinstance(target, dict):
            target = target.get("display_name") or target.get("name") or target.get("id")
        if isinstance(target, str) and target.strip():
            return target.strip()
    return ""


def format_usage_scoped_items(usage_data, length=20, named=True):
    """Format the plan limits that apply to one model or surface, one bar each.

    The usage API lists them under `limits` with a `scope`, next to the
    account-wide session and weekly windows. A model-scoped weekly limit can be
    far closer to its cap than the weekly bar, so it gets a bar of its own,
    labelled with the scope's initial and followed by its name (`named`).

    Returns (percent, line) pairs, so a caller short of width can keep the
    limits closest to their cap.
    """
    from claude_tui_components.lines import build_bar_line

    if not isinstance(usage_data, dict):
        return []
    limits = usage_data.get("limits")
    if not isinstance(limits, list):
        return []

    # Without its name a bar is told apart by its initial alone, so a limit
    # keeps its name when another one shares that initial.
    initials = [_scope_name(l.get("scope"))[:1].upper() for l in limits if isinstance(l, dict)]
    shared = {i for i in initials if i and initials.count(i) > 1}

    lines = []
    for limit in limits:
        if not isinstance(limit, dict):
            continue
        name = _scope_name(limit.get("scope"))
        if not name:
            continue  # account-wide: already drawn as the S and W bars
        # `percent` is the figure Claude shows, as `utilization` is for the
        # account-wide windows; `percent_precise` only stands in when it's absent.
        pct = limit.get("percent")
        if isinstance(pct, bool) or not isinstance(pct, (int, float)):
            pct = limit.get("percent_precise")
        if isinstance(pct, bool) or not isinstance(pct, (int, float)):
            continue
        ratio = max(0.0, min(pct / 100.0, 1.0))
        countdown = _format_reset_countdown(limit.get("resets_at", ""))
        group = limit.get("group")
        what = f"{name} {group}" if isinstance(group, str) and group else name
        if not named and name[0].upper() not in shared:
            suffix = countdown
        elif countdown:
            suffix = f"{countdown} {GRAY}{what}{RESET}"
        else:
            suffix = f"{GRAY}{what}{RESET}"
        lines.append((pct, build_bar_line(
            ratio, length, pct_label=name[0].upper(), icon="⏱" if countdown else "", suffix=suffix)))
    return lines


def format_usage_scoped(usage_data, length=20, named=True):
    """Format the plan limits that apply to one model or surface, one bar each
    (see format_usage_scoped_items)."""
    return [line for _, line in format_usage_scoped_items(usage_data, length, named)]
