"""Shared parsing and formatting for UI commands."""

import json
import os
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

# Slash commands run these scripts with plain python3, not through the
# claudetui dispatcher that puts the shared packages on PYTHONPATH. They sit
# two levels up: the repo root, or libexec in the Homebrew install. Resolve
# the ~/.claude/commands/tui symlink first.
_SHARED_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.realpath(__file__))))
if _SHARED_ROOT not in sys.path:
    sys.path.insert(0, _SHARED_ROOT)

from claude_tui_core.models import (
    MODEL_PRICING,
    MODEL_CONTEXT_WINDOW,
    DEFAULT_CONTEXT_LIMIT,
    get_context_limit,
    split_cache_creation,
    uncounted_usage,
    cache_write_cost,
)
from claude_tui_core.context_window import (
    compaction_ceiling,
    compaction_pre_tokens,
    get_auto_compact_window,
    widen_for_overshoot,
)
from claude_tui_components.utils import format_tokens


def find_transcript(cwd: Optional[str] = None) -> Optional[str]:
    """Find the most recent transcript for the given working directory."""
    if cwd is None:
        cwd = os.getcwd()
    projects_dir = Path.home() / ".claude" / "projects"
    project_name = "-" + cwd.replace("/", "-").lstrip("-")
    project_dir = projects_dir / project_name
    if not project_dir.exists():
        project_name = cwd.replace("/", "-").lstrip("-")
        project_dir = projects_dir / project_name
    if not project_dir.exists():
        return None
    jsonl_files = sorted(
        project_dir.glob("*.jsonl"), key=lambda f: f.stat().st_mtime, reverse=True
    )
    return str(jsonl_files[0]) if jsonl_files else None


def create_empty_result(path: str) -> dict[str, Any]:
    """Create empty result dict with all fields."""
    return {
        "path": path,
        "model": "",
        "session_id": Path(path).stem[:8],
        "start_time": None,
        "end_time": None,
        "turns": 0,
        "responses": 0,
        "compact_count": 0,
        "compact_events": [],
        "tokens": {
            "input": 0,
            "cache_read": 0,
            "cache_creation": 0,
            "cache_creation_1h": 0,  # share of cache_creation written to the 1-hour cache
            "output": 0,
        },
        # Context size of each response, None at each compaction. (The
        # monitor's and statusline's context_history is output tokens.)
        "context_sizes": [],
        "per_response": [],
        "tool_counts": Counter(),
        "tool_errors": 0,
        "tool_error_details": [],
        "files_read": Counter(),
        "files_edited": Counter(),
        "thinking_count": 0,
        "subagent_count": 0,
        "turns_since_compact": 0,
    }


def read_transcript_lines(path: str) -> list[str]:
    """Read transcript file and return list of lines."""
    try:
        with open(path, "r") as f:
            return f.readlines()
    except (FileNotFoundError, PermissionError):
        return []


def parse_json_line(line: str) -> Optional[dict[str, Any]]:
    """Parse a single JSON line, return None if invalid."""
    line = line.strip()
    if not line:
        return None
    try:
        return json.loads(line)
    except json.JSONDecodeError:
        return None


def update_timestamps(ts: Optional[str]) -> dict[str, Optional[str]]:
    """Calculate timestamp updates."""
    if not ts:
        return {"start_time": None, "end_time": None}
    return {"start_time": ts, "end_time": ts}


def merge_timestamps(
    existing: dict[str, Any],
    updates: dict[str, Optional[str]],
) -> dict[str, Any]:
    """Merge timestamp updates with existing data."""
    if updates["start_time"] and not existing.get("start_time"):
        existing["start_time"] = updates["start_time"]
    if updates["end_time"]:
        existing["end_time"] = updates["end_time"]
    return existing


def extract_model(obj: dict[str, Any]) -> Optional[str]:
    """Extract model from object if present."""
    etype = obj.get("type", "")
    if etype == "assistant" and "message" in obj:
        model = obj["message"].get("model", "")
        if model:
            return model
    return None


def merge_model(existing: str, new_model: Optional[str]) -> str:
    """Merge model if not already set."""
    if not existing and new_model:
        return new_model
    return existing


