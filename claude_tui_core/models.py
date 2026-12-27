"""
Single source of truth for all Anthropic model domain data.
Owns: MODEL_PRICING, MODEL_CONTEXT_WINDOW, MODEL_AUTO_COMPACT_WINDOW,
COMPACT_BUFFER, get_context_limit(), get_default_auto_compact_window(),
get_model_pricing(), split_cache_creation(), cache_write_cost(), uncounted_usage(),
ResponseCounter, session_usage(), total_usage(), line_time()
"""

import json
from datetime import datetime
from pathlib import Path

# Context window sizes by model family.
# Substring-matched against the model ID (first match wins), so order the more
# specific keys before broader ones. Models absent here fall back to
# DEFAULT_CONTEXT_LIMIT (200k) — that covers Haiku 4.5, older/legacy Sonnet, and
# the 200k Opus releases (4.5 and earlier). The 1M window starts at Opus 4.6,
# so this cannot be collapsed to a "claude-opus-4" prefix.
MODEL_CONTEXT_WINDOW = {
    "claude-opus-5": 1_000_000,
    "claude-opus-4-8": 1_000_000,
    "claude-opus-4-7": 1_000_000,
    "claude-opus-4-6": 1_000_000,
    "claude-fable-5": 1_000_000,
    "claude-sonnet-5": 1_000_000,
    "claude-haiku-5-5": 1_000_000,
    "claude-mythos": 1_000_000,   # Mythos preview / Mythos 5.x
}
DEFAULT_CONTEXT_LIMIT = 200_000
COMPACT_BUFFER = 33_000

# Where Claude Code auto-compacts by default, which is not the model's window.
# On the current native-1M models the default ("auto") auto-compact window is
# 400K, so a session compacts at about 367K (window - COMPACT_BUFFER) and never
# gets near 1M unless the user raises the window. Models absent here compact at
# their context window. Substring-matched like MODEL_CONTEXT_WINDOW.
MODEL_AUTO_COMPACT_WINDOW = {
    "claude-fable-5": 400_000,
    "claude-mythos-5": 400_000,
    "claude-opus-5": 400_000,
    "claude-opus-4-8": 400_000,
    "claude-opus-4-7": 400_000,
    "claude-sonnet-5": 400_000,
    "claude-haiku-5-5": 400_000,
}

