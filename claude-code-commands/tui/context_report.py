#!/usr/bin/env python3
"""Context window analysis — growth curve, compaction timeline, predictions."""

import sys
import os
from typing import Any, Optional

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from lib import (
    parse_transcript,
    format_duration,
    format_tokens,
    get_transcript_path,
    compaction_ceiling,
    current_segment,
    tokens_until_compaction,
    DEFAULT_CONTEXT_LIMIT,
)


def prepare_chart_data(history: list, width: int) -> tuple[list, set]:
    """Convert history to points and track compaction indices."""
    points: list = []
    compact_indices: set = set()
    for i, v in enumerate(history):
        if v is None:
            compact_indices.add(len(points))
            points.append(0)
        else:
            points.append(v)
    if not points:
        return [], set()

    if len(points) <= width:
        return points, compact_indices

    step = len(points) / width
    sampled: list = []
    compact_sampled: set = set()
    for i in range(width):
        start = int(i * step)
        end = int((i + 1) * step)
        chunk = points[start:end]
        sampled.append(max(chunk))
        for j in range(start, end):
            if j in compact_indices:
                compact_sampled.add(i)
    return sampled, compact_sampled


def draw_chart_row(
    row: int, height: int, scale: int, points: list, compact_indices: set
) -> str:
    """Draw a single row of the chart."""
    threshold = row / height * scale
    if row == height:
        label = f"{format_tokens(int(scale)):>5} ┤"
    elif row == height // 2:
        label = f"{format_tokens(int(scale // 2)):>5} ┤"
    elif row == 0:
        label = "    0 ┼"
    else:
        label = "      │"

    chars: list = []
    for i, v in enumerate(points):
        if i in compact_indices and row == 0:
            chars.append("↓")
        elif v >= threshold:
            chars.append("█")
        else:
            chars.append(" ")
    return label + "".join(chars)


def draw_chart(
    history: list,
    width: int = 50,
    height: int = 10,
    context_limit: int = DEFAULT_CONTEXT_LIMIT,
) -> str:
    """Draw an ASCII chart of context usage over time."""
    points, compact_indices = prepare_chart_data(history, width)
    if not points:
        return ""

    # The current window, stretched to the largest snapshot: an earlier
    # segment can have run in a larger window than the current one.
    scale = max([context_limit] + points)
    lines: list = []
    for row in range(height, -1, -1):
        lines.append(draw_chart_row(row, height, scale, points, compact_indices))

    axis = "      └" + "─" * len(points)
    lines.append(axis)
    return "\n".join(lines)


def _growth_over(history: list, count: Optional[int] = None) -> Optional[float]:
    """Growth per response over the last `count` snapshots (all when None).

    None when there are too few snapshots for that window.
    """
    window = history if count is None else history[-count:]
    if len(window) < 2 or (count is not None and len(history) < count):
        return None
    return (window[-1] - window[0]) / (len(window) - 1)


def calculate_growth_rates(
    history: list,
) -> tuple[Optional[float], Optional[float], Optional[float]]:
    """Overall, last-5 and last-10 growth rates; None where history is too short."""
    return _growth_over(history), _growth_over(history, 5), _growth_over(history, 10)


def typical_growth(history: list) -> float:
    """Mean growth of the responses that grew the context, within segments.

    A compaction marker (None) breaks the chain, so its drop is not averaged in.
    """
    steps: list = []
    prev = None
    for v in history:
        if v is not None and prev is not None and v > prev:
            steps.append(v - prev)
        prev = v
    return sum(steps) / len(steps) if steps else 0.0


def predict_turns(growth: float, remaining: int) -> str:
    """Predict turns until compaction."""
    if growth > 0:
        return str(int(remaining / growth))
    return "∞"


