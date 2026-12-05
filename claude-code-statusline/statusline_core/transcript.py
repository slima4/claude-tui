"""Transcript JSONL parsing — reads Claude Code session files into metrics."""

import json
import os
from datetime import datetime, timezone
from typing import TypedDict

from .constants import (
    DEFAULT_CONTEXT_LIMIT,
    get_auto_compact_window,
    get_context_limit,
    widen_for_overshoot,
    window_from_used_percentage,
)
from .debug import debug_log
from claude_tui_core.models import ResponseCounter
from claude_tui_core.context_window import compaction_pre_tokens


class InputData(TypedDict):
    model: str
    cwd: str
    project_dir: str
    transcript_path: str
    session_id: str
    context_tokens: int
    context_limit: int
    auto_compact_window: int
    model_context_limit: int
    used_percentage: float | None
    cost_usd: float
    duration_ms: int
    usage: dict | None


def _build_usage_from_rate_limits(rate_limits: dict) -> dict | None:
    """Map Claude Code's stdin `rate_limits` into the usage-bar shape.

    Claude Code provides `used_percentage` (0-100) and `resets_at`
    (Unix epoch seconds); the bar formatters want `utilization` and an
    ISO `resets_at`. Only present for Pro/Max after the first API response.
    """
    if not isinstance(rate_limits, dict):
        return None
    out = {}
    for key in ("five_hour", "seven_day"):
        window = rate_limits.get(key)
        if not isinstance(window, dict):
            continue
        pct = window.get("used_percentage")
        if pct is None:
            continue
        resets_iso = ""
        resets_at = window.get("resets_at")
        if isinstance(resets_at, (int, float)):
            resets_iso = datetime.fromtimestamp(resets_at, tz=timezone.utc).isoformat()
        out[key] = {"utilization": pct, "resets_at": resets_iso}
    return out or None


def parse_input_data(data: dict) -> InputData:
    ctx = data.get("context_window", {}) or {}
    cost = data.get("cost", {}) or {}
    model = data.get("model", {}) or {}
    model_id = model.get("id") or ""
    tokens = ctx.get("total_input_tokens") or 0
    used_percentage = ctx.get("used_percentage")
    # The model's own window: Claude Code's figure, or, when it's absent (early
    # session, or a model this build doesn't report a size for), the registry's,
    # so 1M models don't fall back to the 200k default.
    model_limit = ctx.get("context_window_size") or get_context_limit(model_id)
    # The window the session actually fills is the auto-compact window, 400K by
    # default on 1M models. Claude Code doesn't send its size, but
    # used_percentage is measured against it, which settles whether this
    # session is on the expected window, the full one, or a custom size.
    workspace = data.get("workspace") or {}
    project_dir = workspace.get("project_dir") or workspace.get("current_dir") or data.get("cwd") or ""
    expected = get_auto_compact_window(model_id, model_limit, project_dir or None)
    window = window_from_used_percentage(tokens, used_percentage, expected, model_limit)
    return {
        "model": model.get("display_name", "unknown"),
        "cwd": os.path.basename(workspace.get("current_dir") or ""),
        # Where the project's own Claude Code settings live.
        "project_dir": project_dir,
        "transcript_path": data.get("transcript_path") or "",
        "session_id": (data.get("session_id") or "")[:8],
        # context_window.total_input_tokens already = input + cache_creation +
        # cache_read (output excluded), matching used_percentage's formula.
        "context_tokens": tokens,
        "context_limit": window,
        # What a segment of this session is expected to compact in, before the
        # percentage has its say; used for the segments that already ended.
        "auto_compact_window": expected,
        "model_context_limit": model_limit,
        # Claude's own whole-number percentage of the auto-compact window; None
        # early in a session and right after /compact.
        "used_percentage": used_percentage,
        "cost_usd": cost.get("total_cost_usd") or 0.0,
        "duration_ms": cost.get("total_duration_ms") or 0,
        "usage": _build_usage_from_rate_limits(data.get("rate_limits", {})),
    }