# Pricing per million tokens (input, cache_read, cache_write, output).
# `cache_write` is the 5-minute rate (1.25x input). A 1-hour write costs
# CACHE_WRITE_1H_MULTIPLIER x input instead; Claude Code sessions write almost
# entirely to the 1-hour cache, so price writes with cache_write_cost().
# `cache_read` is listed per model because it is no longer a flat 0.1x input.
# Keys are substring-matched against the model ID (get_model_pricing), first
# match wins: keep a specific key ("claude-opus-5-5") above the broader one it
# contains ("claude-opus-5").
# Haiku 5.5 is priced by prompt length (5x above 100K tokens per request); the
# registry carries the base tier because totals are not kept per request.
MODEL_PRICING = {
    "claude-fable-5-2": {   # cache read 0.025x
        "input": 8.0,
        "cache_read": 0.20,
        "cache_write": 10.0,
        "output": 40.0,
    },
    "claude-fable-5-1": {   # cache read 0.025x
        "input": 10.0,
        "cache_read": 0.25,
        "cache_write": 12.5,
        "output": 50.0,
    },
    "claude-fable-5": {
        "input": 10.0,
        "cache_read": 1.0,
        "cache_write": 12.5,
        "output": 50.0,
    },
    "claude-mythos-5-2": {   # same as Fable 5.2
        "input": 8.0,
        "cache_read": 0.20,
        "cache_write": 10.0,
        "output": 40.0,
    },
    "claude-mythos-5-1": {   # same as Fable 5.1
        "input": 10.0,
        "cache_read": 0.25,
        "cache_write": 12.5,
        "output": 50.0,
    },
    "claude-mythos": {   # Mythos preview / Mythos 5
        "input": 10.0,
        "cache_read": 1.0,
        "cache_write": 12.5,
        "output": 50.0,
    },
    "claude-opus-5-6": {   # cache read 0.05x
        "input": 4.0,
        "cache_read": 0.20,
        "cache_write": 5.0,
        "output": 20.0,
    },
    "claude-opus-5-5": {   # cache read 0.05x
        "input": 4.0,
        "cache_read": 0.20,
        "cache_write": 5.0,
        "output": 20.0,
    },
    "claude-opus-5": {
        "input": 5.0,
        "cache_read": 0.5,
        "cache_write": 6.25,
        "output": 25.0,
    },
    "claude-opus-4-8": {
        "input": 5.0,
        "cache_read": 0.5,
        "cache_write": 6.25,
        "output": 25.0,
    },
    "claude-opus-4-7": {
        "input": 5.0,
        "cache_read": 0.5,
        "cache_write": 6.25,
        "output": 25.0,
    },
    "claude-opus-4-6": {
        "input": 5.0,
        "cache_read": 0.5,
        "cache_write": 6.25,
        "output": 25.0,
    },
    "claude-opus-4-5": {   # 200k window, but Opus-tier pricing
        "input": 5.0,
        "cache_read": 0.5,
        "cache_write": 6.25,
        "output": 25.0,
    },
    "claude-sonnet-5-6": {   # cache read 0.05x
        "input": 2.0,
        "cache_read": 0.10,
        "cache_write": 2.5,
        "output": 10.0,
    },
    "claude-sonnet-5-5": {   # cache read 0.05x
        "input": 2.0,
        "cache_read": 0.10,
        "cache_write": 2.5,
        "output": 10.0,
    },
    "claude-sonnet-5": {
        "input": 2.0,
        "cache_read": 0.20,
        "cache_write": 2.5,
        "output": 10.0,
    },
    "claude-sonnet-4-6": {
        "input": 3.0,
        "cache_read": 0.30,
        "cache_write": 3.75,
        "output": 15.0,
    },
    "claude-haiku-5-5": {   # prompts up to 100K tokens
        "input": 0.10,
        "cache_read": 0.01,
        "cache_write": 0.125,
        "output": 0.50,
    },
    "claude-haiku-4-5": {
        "input": 1.0,
        "cache_read": 0.10,
        "cache_write": 1.25,
        "output": 5.0,
    },
    "claude-sonnet-3-5": {
        "input": 3.0,
        "cache_read": 0.30,
        "cache_write": 3.75,
        "output": 15.0,
    },
    "claude-haiku-3-5": {
        "input": 0.80,
        "cache_read": 0.08,
        "cache_write": 1.0,
        "output": 4.0,
    },
}

CACHE_WRITE_1H_MULTIPLIER = 2.0

DEFAULT_MODEL_PRICING_KEY = "claude-sonnet-4-6"