def calc_current_state(r: dict, ctx_limit: int) -> dict[str, Any]:
    """Calculate current state data."""
    duration = format_duration(r["start_time"], r["end_time"])
    ratio = r["last_context"] / ctx_limit * 100
    remaining = max(0, ctx_limit - r["last_context"])

    return {
        "last_context": r["last_context"],
        "ctx_limit": ctx_limit,
        "ratio": ratio,
        "remaining": remaining,
        "until_compact": tokens_until_compaction(r["last_context"], ctx_limit, r.get("project_dir") or None),
        "compacts_at": int(compaction_ceiling(ctx_limit, r.get("project_dir") or None)),
        "turns": r["turns"],
        "compact_count": r["compact_count"],
        "duration": duration,
        "turns_since_compact": r["turns_since_compact"],
    }


def format_current_state(data: dict[str, Any]) -> str:
    """Format current state section."""
    return f"""
### Current State

  Metric              │ Value
  ────────────────────┼──────────────────────────
  Context used        │ {format_tokens(data["last_context"])} / {format_tokens(data["ctx_limit"])} ({data["ratio"]:.1f}%)
  Remaining capacity  │ {format_tokens(data["remaining"])} ({max(0.0, 100 - data["ratio"]):.1f}%)
  Until compaction    │ {format_tokens(data["until_compact"])} (compacts near {format_tokens(data["compacts_at"])})
  Turns in session    │ {data["turns"]}
  Compactions         │ {data["compact_count"]}
  Duration            │ {data["duration"]}
  Turns since compact │ {data["turns_since_compact"]}
"""


def calc_compaction_timeline(r: dict) -> Optional[dict[str, Any]]:
    """Calculate compaction timeline data."""
    if not r["compact_events"]:
        return None

    events: list = []
    for i, evt in enumerate(r["compact_events"], 1):
        events.append(
            {
                "num": i,
                "turn": evt["turn"],
                "context_before": evt["context_before"],
                "turns_since_last": evt["turns_since_last"],
            }
        )

    avg_turns = sum(e["turns_since_last"] for e in events) / len(events)

    return {
        "events": events,
        "avg_turns": avg_turns,
    }


def format_compaction_timeline(data: Optional[dict[str, Any]]) -> str:
    """Format compaction timeline section."""
    if data is None:
        return ""

    lines: list = [
        "### Compaction Timeline\n",
        "  #  │ Turn │ Context Before │ Turns Between",
        "  ───┼──────┼───────────────┼──────────────",
    ]
    for evt in data["events"]:
        lines.append(
            f"  {evt['num']:>2} │ {evt['turn']:>4} │ {format_tokens(evt['context_before']):>13} │ {evt['turns_since_last']:>13}"
        )

    lines.append(f"\n  Average turns between compactions: {data['avg_turns']:.0f}")
    return "\n".join(lines) + "\n"


def calc_per_turn_breakdown(
    r: dict, ctx_limit: int, overall_growth: float
) -> Optional[dict[str, Any]]:
    """Calculate per-turn breakdown data."""
    responses = r["per_response"]
    if not responses:
        return None

    # The first row of a short session has nothing before it: no growth.
    prev_ctx = responses[-16]["ctx"] if len(responses) >= 16 else responses[0]["ctx"]
    avg_delta = overall_growth if overall_growth > 0 else 1

    turns: list = []
    for resp in responses[-15:]:
        delta = resp["ctx"] - prev_ctx
        pct = resp["ctx"] / ctx_limit * 100

        if delta > avg_delta * 3 and avg_delta > 0:
            note = "large growth"
        elif delta < 0:
            note = "after compact"
        else:
            note = ""

        turns.append(
            {
                "turn": resp["turn"],
                "ctx": resp["ctx"],
                "delta": delta,
                "pct": pct,
                "note": note,
            }
        )
        prev_ctx = resp["ctx"]

    return {"turns": turns}


def format_per_turn_breakdown(data: Optional[dict[str, Any]]) -> str:
    """Format per-turn breakdown section."""
    if data is None:
        return ""

    lines: list = [
        """
### Per-Turn Breakdown (Last 15 Responses)

  Turn │ Context   │ Delta     │ % Used │ Note
  ─────┼───────────┼───────────┼────────┼──────────"""
    ]

    for turn in data["turns"]:
        lines.append(
            f"  {turn['turn']:>4} │ {format_tokens(turn['ctx']):>9} │ {'+' if turn['delta'] >= 0 else ''}{format_tokens(int(turn['delta'])):>8} │ {turn['pct']:>5.1f}% │ {turn['note']}"
        )

    return "\n".join(lines)