def has_text_content(content: Any) -> bool:
    """Check if content has text."""
    if isinstance(content, list):
        for block in content:
            if isinstance(block, dict) and block.get("type") == "text":
                return True
    elif isinstance(content, str) and content.strip():
        return True
    return False


def calc_user_turn(obj: dict[str, Any]) -> dict[str, bool]:
    """Calculate user turn data from object."""
    etype = obj.get("type", "")
    if etype == "user" and not obj.get("isMeta"):
        content = obj.get("message", {}).get("content", "")
        if has_text_content(content):
            return {"is_user_turn": True, "has_text": True}
    return {"is_user_turn": False, "has_text": False}


def extract_error_text(block: dict[str, Any]) -> str:
    """Extract error text from tool result block."""
    bc = block.get("content", "")
    if isinstance(bc, list):
        for b in bc:
            if isinstance(b, dict) and b.get("type") == "text":
                return b.get("text", "")[:100]
    elif isinstance(bc, str):
        return bc[:100]
    return ""


def calc_tool_error(obj: dict[str, Any]) -> Optional[dict[str, str]]:
    """Calculate tool error data from object."""
    etype = obj.get("type", "")
    if etype != "user" or "message" not in obj:
        return None

    content = obj.get("message", {}).get("content", [])
    if not isinstance(content, list):
        return None

    for block in content:
        if not isinstance(block, dict):
            continue
        if block.get("type") != "tool_result":
            continue
        if not block.get("is_error"):
            continue

        return {
            "error_text": extract_error_text(block),
            "tool_id": block.get("tool_use_id", ""),
        }
    return None


def merge_tool_errors(
    data: dict[str, Any], error: Optional[dict[str, str]]
) -> dict[str, Any]:
    """Merge tool error into accumulated data."""
    if error:
        data["tool_errors"] += 1
        data["tool_error_details"].append(
            {
                "turn": data.get("current_turn", 0),
                "error": error["error_text"],
            }
        )
    return data


def extract_subagent_id(block: dict[str, Any]) -> Optional[str]:
    """Extract subagent ID from tool use block."""
    name = block.get("name", "")
    if name in ("Task", "Agent"):
        return block.get("id", "")
    return None


def extract_filename(block: dict[str, Any], name: str) -> tuple[Optional[str], bool]:
    """Extract filename from tool input."""
    inp = block.get("input", {})
    fp = inp.get("file_path", inp.get("path", ""))
    if fp:
        return os.path.basename(fp), name in ("Edit", "Write", "MultiEdit")
    return None, False


def process_single_block(block: Any) -> dict[str, Optional[str] | bool]:
    """Process a single content block and return extracted data."""
    result: dict[str, Optional[str] | bool] = {
        "tool_name": None,
        "subagent_id": None,
        "filename": None,
        "is_edited": False,
        "has_thinking": False,
    }

    if not isinstance(block, dict):
        return result

    btype = block.get("type")
    if btype == "thinking":
        result["has_thinking"] = True

    if btype == "tool_use":
        result["tool_name"] = block.get("name", "unknown")
        result["subagent_id"] = extract_subagent_id(block)
        fname: Optional[str] = None
        is_edited_val: bool = False
        fname, is_edited_val = extract_filename(block, str(result["tool_name"]))
        result["filename"] = fname
        result["is_edited"] = is_edited_val

    return result


def calc_tool_uses(content: Any) -> dict[str, Any]:
    """Calculate tool uses data from content blocks."""
    tool_counts: Counter = Counter()
    subagent_ids: set = set()
    files_read: Counter = Counter()
    files_edited: Counter = Counter()
    has_thinking = False

    if not isinstance(content, list):
        return {
            "tool_counts": tool_counts,
            "subagent_ids": subagent_ids,
            "files_read": files_read,
            "files_edited": files_edited,
            "has_thinking": has_thinking,
        }

    for block in content:
        block_data = process_single_block(block)

        if block_data["has_thinking"]:
            has_thinking = True

        if block_data["tool_name"]:
            tool_counts[block_data["tool_name"]] += 1

        if block_data["subagent_id"]:
            subagent_ids.add(block_data["subagent_id"])

        if block_data["filename"]:
            if block_data["is_edited"]:
                files_edited[block_data["filename"]] += 1
            else:
                files_read[block_data["filename"]] += 1

    return {
        "tool_counts": tool_counts,
        "subagent_ids": subagent_ids,
        "files_read": files_read,
        "files_edited": files_edited,
        "has_thinking": has_thinking,
    }