# Deterministic aliases for abbreviated model keys used by sniffer logs.
# Keys are normalized (lowercase alnum only).
FUZZY_PRICING_ALIASES = {
    "fable52": "claude-fable-5-2",
    "fable51": "claude-fable-5-1",
    "fable5": "claude-fable-5",
    "fable": "claude-fable-5-2",
    "mythos52": "claude-mythos-5-2",
    "mythos51": "claude-mythos-5-1",
    "mythos": "claude-mythos",
    "opus56": "claude-opus-5-6",
    "opus55": "claude-opus-5-5",
    "sonnet56": "claude-sonnet-5-6",
    "sonnet55": "claude-sonnet-5-5",
    "sonnet5": "claude-sonnet-5",
    "haiku55": "claude-haiku-5-5",
    "claudeopus5": "claude-opus-5",
    "opus5": "claude-opus-5",
    "claudeopus46": "claude-opus-4-6",
    "claudeopus4": "claude-opus-4-6",
    "opus46": "claude-opus-4-6",
    "opus4": "claude-opus-4-6",
    "opus": "claude-opus-4-6",
    "claudesonnet46": "claude-sonnet-4-6",
    "claudesonnet4": "claude-sonnet-4-6",
    "sonnet46": "claude-sonnet-4-6",
    "sonnet4": "claude-sonnet-4-6",
    "claudesonnet35": "claude-sonnet-3-5",
    "claudesonnet3": "claude-sonnet-3-5",
    "sonnet35": "claude-sonnet-3-5",
    "sonnet3": "claude-sonnet-3-5",
    "sonnet": "claude-sonnet-4-6",
    "claudehaiku45": "claude-haiku-4-5",
    "claudehaiku4": "claude-haiku-4-5",
    "haiku45": "claude-haiku-4-5",
    "haiku4": "claude-haiku-4-5",
    "claudehaiku35": "claude-haiku-3-5",
    "claudehaiku3": "claude-haiku-3-5",
    "haiku35": "claude-haiku-3-5",
    "haiku3": "claude-haiku-3-5",
    "haiku": "claude-haiku-4-5",
}


def _normalize_model_id(model_id: str) -> str:
    """Normalize model IDs for robust fuzzy matching."""
    return "".join(ch for ch in model_id.lower() if ch.isalnum())


def get_context_limit(model_id: str) -> int:
    """Resolve context window for any model ID string."""
    for key, limit in MODEL_CONTEXT_WINDOW.items():
        if key in model_id:
            return limit
    return DEFAULT_CONTEXT_LIMIT


def get_default_auto_compact_window(model_id: str, context_limit: int | None = None) -> int:
    """Claude Code's default auto-compact window for a model, capped at its context window."""
    if context_limit is None:
        context_limit = get_context_limit(model_id)
    for key, window in MODEL_AUTO_COMPACT_WINDOW.items():
        if key in (model_id or ""):
            return min(window, context_limit)
    return context_limit


def split_cache_creation(usage: dict) -> tuple[int, int]:
    """Split a response's cache-write tokens into (5-minute, 1-hour).

    `usage.cache_creation` carries the per-TTL breakdown. Without it (older
    transcripts) every write counts as a 5-minute write, as before.
    """
    total = usage.get("cache_creation_input_tokens") or 0
    breakdown = usage.get("cache_creation")
    one_hour = 0
    if isinstance(breakdown, dict):
        one_hour = breakdown.get("ephemeral_1h_input_tokens") or 0
    one_hour = max(0, min(one_hour, total))
    return total - one_hour, one_hour


USAGE_CACHE_1H = "cache_creation_1h_input_tokens"
_USAGE_COUNTERS = (
    "input_tokens",
    "cache_read_input_tokens",
    "cache_creation_input_tokens",
    "output_tokens",
)


def uncounted_usage(counted: dict, message: dict) -> dict:
    """The part of a transcript message's usage that has not been counted yet.

    Claude Code writes one transcript line per content block, so a response
    with a thinking block and a tool call is two lines, and each repeats the
    whole response's usage. Summing every line bills that response twice.

    `counted` is the caller's running record, response ID -> usage already
    added. The result holds only what this line adds: everything on a
    response's first line, nothing on a repeat, and the difference if a later
    line reports more than an earlier one did. It has the token fields of a
    `usage` dict plus `cache_creation_1h_input_tokens`, the 1-hour share of the
    cache writes. That share is counted on its own, so a line that only adds
    the per-TTL breakdown still moves its tokens to the 1-hour rate; the
    5-minute share is whatever the running totals leave over.
    Messages without an ID cannot be matched up and count in full.
    """
    usage = message.get("usage") or {}
    now = {name: usage.get(name) or 0 for name in _USAGE_COUNTERS}
    now[USAGE_CACHE_1H] = split_cache_creation(usage)[1]

    message_id = message.get("id")
    before = counted.get(message_id, {}) if message_id else {}
    if message_id:
        counted[message_id] = {name: max(count, before.get(name, 0)) for name, count in now.items()}

    return {name: max(0, count - before.get(name, 0)) for name, count in now.items()}