def _new_metrics():
    return {
        "input_tokens_total": 0,
        "cache_read_tokens_total": 0,
        "cache_creation_tokens_total": 0,
        "output_tokens_total": 0,
        "compact_count": 0,
        "files_touched": set(),
        "tool_calls": 0,
        "tool_errors": 0,
        "subagent_count": 0,
        "turn_count": 0,
        "thinking_count": 0,
        "context_history": [],
        "context_per_turn": [],
        "tokens_wasted": 0,
        "total_context_built": 0,
        "recent_tools": [],
        "current_turn_file_edits": {},
        "turns_since_compact": 0,
        "context_at_last_compact": 0,
        "_pre_compact_ctx": 0,
        "_segment_peak": 0,   # largest context since the last compaction
        "_segment_limit": 0,  # window of the segment that ended at that compaction
    }


def _is_compaction_entry(obj):
    return obj.get("type") == "summary" or (
        obj.get("type") == "system" and obj.get("subtype") == "compact_boundary"
    )


def _iter_json_objects(lines):
    for line in lines:
        line = line.strip()
        if not line:
            continue
        try:
            yield json.loads(line)
        except json.JSONDecodeError:
            continue


def _update_turn_state(obj, result):
    if obj.get("type") != "user" or "message" not in obj:
        return
    content = obj["message"].get("content", [])
    has_text = False
    if isinstance(content, list):
        has_text = any(isinstance(b, dict) and b.get("type") == "text" for b in content)
    elif isinstance(content, str) and content.strip():
        has_text = True
    if has_text:
        result["turn_count"] += 1
        result["turns_since_compact"] += 1
        result["recent_tools"] = []
        result["current_turn_file_edits"] = {}


def _update_usage_metrics(obj, result, seen):
    """Totals, context snapshots and the output sparkline from one assistant line.

    A response spans one line per content block, each repeating its usage:
    `seen` keeps what was already counted per response ID, so totals take a
    response once and it draws one sparkline bar.
    """
    if obj.get("type") != "assistant" or "message" not in obj or not obj["message"].get("usage"):
        return
    msg = obj["message"]
    usage = msg["usage"]
    keys_ctx = ["input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens", "output_tokens"]
    ctx_snapshot = sum(usage.get(k) or 0 for k in keys_ctx)
    if ctx_snapshot == 0:
        # A synthetic message (an error, an interrupted request): no context size.
        return
    new = seen["counter"].add_usage(msg)
    result["input_tokens_total"] += new["input_tokens"]
    result["cache_read_tokens_total"] += new["cache_read_input_tokens"]
    result["cache_creation_tokens_total"] += new["cache_creation_input_tokens"]
    result["output_tokens_total"] += new["output_tokens"]
    result["_pre_compact_ctx"] = ctx_snapshot
    result["_segment_peak"] = max(result["_segment_peak"], ctx_snapshot)
    if result["context_at_last_compact"] == -1:
        result["context_at_last_compact"] = ctx_snapshot
        if result["compact_count"] > 0 and result.get("_ctx_before_compact", 0) > 0:
            pre = result["_ctx_before_compact"]
            cache_r = usage.get("cache_read_input_tokens") or 0
            headroom = max(0, result["_segment_limit"] - pre)
            summary = max(0, ctx_snapshot - cache_r)
            result["tokens_wasted"] += headroom + summary
    turn = result["turn_count"]
    if result["context_per_turn"] and result["context_per_turn"][-1][0] == turn:
        result["context_per_turn"][-1] = (turn, ctx_snapshot)
    else:
        result["context_per_turn"].append((turn, ctx_snapshot))
    out_tok = usage.get("output_tokens") or 0
    if out_tok > 0:
        msg_id = msg.get("id")
        at = seen["history_at"].get(msg_id) if msg_id else None
        history = result["context_history"]
        if at is None:
            history.append(out_tok)
            if msg_id:
                seen["history_at"][msg_id] = len(history) - 1
        else:
            history[at] = max(history[at], out_tok)