def merge_tool_uses(data: dict[str, Any], tool_data: dict[str, Any]) -> dict[str, Any]:
    """Merge tool uses into accumulated data."""
    data["tool_counts"].update(tool_data["tool_counts"])
    data["files_read"].update(tool_data["files_read"])
    data["files_edited"].update(tool_data["files_edited"])
    if tool_data["has_thinking"]:
        data["thinking_count"] += 1
    return data


def calc_usage(usage: Any) -> Optional[dict[str, int]]:
    """Calculate usage data from usage dict."""
    if not usage:
        return None

    inp_t = usage.get("input_tokens") or 0
    cache_r = usage.get("cache_read_input_tokens") or 0
    cache_c = usage.get("cache_creation_input_tokens") or 0
    out_t = usage.get("output_tokens") or 0

    return {
        "input": inp_t,
        "cache_read": cache_r,
        "cache_creation": cache_c,
        "cache_creation_1h": split_cache_creation(usage)[1],
        "output": out_t,
        "total": inp_t + cache_r + cache_c + out_t,
    }


def merge_usage(
    data: dict[str, Any], usage: Optional[dict[str, int]]
) -> dict[str, Any]:
    """Merge usage into accumulated data."""
    if not usage:
        return data

    data["tokens"]["input"] += usage["input"]
    data["tokens"]["cache_read"] += usage["cache_read"]
    data["tokens"]["cache_creation"] += usage["cache_creation"]
    data["tokens"]["cache_creation_1h"] = (
        data["tokens"].get("cache_creation_1h", 0) + usage.get("cache_creation_1h", 0)
    )
    data["tokens"]["output"] += usage["output"]

    return data


def calc_response_context(
    usage: dict[str, int],
    current_turn: int,
    ts: Optional[str],
) -> Optional[dict[str, Any]]:
    """Calculate response context data."""
    if not usage:
        return None

    return {
        "turn": current_turn,
        "ctx": usage["total"],
        "input": usage["input"],
        "cache_read": usage["cache_read"],
        "cache_creation": usage["cache_creation"],
        "cache_creation_1h": usage["cache_creation_1h"],
        "output": usage["output"],
        "timestamp": ts,
    }


_SNAPSHOT_COUNTERS = ("ctx", "input", "cache_read", "cache_creation", "cache_creation_1h", "output")


def current_segment(r: dict[str, Any]) -> list[dict[str, Any]]:
    """The per-response snapshots since the last compaction.

    context_sizes holds one entry per per_response row, plus a None marker
    at each compaction, so the rows before the last marker are counted there.
    """
    history = r["context_sizes"]
    markers = [i for i, v in enumerate(history) if v is None]
    if not markers:
        return list(r["per_response"])
    before = sum(1 for v in history[: markers[-1]] if v is not None)
    return r["per_response"][before:]


def merge_response_context(
    data: dict[str, Any],
    ctx_data: Optional[dict[str, Any]],
) -> dict[str, Any]:
    """Merge response context into accumulated data."""
    if ctx_data:
        data["context_sizes"].append(ctx_data["ctx"])
        data["per_response"].append(ctx_data)
    return data


def is_compaction_event(obj: dict[str, Any]) -> bool:
    """Check if object represents a compaction event."""
    etype = obj.get("type", "")
    if etype == "summary":
        return True
    if etype == "system" and obj.get("subtype") == "compact_boundary":
        return True
    return False


def calc_compaction(
    ctx_before: int,
    current_turn: int,
    ts: Optional[str],
    turns_since_compact: int,
) -> dict[str, Any]:
    """Calculate compaction event data."""
    return {
        "turn": current_turn,
        "context_before": ctx_before,
        "turns_since_last": turns_since_compact,
        "timestamp": ts,
    }