def cache_write_cost(tokens_total: int, tokens_1h: int, pricing: dict) -> float:
    """USD cost of cache writes, pricing the 1-hour share at its higher rate."""
    tokens_1h = max(0, min(tokens_1h, tokens_total))
    rate_5m = pricing.get("cache_write", pricing["input"] * 1.25)
    rate_1h = pricing["input"] * CACHE_WRITE_1H_MULTIPLIER
    return ((tokens_total - tokens_1h) * rate_5m + tokens_1h * rate_1h) / 1_000_000


def get_model_pricing(model_id: str) -> dict:
    """Resolve pricing dictionary for a model ID. Falls back to Sonnet 4.6."""
    for key, pricing in MODEL_PRICING.items():
        if key in model_id:
            return pricing
    return MODEL_PRICING[DEFAULT_MODEL_PRICING_KEY]


def get_model_pricing_fuzzy(model_id: str) -> dict:
    """
    Fuzzy pricing lookup for abbreviated model keys (used by sniffer).
    Handles 'claude-sonnet-4' -> 'claude-sonnet-4-6', etc.
    """
    if not model_id:
        return MODEL_PRICING[DEFAULT_MODEL_PRICING_KEY]

    m = _normalize_model_id(model_id)
    if not m:
        return MODEL_PRICING[DEFAULT_MODEL_PRICING_KEY]

    # Canonical model key found within a longer model identifier.
    for key, pricing in MODEL_PRICING.items():
        if _normalize_model_id(key) in m:
            return pricing

    # Deterministic shorthand aliases (e.g. "opus", "claude-sonnet-3").
    for alias, canonical in FUZZY_PRICING_ALIASES.items():
        if alias in m:
            return MODEL_PRICING[canonical]

    return MODEL_PRICING[DEFAULT_MODEL_PRICING_KEY]


class ResponseCounter:
    """Per-response bookkeeping shared by the transcript parsers.

    Claude Code writes one transcript line per content block, each carrying
    the response's message.id and repeating its whole usage. Counting lines
    counts a response two or three times, so every parser asks this instead:
    whether a line starts a response, whether it is the first sign of the
    response's thinking, and what usage it adds to the totals. A line without
    an id stands for a response of its own.
    """

    def __init__(self):
        self.counted_usage = {}  # response ID -> usage already in the totals
        self._responses = set()
        self._thinking = set()

    def new_response(self, message: dict) -> bool:
        """True for the first line of a response."""
        return self._first(self._responses, message)

    def new_thinking(self, message: dict) -> bool:
        """True the first time a response is seen to think (call it only for
        a line that holds a thinking block)."""
        return self._first(self._thinking, message)

    def add_usage(self, message: dict) -> dict:
        """The part of this line's usage not yet in the totals (uncounted_usage)."""
        return uncounted_usage(self.counted_usage, message)

    @staticmethod
    def _first(seen: set, message: dict) -> bool:
        msg_id = message.get("id") if isinstance(message, dict) else None
        if not msg_id:
            return True
        if msg_id in seen:
            return False
        seen.add(msg_id)
        return True


def line_time(record: dict) -> datetime | None:
    """When a transcript line was written, or None if it does not say."""
    try:
        when = datetime.fromisoformat(record["timestamp"])
    except (KeyError, TypeError, ValueError):
        return None
    return when if when.tzinfo else None


# Name of each count in a usage group -> its field in uncounted_usage().
_GROUP_TOKENS = {
    "input": "input_tokens",
    "cache_read": "cache_read_input_tokens",
    "cache_creation": "cache_creation_input_tokens",
    "cache_creation_1h": USAGE_CACHE_1H,
    "output": "output_tokens",
}