def _apply_compaction_state(obj, result, segment_window, model_limit):
    if not _is_compaction_entry(obj):
        return
    result["compact_count"] += 1
    result["context_history"].append(None)
    result["_ctx_before_compact"] = compaction_pre_tokens(obj) or result["_pre_compact_ctx"]
    # Budget of the segment that just ended: the window it was expected to
    # compact in, or the model's full window when it clearly ran past that.
    result["_segment_limit"] = widen_for_overshoot(segment_window, model_limit, result["_segment_peak"])
    result["_segment_peak"] = 0
    result["total_context_built"] += result["_segment_limit"]
    result["turns_since_compact"] = 0
    result["context_at_last_compact"] = -1
    result["context_per_turn"] = []


def _extract_file_path(inp):
    """Extract the first string file path from tool input."""
    for key in ("file_path", "path"):
        val = inp.get(key)
        if isinstance(val, str):
            return val
    return None


def _record_tool_use(block, result, active_subagents):
    result["tool_calls"] += 1
    inp = block.get("input", {})
    tool_name = block.get("name", "")
    file_path = _extract_file_path(inp)

    if file_path:
        result["recent_tools"].append(f"{tool_name} {os.path.basename(file_path)}")
        result["files_touched"].add(file_path)
        if tool_name in ("Edit", "Write", "MultiEdit"):
            fname = os.path.basename(file_path)
            result["current_turn_file_edits"][fname] = result["current_turn_file_edits"].get(fname, 0) + 1
    else:
        cmd = inp.get("command", "")
        short = cmd.split()[0] if cmd else ""
        result["recent_tools"].append(f"{tool_name} {short}".strip())

    if tool_name in ("Task", "Agent"):
        task_id = block.get("id", "")
        if task_id:
            active_subagents.add(task_id)


def _update_tool_activity(obj, result, active_subagents, seen):
    if obj.get("type") != "assistant" or "message" not in obj:
        return
    content = obj["message"].get("content", [])
    has_thinking = False
    if isinstance(content, list):
        for block in content:
            if not isinstance(block, dict):
                continue
            if block.get("type") == "thinking":
                has_thinking = True
            if block.get("type") == "tool_use":
                _record_tool_use(block, result, active_subagents)
    # Count a response once, however many lines its thinking spans.
    if has_thinking and seen["counter"].new_thinking(obj["message"]):
        result["thinking_count"] += 1


def _update_tool_errors(obj, result):
    if obj.get("type") != "user" or "message" not in obj:
        return
    content = obj["message"].get("content", [])
    if isinstance(content, list):
        for block in content:
            if isinstance(block, dict) and block.get("type") == "tool_result" and block.get("is_error"):
                result["tool_errors"] += 1


def parse_transcript(transcript_path, context_limit=None, model_context_limit=None):
    """Collect the analytics the status line input does not carry.

    `context_limit` is the window finished segments are measured against (the
    session's auto-compact window). Given `model_context_limit`, a segment that
    clearly outgrew it is measured against the model's window instead.
    """
    if context_limit is None:
        context_limit = DEFAULT_CONTEXT_LIMIT
    if model_context_limit is None:
        model_context_limit = context_limit
    result = _new_metrics()
    try:
        with open(transcript_path, "r") as f:
            lines = f.readlines()
    except OSError:
        debug_log(f"parse_transcript could not read: {transcript_path}")
        return result

    active_subagents = set()
    seen = {"counter": ResponseCounter(), "history_at": {}}
    for obj in _iter_json_objects(lines):
        _update_turn_state(obj, result)
        _update_usage_metrics(obj, result, seen)
        _apply_compaction_state(obj, result, context_limit, model_context_limit)
        _update_tool_activity(obj, result, active_subagents, seen)
        _update_tool_errors(obj, result)

    result["subagent_count"] = len(active_subagents)
    return result
