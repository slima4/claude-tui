"""Line composition — builds statusline line parts from DisplayState."""

from .api_clients import format_usage_scoped_items, format_usage_session, format_usage_weekly
from .constants import BOLD, CYAN, GRAY, GREEN, MAGENTA, ORANGE, RED, RESET, WHITE, YELLOW
from .layout import fit_parts
from .formatters import chip, format_file_edits, format_tool_trail, threshold_color, turns_left_from_prediction, wrap_line_parts
from .settings import get_setting, is_visible

from claude_tui_components.utils import display_width, get_terminal_cols, truncate
from claude_tui_components.widgets import build_progress_bar, build_sparkline  # re-exported for tests
from claude_tui_components.lines import format_token_suffix


def calculate_terminal_width(buffer=30, widget_offset=10):
    return get_terminal_cols() - buffer - widget_offset


def _build_context_block(ds):
    """Build the context bar + token count + prediction block for line 1."""
    token_suffix = format_token_suffix(ds.tokens_str, ds.limit_str)
    prediction_suffix = ""
    if ds.compact_prediction and is_visible("line1", "compact_prediction"):
        prediction_suffix = f" {GRAY}⋮{RESET} {ds.compact_prediction}"

    if is_visible("line1", "context_bar"):
        ctx = ds.bar
        if is_visible("line1", "token_count"):
            ctx += f" {token_suffix}"
        return ctx + prediction_suffix
    if is_visible("line1", "token_count"):
        return token_suffix + prediction_suffix
    if prediction_suffix:
        return ds.compact_prediction
    return None


def _build_compact_alert(ds):
    """Build compaction urgency alert if turns left is low."""
    turns_left = turns_left_from_prediction(ds.compact_prediction)
    if turns_left is None or turns_left > 12:
        return None
    if turns_left <= 5:
        return f"{RED}⚠ COMPACT SOON{RESET}"
    return f"{ORANGE}△ compact soon{RESET}"


def build_line1_parts(ds):
    """Build line 1 parts from DisplayState."""
    parts = []
    ctx_block = _build_context_block(ds)
    if ctx_block:
        parts.append(ctx_block)
    if is_visible("line1", "model"):
        parts.append(f"{BOLD}{MAGENTA}{ds.model}{RESET}")
    if ds.sparkline_part and is_visible("line1", "sparkline"):
        parts.append(ds.sparkline_part)
    if is_visible("line1", "cost"):
        parts.append(f"{YELLOW}{ds.cost_str}{RESET}")
    if is_visible("line1", "duration"):
        parts.append(f"{WHITE}⏱ {ds.duration_str}{RESET}")
    if is_visible("line1", "compact_count"):
        parts.append(chip("CMP", f"{CYAN}{ds.metrics['compact_count']}{RESET}{GRAY}x{RESET}"))
    if ds.efficiency_part:
        parts.append(ds.efficiency_part)
    if is_visible("line1", "session_id"):
        parts.append(f"{GRAY}#{RESET}{GRAY}{ds.session_id}{RESET}")
    alert = _build_compact_alert(ds)
    if alert:
        parts.append(alert)
    return parts


def _build_error_chip(ds):
    """Build error chip with severity color."""
    errors = ds.metrics["tool_errors"]
    if errors > 0:
        color = RED if errors > 5 else ORANGE
        return chip("ERR", f"{color}{errors}{RESET}", color)
    return chip("ERR", f"{GREEN}0{RESET}", GREEN)


def build_line2_parts(ds):
    """Build line 2 parts from DisplayState."""
    parts = []
    if is_visible("line2", "usage"):
        usage_str = format_usage_session(ds.usage, length=ds.bar_length)
        if usage_str:
            parts.append(usage_str)
    if is_visible("line2", "cwd"):
        parts.append(f"{GREEN}{ds.cwd}{RESET}")
    if ds.branch_part and is_visible("line2", "git_branch"):
        parts.append(ds.branch_part)
    if is_visible("line2", "turns"):
        turns = ds.metrics["turn_count"]
        color = threshold_color(turns, [(20, GREEN), (60, YELLOW), (0, ORANGE)])
        parts.append(chip("TRN", f"{color}{turns}{RESET}", color))
    if is_visible("line2", "files"):
        parts.append(chip("FIL", f"{CYAN}{len(ds.metrics['files_touched'])}{RESET}"))
    if is_visible("line2", "errors"):
        parts.append(_build_error_chip(ds))
    if is_visible("line2", "cache"):
        cache_token = ds.cache_part.split(" ")[0]
        color = threshold_color(-ds.cache_pct, [(-85, GREEN), (-60, YELLOW), (0, ORANGE)])
        parts.append(chip("CAC", f"{color}{cache_token}{RESET}", color))
    if ds.metrics["thinking_count"] > 0 and is_visible("line2", "thinking"):
        thk = ds.metrics["thinking_count"]
        color = threshold_color(thk, [(2, GREEN), (6, YELLOW), (0, ORANGE)])
        parts.append(chip("THK", f"{color}{thk}{RESET}", color))
    if ds.cost_per_turn and is_visible("line2", "cost_per_turn"):
        parts.append(ds.cost_per_turn)
    if ds.metrics["subagent_count"] > 0 and is_visible("line2", "agents"):
        parts.append(chip("AGT", f"{CYAN}{ds.metrics['subagent_count']}{RESET}"))
    return parts