def _empty_usage() -> dict:
    return {
        "transcripts": [],  # names of the transcripts that hold a response
        "responses": 0,
        "tokens": dict.fromkeys(_GROUP_TOKENS, 0),
        "cost": {"input": 0.0, "cache_read": 0.0, "cache_write": 0.0, "output": 0.0, "total": 0.0},
    }


def _count_usage(paths, since, counter, is_copy=None) -> dict:
    """Usage of the responses in `paths` that `counter` has not counted yet."""
    result = _empty_usage()
    names = set()
    by_model = {}  # model ID -> its tokens, since each model has its own prices
    for path in paths:
        try:
            f = open(path, encoding="utf-8", errors="replace")
        except OSError:
            continue
        with f:
            for line in f:
                if '"usage"' not in line:
                    continue
                try:
                    record = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if not isinstance(record, dict) or record.get("type") != "assistant":
                    continue
                message = record.get("message")
                if not isinstance(message, dict) or not message.get("usage"):
                    continue
                if since is not None:
                    when = line_time(record)
                    if when is None or when < since:
                        continue
                if is_copy is not None and is_copy(record):
                    continue
                # A synthetic line (an error, an interrupted request) has
                # all-zero usage and is no response.
                if not any(uncounted_usage({}, message).values()):
                    continue
                names.add(Path(path).stem)
                if counter.new_response(message):
                    result["responses"] += 1
                new = counter.add_usage(message)
                tokens = by_model.setdefault(message.get("model") or "", dict.fromkeys(_GROUP_TOKENS, 0))
                for name, field in _GROUP_TOKENS.items():
                    tokens[name] += new[field]

    cost = result["cost"]
    for model, tokens in by_model.items():
        pricing = get_model_pricing(model)
        for name, count in tokens.items():
            result["tokens"][name] += count
        for name in ("input", "cache_read", "output"):
            cost[name] += tokens[name] * pricing[name] / 1_000_000
        # The 1-hour share can be larger than the writes added here: another
        # transcript counted them as 5-minute writes, and this one says they
        # were 1-hour. Price it on top, then take off its 5-minute price.
        one_hour = tokens["cache_creation_1h"]
        cost["cache_write"] += (
            cache_write_cost(tokens["cache_creation"] + one_hour, one_hour, pricing)
            - cache_write_cost(one_hour, 0, pricing))
    cost["total"] = cost["input"] + cost["cache_read"] + cost["cache_write"] + cost["output"]
    result["transcripts"] = sorted(names)
    return result


def session_usage(transcript, subagents=(), since: datetime | None = None,
                  counter: ResponseCounter | None = None) -> dict:
    """Tokens and cost of a session: {"main": group, "subagents": group}.

    `transcript` is the session's own transcript, `subagents` those of its
    subagents (projects.subagent_transcripts()). Each response is priced by
    the model that wrote it. With `since` (an aware datetime), only responses
    written at or after it count.

    Pass one `counter` to every call whose results are added up: the same
    response can be in the transcripts of two sessions.

    A session forked from another gets a copy of its subagent transcripts,
    whose lines keep the first session's ID. They count for the session that
    ran them, and for this one only when that session's transcript is gone.
    """
    transcript = Path(transcript)
    if counter is None:
        counter = ResponseCounter()

    def is_copy(record):
        session = record.get("sessionId")
        return (isinstance(session, str) and session != transcript.stem
                and transcript.with_name(session + ".jsonl").exists())

    return {
        "main": _count_usage([transcript], since, counter),
        "subagents": _count_usage(subagents, since, counter, is_copy),
    }


def total_usage(groups) -> dict:
    """The sum of several usage groups, naming each transcript once."""
    total = _empty_usage()
    names = set()
    for group in groups:
        names.update(group["transcripts"])
        total["responses"] += group["responses"]
        for part in ("tokens", "cost"):
            for name, amount in group[part].items():
                total[part][name] += amount
    total["transcripts"] = sorted(names)
    return total