def merge_compaction(
    data: dict[str, Any],
    compaction: dict[str, Any],
) -> dict[str, Any]:
    """Merge compaction into accumulated data."""
    data["compact_count"] += 1
    data["context_sizes"].append(None)
    data["compact_events"].append(compaction)
    data["turns_since_compact"] = 0
    return data


def merge_turn_count(
    data: dict[str, Any],
    is_user_turn: bool,
) -> dict[str, Any]:
    """Merge turn count into accumulated data."""
    if is_user_turn:
        data["turns"] += 1
        data["turns_since_compact"] += 1
    return data


def parse_transcript(path: str) -> dict[str, Any]:
    """Parse a transcript JSONL file into a comprehensive report dict."""
    data = create_empty_result(path)

    lines = read_transcript_lines(path)
    counted_usage: dict = {}  # response ID -> usage already added to the totals
    segment_peak = 0  # largest context seen since the last compaction
    # response ID -> where its snapshot sits in per_response / context_sizes
    snapshot_at: dict = {}
    seen_responses: set = set()  # response IDs already counted
    session_cwd = ""  # project the session ran in, for its project settings
    thinking_responses: set = set()  # response IDs already counted as thinking

    for line in lines:
        obj = parse_json_line(line)
        if obj is None:
            continue

        if not session_cwd and isinstance(obj.get("cwd"), str):
            session_cwd = obj["cwd"]
        ts = obj.get("timestamp")
        timestamps = update_timestamps(ts)
        data = merge_timestamps(data, timestamps)

        model = extract_model(obj)
        data["model"] = merge_model(data["model"], model)

        user_turn = calc_user_turn(obj)
        data = merge_turn_count(data, user_turn["is_user_turn"])
        data["current_turn"] = data["turns"]

        error = calc_tool_error(obj)
        data = merge_tool_errors(data, error)

        etype = obj.get("type", "")
        if etype == "assistant" and "message" in obj:
            msg = obj["message"]
            content = msg.get("content", [])
            usage = msg.get("usage", {})

            # A response spans one transcript line per content block, each
            # repeating its usage. Counts, totals and the per-response list
            # take a response once; a repeat only confirms the context size.
            msg_id = msg.get("id")
            if not msg_id or msg_id not in seen_responses:
                data["responses"] += 1
                if msg_id:
                    seen_responses.add(msg_id)

            tool_data = calc_tool_uses(content)
            if tool_data["has_thinking"] and msg_id:
                if msg_id in thinking_responses:
                    tool_data["has_thinking"] = False
                thinking_responses.add(msg_id)
            data = merge_tool_uses(data, tool_data)
            data["subagents"] = data.get("subagents", set()) | tool_data["subagent_ids"]

            usage_data = calc_usage(usage)
            if usage_data:
                new = uncounted_usage(counted_usage, msg)
                data = merge_usage(data, {
                    "input": new["input_tokens"],
                    "cache_read": new["cache_read_input_tokens"],
                    "cache_creation": new["cache_creation_input_tokens"],
                    "cache_creation_1h": new["cache_creation_1h_input_tokens"],
                    "output": new["output_tokens"],
                })
                # A synthetic message (an error, an interrupted request) has
                # all-zero usage: it says nothing about the context size.
                ctx_data = None
                if usage_data["total"] > 0:
                    ctx_data = calc_response_context(usage_data, data["turns"], ts)
                # The first line with a context size makes the response's
                # snapshot (an earlier zero-usage line of it made none).
                if ctx_data is not None and not (msg_id and msg_id in snapshot_at):
                    data = merge_response_context(data, ctx_data)
                    if msg_id:
                        snapshot_at[msg_id] = (
                            len(data["per_response"]) - 1,
                            len(data["context_sizes"]) - 1,
                        )
                elif ctx_data is not None:
                    # A later line of the same response can report more of any
                    # counter (or add the cache TTL split): keep the largest.
                    at_response, at_history = snapshot_at[msg_id]
                    stored = data["per_response"][at_response]
                    for key in _SNAPSHOT_COUNTERS:
                        stored[key] = max(stored.get(key, 0), ctx_data[key])
                    data["context_sizes"][at_history] = stored["ctx"]
                if ctx_data is not None:
                    data["last_context"] = ctx_data["ctx"]
                    segment_peak = max(segment_peak, ctx_data["ctx"])

        if is_compaction_event(obj):
            compaction = calc_compaction(
                compaction_pre_tokens(obj) or data.get("last_context", 0),
                data["turns"],
                ts,
                data["turns_since_compact"],
            )
            compaction["segment_peak"] = segment_peak
            segment_peak = 0
            data = merge_compaction(data, compaction)

    data["subagent_count"] = len(data.get("subagents", set()))
    data["last_context"] = data.get("last_context", 0)
    # Measure against the window the session compacts in (400K by default on
    # 1M models). A segment that clearly ran past it was on the model's full
    # window; that is decided per segment, so one oversized segment long ago
    # does not change what the current one is measured against.
    model_limit = get_context_limit(data["model"])
    window = get_auto_compact_window(data["model"], model_limit, session_cwd or None)
    snapshot_limit = None  # window of the last finished segment that had a response
    for evt in data["compact_events"]:
        peak = evt.pop("segment_peak", 0)
        evt["limit"] = widen_for_overshoot(window, model_limit, peak)
        if peak > 0:
            snapshot_limit = evt["limit"]
    data["model_context_limit"] = model_limit
    if segment_peak == 0 and snapshot_limit is not None:
        # Nothing has arrived since the last compaction, so last_context is
        # still the snapshot from before it: keep that segment's window.
        data["context_limit"] = snapshot_limit
    else:
        data["context_limit"] = widen_for_overshoot(window, model_limit, segment_peak)
    data.pop("subagents", None)
    data.pop("current_turn", None)

    return data