def calc_recommendations(
    r: dict, ratio: float, last5_growth: Optional[float], overall_growth: Optional[float]
) -> dict[str, list]:
    """Calculate recommendations data."""
    messages: list = []

    if ratio > 80:
        messages.append(
            "⚠ Context usage is high. Consider compacting soon with /compact."
        )
    elif ratio > 60:
        messages.append("ℹ Context at moderate usage. Monitor growth rate.")
    else:
        messages.append("✓ Context usage is healthy. Plenty of room remaining.")

    if r["compact_count"] >= 3:
        messages.append(
            "⚠ Multiple compactions detected. Consider starting a fresh session."
        )

    if (
        last5_growth is not None
        and overall_growth is not None
        and overall_growth > 0
        and last5_growth > overall_growth * 2
    ):
        messages.append(
            "⚠ Growth rate accelerating. Recent turns consuming more context."
        )

    return {"messages": messages}


def format_recommendations(data: dict[str, list]) -> str:
    """Format recommendations section."""
    if not data["messages"]:
        return ""

    lines: list = ["\n### Recommendations"]
    for msg in data["messages"]:
        lines.append(f"  {msg}")

    return "\n".join(lines) + "\n"


def format_growth_analysis(
    overall_growth: Optional[float],
    last5_growth: Optional[float],
    last10_growth: Optional[float],
    until_compact: int,
    compacted: bool = False,
) -> str:
    """Format growth analysis section: responses left before compaction at each rate."""
    span = "Since compact" if compacted else "Overall"
    return f"""
### Growth Analysis

  Period         │ Growth/Response │ Responses Left
  ───────────────┼─────────────────┼───────────────
  Last 5         │ {_rate_cell(last5_growth)} │ {_left_cell(last5_growth, until_compact)}
  Last 10        │ {_rate_cell(last10_growth)} │ {_left_cell(last10_growth, until_compact)}
  {span:<14} │ {_rate_cell(overall_growth)} │ {_left_cell(overall_growth, until_compact)}"""


def _rate_cell(growth: Optional[float]) -> str:
    return f"{'n/a' if growth is None else format_tokens(int(growth)):>15}"


def _left_cell(growth: Optional[float], until_compact: int) -> str:
    if growth is None:
        return f"{'n/a':>14}"
    return f"~{predict_turns(growth, until_compact):>13}"


def main() -> None:
    """Main entry point."""
    path = get_transcript_path()
    if not path:
        print("Error: No transcript found.")
        sys.exit(1)

    r = parse_transcript(path)
    ctx_limit = r["context_limit"]

    # Growth since the last compaction: the drop a compaction causes is not a rate.
    history = [resp["ctx"] for resp in current_segment(r)]
    overall_growth, last5_growth, last10_growth = calculate_growth_rates(history)

    current_state = calc_current_state(r, ctx_limit)
    print(format_current_state(current_state))

    print("### Context Growth Curve\n")
    chart = draw_chart(r["context_sizes"], context_limit=ctx_limit)
    if chart:
        print(chart)
    print()

    timeline_data = calc_compaction_timeline(r)
    print(format_compaction_timeline(timeline_data))

    print(
        format_growth_analysis(
            overall_growth, last5_growth, last10_growth, current_state["until_compact"],
            compacted=r["compact_count"] > 0,
        )
    )

    # The breakdown spans the last 15 responses, across a compaction too: a
    # segment too young for a rate falls back to the session's typical step.
    breakdown_data = calc_per_turn_breakdown(
        r, ctx_limit,
        overall_growth if overall_growth and overall_growth > 0 else typical_growth(r["context_sizes"]),
    )
    print(format_per_turn_breakdown(breakdown_data))

    rec_data = calc_recommendations(
        r, current_state["ratio"], last5_growth, overall_growth
    )
    print(format_recommendations(rec_data))


if __name__ == "__main__":
    main()
