"""
claude_tui_core — shared domain logic layer.

Each sub-module has a single responsibility (SRP):
  models   — Anthropic model registry (pricing, context windows)
  context_window — the window a session really fills (auto-compact window)
  network  — External HTTP communication (status page, OAuth usage)
  settings — Config file loading with hot-reload
"""
from .models import (
    MODEL_PRICING,
    MODEL_CONTEXT_WINDOW,
    DEFAULT_CONTEXT_LIMIT,
    COMPACT_BUFFER,
    get_context_limit,
    get_default_auto_compact_window,
    get_model_pricing,
    get_model_pricing_fuzzy,
    split_cache_creation,
    uncounted_usage,
    ResponseCounter,
    cache_write_cost,
    session_usage,
    total_usage,
)
from .context_window import (
    compaction_ceiling,
    compaction_pre_tokens,
    get_auto_compact_window,
    widen_for_overshoot,
    window_from_used_percentage,
)
from .settings import load_settings, get_setting, reset_settings_cache
from .network import (
    cached_scoped_limits,
    fetch_api_status,
    fetch_usage,
)
from .formatting import (
    format_api_status,
    format_usage_session,
    format_usage_weekly,
    format_usage_scoped,
    format_usage_scoped_items,
)

__all__ = [
    "ResponseCounter",
    "MODEL_PRICING",
    "MODEL_CONTEXT_WINDOW",
    "DEFAULT_CONTEXT_LIMIT",
    "COMPACT_BUFFER",
    "get_context_limit",
    "get_default_auto_compact_window",
    "compaction_ceiling",
    "compaction_pre_tokens",
    "get_auto_compact_window",
    "widen_for_overshoot",
    "window_from_used_percentage",
    "get_model_pricing",
    "get_model_pricing_fuzzy",
    "split_cache_creation",
    "uncounted_usage",
    "cache_write_cost",
    "session_usage",
    "total_usage",
    "load_settings",
    "get_setting",
    "reset_settings_cache",
    "fetch_api_status",
    "format_api_status",
    "fetch_usage",
    "format_usage_session",
    "format_usage_weekly",
    "format_usage_scoped",
    "format_usage_scoped_items",
    "cached_scoped_limits",
]