def get_pricing(model: str) -> dict[str, float]:
    """Get pricing dict for a model string."""
    for key, p in MODEL_PRICING.items():
        if key in model:
            return p
    return MODEL_PRICING["claude-sonnet-4-6"]


def tokens_until_compaction(last_context: int, ctx_limit: int) -> int:
    """Tokens the session can still add before it compacts, never negative."""
    return max(0, int(compaction_ceiling(ctx_limit) - last_context))


def cache_write_rate(tokens: dict[str, int], cost: dict[str, float], pricing: dict[str, float]) -> float:
    """Effective $/M paid for cache writes: 5-minute and 1-hour writes are priced apart."""
    written = tokens.get("cache_creation", 0)
    if written > 0:
        return cost["cache_write"] / written * 1_000_000
    return pricing["cache_write"]


def calc_cost(
    tokens: dict[str, int],
    pricing: dict[str, float],
) -> dict[str, float]:
    """Calculate costs from token counts and pricing."""
    c_input = tokens["input"] * pricing["input"] / 1_000_000
    c_cache_read = tokens["cache_read"] * pricing["cache_read"] / 1_000_000
    c_cache_write = cache_write_cost(
        tokens.get("cache_creation", 0), tokens.get("cache_creation_1h", 0), pricing
    )
    c_output = tokens["output"] * pricing["output"] / 1_000_000
    return {
        "input": c_input,
        "cache_read": c_cache_read,
        "cache_write": c_cache_write,
        "output": c_output,
        "total": c_input + c_cache_read + c_cache_write + c_output,
    }


def format_duration(start_ts: Optional[str], end_ts: Optional[str] = None) -> str:
    """Format duration between two ISO timestamps."""
    if not start_ts:
        return "unknown"
    try:
        start = datetime.fromisoformat(start_ts.replace("Z", "+00:00"))
        if end_ts:
            end = datetime.fromisoformat(end_ts.replace("Z", "+00:00"))
        else:
            end = datetime.now(timezone.utc)
        secs = int((end - start).total_seconds())
        h, m = secs // 3600, (secs % 3600) // 60
        return f"{h}h {m}m" if h > 0 else f"{m}m"
    except (ValueError, OSError):
        return "unknown"



def get_transcript_path() -> Optional[str]:
    """Get transcript path from argv or auto-detect."""
    if len(sys.argv) > 1:
        return sys.argv[1]
    return find_transcript()