def _scoped_visible():
    """The model-scoped plan bars. A config saved before they existed has no
    entry for them: they then follow the weekly bar, so hiding plan bars
    keeps hiding them."""
    explicit = get_setting("custom", "line3", "usage_scoped", default=None)
    if explicit is not None:
        return explicit
    return is_visible("line3", "usage_weekly")


SEP = f" {GRAY}⋮{RESET} "
MIN_PLAN_BAR = 10  # cells a plan bar can shrink to before one is dropped


def _joined_width(parts):
    return sum(display_width(p) for p in parts) + 3 * max(0, len(parts) - 1)


def _window_pct(usage, key):
    window = usage.get(key) if isinstance(usage, dict) else None
    pct = window.get("utilization") if isinstance(window, dict) else None
    return pct if isinstance(pct, (int, float)) and not isinstance(pct, bool) else 0


_WINDOW_FORMATTERS = {"five_hour": format_usage_session, "seven_day": format_usage_weekly}


def _plan_bars(ds, keys, scoped, named=True, length=None):
    """(percent, bar) for the plan bars in display order: the account-wide
    windows in `keys`, then the model-scoped limits when `scoped`."""
    length = length or ds.bar_length
    bars = []
    for key in keys:
        text = _WINDOW_FORMATTERS[key](ds.usage, length=length)
        if text:
            bars.append((_window_pct(ds.usage, key), text))
    if scoped:
        bars.extend(format_usage_scoped_items(ds.usage, length=length, named=named))
    return bars


def _plan_bar_variants(ds, keys):
    """The same plan bars drawn ever more tightly: full length and named,
    short and named, short with the scoped names dropped. Visibility is read
    once, so every variant holds the same bars in the same order."""
    scoped = _scoped_visible()
    small = min(ds.bar_length, MIN_PLAN_BAR)
    return [_plan_bars(ds, keys, scoped),
            _plan_bars(ds, keys, scoped, length=small),
            _plan_bars(ds, keys, scoped, named=False, length=small)]


def _fit_plan_bars(fixed, variants, max_width):
    """`fixed` plus the plan bars that fit in `max_width` (leading space
    included). `variants` are tried in order; when none fits, the bar
    furthest from its limit goes and the variants are tried again, so the
    limits closest to their cap go last."""
    if max_width is None:
        return fixed + [text for _, text in variants[0]]
    keep = list(range(len(variants[0])))
    while True:
        for bars in variants:
            texts = [bars[i][1] for i in keep]
            if 1 + _joined_width(fixed + texts) <= max_width:
                return fixed + texts
        if not keep:
            return fixed
        keep.remove(min(keep, key=lambda i: variants[0][i][0]))


def _line3_bar_rows(ds):
    """Rows for the weekly and model-scoped bars: one shared row when it fits
    beside the widget column, else a row each. Each row takes the first
    variant that fits, so a bar is shortened before it is cut."""
    keys = ("seven_day",) if is_visible("line3", "usage_weekly") else ()
    variants = _plan_bar_variants(ds, keys)
    if not variants[0]:
        return []
    if ds.width is None:
        return [SEP.join(text for _, text in variants[0])]
    avail = ds.width - ds.widget_column
    for bars in variants:
        texts = [text for _, text in bars]
        if _joined_width(texts) <= avail:
            return [SEP.join(texts)]
    rows = []
    for i in range(len(variants[0])):
        row = next((v[i][1] for v in variants if display_width(v[i][1]) <= avail), variants[-1][i][1])
        rows.append(row)
    # Continuation rows are indented 8; beside a widget one more space lines
    # them up under the first bar, which follows the widget and a space.
    pad = " " if ds.widget_column else ""
    return rows[:1] + [pad + row for row in rows[1:]]


def build_line3_parts(ds):
    """Build line 3 parts from DisplayState."""
    lines = _line3_bar_rows(ds)
    trail_width = ds.width - ds.widget_column if ds.width is not None else calculate_terminal_width()
    wrapped = wrap_line_parts(
        format_tool_trail(ds.metrics.get("recent_tools")),
        format_file_edits(ds.metrics.get("current_turn_file_edits")),
        trail_width,
    )
    lines.extend(wrapped)
    return lines


def build_compact_line(ds):
    """Build compact single-line from DisplayState."""
    parts = []
    if is_visible("line1", "model"):
        parts.append(f"{BOLD}{MAGENTA}{ds.model}{RESET}")
    if is_visible("line1", "context_bar"):
        ctx = f"{ds.bar}"
        if is_visible("line1", "token_count"):
            ctx += f" {format_token_suffix(ds.tokens_str, ds.limit_str)}"
        parts.append(ctx)
    if ds.usage:
        # One line has to hold everything. When it is too narrow the plan bars
        # shrink, then the scoped limits lose their names, then the bars
        # furthest from their limits go.
        parts = _fit_plan_bars(parts, _plan_bar_variants(ds, ("five_hour", "seven_day")), ds.width)
    if ds.width is None:
        return SEP.join(parts)
    # fit_parts keeps the first part even when it alone is too wide; the
    # line follows a leading space.
    return truncate(SEP.join(fit_parts(parts, ds.width)), ds.width - 1) if parts else ""
