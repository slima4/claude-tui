"""
Permanent test suite for claude_tui_core.
Covers models (pricing/limits), settings (hot-reload), and network formatting.
"""

import unittest
import os
import json
import re
import tempfile
import time
from datetime import datetime
from unittest.mock import patch, MagicMock

# Resolve auto-compact windows from Claude Code's defaults, not from whatever
# this machine's own Claude Code settings or environment happen to say.
_ISOLATED_CONFIG = tempfile.TemporaryDirectory(prefix="claudetui-test-")
os.environ["CLAUDE_CONFIG_DIR"] = _ISOLATED_CONFIG.name
os.environ.pop("CLAUDE_CODE_AUTO_COMPACT_WINDOW", None)
os.environ.pop("CLAUDE_AUTOCOMPACT_PCT_OVERRIDE", None)

from claude_tui_core.models import (
    get_context_limit, 
    get_model_pricing, 
    get_model_pricing_fuzzy,
    MODEL_PRICING
)
from claude_tui_core.models import (
    ResponseCounter,
    cache_write_cost,
    get_default_auto_compact_window,
    session_usage,
    split_cache_creation,
    total_usage,
    uncounted_usage,
)
from claude_tui_core import context_window
from claude_tui_core import projects
from claude_tui_core.formatting import format_usage_scoped
from claude_tui_core.settings import get_setting, load_settings, reset_settings_cache
from claude_tui_core.network import (
    _try_acquire_lock,
    format_api_status, 
    format_usage_session,
    format_usage_weekly,
    fetch_api_status
)

class TestModels(unittest.TestCase):
    def test_context_limits(self):
        # Opus 4 has 1M
        self.assertEqual(get_context_limit("claude-opus-4-6"), 1_000_000)
        # Claude 3 Opus defaults to 200k
        self.assertEqual(get_context_limit("claude-3-opus-20240229"), 200_000)
        # Others default to 200k
        self.assertEqual(get_context_limit("claude-sonnet-3-5"), 200_000)
        self.assertEqual(get_context_limit("unknown"), 200_000)

    def test_pricing_lookup(self):
        p = get_model_pricing("claude-sonnet-4-6")
        self.assertEqual(p["input"], 3.0)
        self.assertEqual(p["output"], 15.0)

    def test_fuzzy_pricing(self):
        # Sonnet 4 abbreviated
        p = get_model_pricing_fuzzy("claude-sonnet-4")
        self.assertIs(p, MODEL_PRICING["claude-sonnet-4-6"])

        # Sonnet 3.5 abbreviated
        p2 = get_model_pricing_fuzzy("claude-sonnet-3")
        self.assertIs(p2, MODEL_PRICING["claude-sonnet-3-5"])

        # Family shortcuts should map to the right tier
        self.assertIs(get_model_pricing_fuzzy("opus"), MODEL_PRICING["claude-opus-4-6"])
        self.assertIs(get_model_pricing_fuzzy("haiku"), MODEL_PRICING["claude-haiku-4-5"])

        # Version-family aliases should resolve deterministically
        self.assertIs(get_model_pricing_fuzzy("sonnet4"), MODEL_PRICING["claude-sonnet-4-6"])
        self.assertIs(get_model_pricing_fuzzy("sonnet3"), MODEL_PRICING["claude-sonnet-3-5"])
        self.assertIs(get_model_pricing_fuzzy("haiku4"), MODEL_PRICING["claude-haiku-4-5"])
        self.assertIs(get_model_pricing_fuzzy("haiku3"), MODEL_PRICING["claude-haiku-3-5"])

        # Empty/Unknown defaults to Sonnet 4.6
        self.assertEqual(get_model_pricing_fuzzy(""), MODEL_PRICING["claude-sonnet-4-6"])
        self.assertEqual(get_model_pricing_fuzzy("-"), MODEL_PRICING["claude-sonnet-4-6"])
        self.assertEqual(get_model_pricing_fuzzy("unknown"), MODEL_PRICING["claude-sonnet-4-6"])

    def test_specific_model_key_wins_over_the_family_it_contains(self):
        # Substring matching is first-match-wins: 5.2 must not price as Fable 5.
        fable52 = get_model_pricing("claude-fable-5-2")
        self.assertEqual((fable52["input"], fable52["output"]), (8.0, 40.0))
        self.assertEqual(fable52["cache_read"], 0.20)
        self.assertEqual(get_model_pricing("claude-fable-5")["cache_read"], 1.0)
        self.assertEqual(get_model_pricing("claude-opus-5-5")["input"], 4.0)
        self.assertEqual(get_model_pricing("claude-opus-5")["input"], 5.0)
        self.assertEqual(get_model_pricing("claude-sonnet-5-5")["cache_read"], 0.10)
        self.assertEqual(get_model_pricing("claude-sonnet-5")["cache_read"], 0.20)
        self.assertEqual(get_model_pricing("claude-haiku-5-5")["input"], 0.10)
        self.assertEqual(get_model_pricing("claude-mythos-5-2")["input"], 8.0)
        self.assertEqual(get_model_pricing("claude-mythos-preview")["input"], 10.0)
        # Same order has to hold for abbreviated ids.
        self.assertIs(get_model_pricing_fuzzy("opus-5-5"), MODEL_PRICING["claude-opus-5-5"])
        self.assertIs(get_model_pricing_fuzzy("fable-5-2"), MODEL_PRICING["claude-fable-5-2"])
        self.assertIs(get_model_pricing_fuzzy("claude-opus-5"), MODEL_PRICING["claude-opus-5"])

    def test_opus_and_sonnet_5_6_have_their_own_price(self):
        opus = {"input": 4.0, "cache_read": 0.20, "cache_write": 5.0, "output": 20.0}
        sonnet = {"input": 2.0, "cache_read": 0.10, "cache_write": 2.5, "output": 10.0}
        for family, price in (("opus", opus), ("sonnet", sonnet)):
            model, broader = f"claude-{family}-5-6", f"claude-{family}-5"
            self.assertEqual(get_model_pricing(model), price)
            self.assertIs(get_model_pricing(model), MODEL_PRICING[model])
            self.assertIsNot(get_model_pricing(model), MODEL_PRICING[broader])
            self.assertIs(get_model_pricing(broader), MODEL_PRICING[broader])
            for short in (f"{family}-5-6", f"{family}56", f"{family} 5.6"):
                self.assertIs(get_model_pricing_fuzzy(short), MODEL_PRICING[model])
            self.assertEqual(get_context_limit(model), 1_000_000)
            self.assertEqual(get_default_auto_compact_window(model), 400_000)
        # 1-hour cache writes, which Claude Code's main chat uses.
        self.assertAlmostEqual(cache_write_cost(1_000_000, 1_000_000, opus), 8.0)
        self.assertAlmostEqual(cache_write_cost(1_000_000, 1_000_000, sonnet), 4.0)

    def test_cache_write_priced_by_ttl(self):
        fable = MODEL_PRICING["claude-fable-5-2"]
        usage = {
            "cache_creation_input_tokens": 1_000_000,
            "cache_creation": {"ephemeral_1h_input_tokens": 600_000, "ephemeral_5m_input_tokens": 400_000},
        }
        self.assertEqual(split_cache_creation(usage), (400_000, 600_000))
        # 0.4M at the 5-minute rate ($10) + 0.6M at the 1-hour rate (2 x $8).
        self.assertAlmostEqual(cache_write_cost(1_000_000, 600_000, fable), 4.0 + 9.6)
        # No per-TTL breakdown (older transcripts): all 5-minute, as before.
        self.assertEqual(split_cache_creation({"cache_creation_input_tokens": 500}), (500, 0))
        self.assertAlmostEqual(cache_write_cost(1_000_000, 0, fable), 10.0)
        # A breakdown larger than the total cannot push the 5-minute share negative.
        self.assertEqual(
            split_cache_creation({"cache_creation_input_tokens": 10, "cache_creation": {"ephemeral_1h_input_tokens": 99}}),
            (0, 10),
        )

    def test_usage_of_a_response_is_counted_once(self):
        # One transcript line per content block; every line repeats the usage.
        usage = {
            "input_tokens": 3, "cache_read_input_tokens": 100_000, "output_tokens": 500,
            "cache_creation_input_tokens": 2_000,
            "cache_creation": {"ephemeral_5m_input_tokens": 0, "ephemeral_1h_input_tokens": 2_000},
        }
        counted = {}
        first = uncounted_usage(counted, {"id": "msg_1", "usage": usage})
        self.assertEqual(first["cache_read_input_tokens"], 100_000)
        self.assertEqual(first["output_tokens"], 500)
        self.assertEqual(first["cache_creation_input_tokens"], 2_000)
        self.assertEqual(first["cache_creation_1h_input_tokens"], 2_000)
        repeat = uncounted_usage(counted, {"id": "msg_1", "usage": usage})
        self.assertEqual(set(repeat.values()), {0})
        # A later line that reports more adds only the difference.
        grown = uncounted_usage(counted, {"id": "msg_1", "usage": dict(usage, output_tokens=800)})
        self.assertEqual(grown["output_tokens"], 300)
        self.assertEqual(grown["cache_read_input_tokens"], 0)
        # Another response counts in full; so does a message with no ID.
        self.assertEqual(uncounted_usage(counted, {"id": "msg_2", "usage": usage})["output_tokens"], 500)
        for _ in range(2):
            self.assertEqual(uncounted_usage(counted, {"usage": usage})["output_tokens"], 500)
        self.assertEqual(uncounted_usage(counted, {"id": "msg_3"})["output_tokens"], 0)

    def test_ttl_breakdown_arriving_on_a_later_line_is_not_lost(self):
        # First line: the total alone. Later line: same total, now with its
        # per-TTL breakdown. No new tokens, but they belong at the 1-hour rate.
        counted = {}
        bare = {"cache_creation_input_tokens": 1_000_000}
        full = dict(bare, cache_creation={"ephemeral_5m_input_tokens": 0, "ephemeral_1h_input_tokens": 1_000_000})
        total = one_hour = 0
        for usage in (bare, full, full):
            new = uncounted_usage(counted, {"id": "msg_1", "usage": usage})
            total += new["cache_creation_input_tokens"]
            one_hour += new["cache_creation_1h_input_tokens"]
        self.assertEqual((total, one_hour), (1_000_000, 1_000_000))
        self.assertAlmostEqual(cache_write_cost(total, one_hour, MODEL_PRICING["claude-fable-5-2"]), 16.0)

    def test_default_auto_compact_window(self):
        # Current 1M models compact in a 400K window by default.
        for model in ("claude-fable-5-2", "claude-opus-5-5", "claude-opus-4-7", "claude-sonnet-5", "claude-haiku-5-5"):
            self.assertEqual(get_default_auto_compact_window(model), 400_000, model)
        # Others compact at their own context window.
        self.assertEqual(get_default_auto_compact_window("claude-opus-4-6"), 1_000_000)
        self.assertEqual(get_default_auto_compact_window("claude-haiku-4-5"), 200_000)
        self.assertEqual(get_default_auto_compact_window("unknown"), 200_000)
        # Never larger than the window the caller knows the model has.
        self.assertEqual(get_default_auto_compact_window("claude-fable-5-2", 200_000), 200_000)


class TestContextWindow(unittest.TestCase):
    def _configured(self, model, settings=None, env=None):
        environ = {k: v for k, v in os.environ.items() if k != context_window.AUTO_COMPACT_WINDOW_ENV}
        if env is not None:
            environ[context_window.AUTO_COMPACT_WINDOW_ENV] = env
        with patch.object(context_window, "_load_claude_settings", return_value=settings or {}), \
                patch.dict(os.environ, environ, clear=True):
            return context_window.get_auto_compact_window(model)

    def test_default_when_nothing_is_configured(self):
        self.assertEqual(self._configured("claude-fable-5-2"), 400_000)
        self.assertEqual(self._configured("claude-opus-4-6"), 1_000_000)

    def test_user_settings(self):
        self.assertEqual(self._configured("claude-fable-5-2", {"autoCompactWindow": 500_000}), 500_000)
        per_model = {
            "autoCompactWindow": 500_000,
            "modelSettings": {"claude-fable-5-2": {"autoCompactWindow": 1_000_000}},
        }
        # What /autocompact saved for the model beats the top-level key...
        self.assertEqual(self._configured("claude-fable-5-2", per_model), 1_000_000)
        self.assertEqual(self._configured("claude-fable-5-2[1m]", per_model), 1_000_000)
        self.assertEqual(self._configured("claude-fable-5-2-20261101", per_model), 1_000_000)
        # ...and only for that model.
        self.assertEqual(self._configured("claude-opus-5-5", per_model), 500_000)
        # An entry for a model whose name this one merely starts with is not its entry.
        older = {"modelSettings": {"claude-opus-5": {"autoCompactWindow": 1_000_000},
                                   "claude-fable-5": {"autoCompactWindow": 1_000_000}}}
        self.assertEqual(self._configured("claude-opus-5-5", older), 400_000)
        self.assertEqual(self._configured("claude-fable-5-2", older), 400_000)
        self.assertEqual(self._configured("claude-opus-5", older), 1_000_000)
        # "auto" means the default, even with a top-level value in the file.
        auto = {"autoCompactWindow": 500_000, "modelSettings": {"claude-fable-5-2": {"autoCompactWindow": "auto"}}}
        self.assertEqual(self._configured("claude-fable-5-2", auto), 400_000)
        # Below the minimum Claude Code accepts: not a usable setting.
        self.assertEqual(self._configured("claude-fable-5-2", {"autoCompactWindow": 5}), 400_000)

    def test_environment_overrides_settings(self):
        settings = {"autoCompactWindow": 500_000}
        self.assertEqual(self._configured("claude-fable-5-2", settings, env="300000"), 300_000)
        self.assertEqual(self._configured("claude-fable-5-2", settings, env="250k"), 250_000)
        self.assertEqual(self._configured("claude-fable-5-2", settings, env="1M"), 1_000_000)
        # A bare small number is tokens, which Claude Code raises to its minimum.
        self.assertEqual(self._configured("claude-fable-5-2", settings, env="200"), 100_000)
        # Unusable value: ignored, settings apply.
        for junk in ("lots", "", "inf", "nan", "-5", "0"):
            self.assertEqual(self._configured("claude-fable-5-2", settings, env=junk), 500_000, junk)
        for junk in (float("inf"), float("nan"), 1e999, True, [], {}):
            self.assertEqual(self._configured("claude-fable-5-2", {"autoCompactWindow": junk}), 400_000, junk)
        # The `env` block of settings.json sets it for the session too.
        self.assertEqual(
            self._configured("claude-fable-5-2", {"env": {"CLAUDE_CODE_AUTO_COMPACT_WINDOW": "600k"}}), 600_000
        )

    def test_never_larger_than_the_model_window(self):
        self.assertEqual(self._configured("claude-haiku-4-5", {"autoCompactWindow": 900_000}), 200_000)

    def test_widen_for_overshoot(self):
        widen = context_window.widen_for_overshoot
        self.assertEqual(widen(400_000, 1_000_000, 380_000), 400_000)
        # One big turn past the window right before compaction is not a bigger window.
        self.assertEqual(widen(400_000, 1_000_000, 430_000), 400_000)
        self.assertEqual(widen(400_000, 1_000_000, 613_000), 1_000_000)
        self.assertEqual(widen(200_000, 200_000, 999_000), 200_000)

    def test_project_settings_come_before_the_users(self):
        def write(path, data):
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w") as f:
                json.dump(data, f)
        with tempfile.TemporaryDirectory() as user, tempfile.TemporaryDirectory() as project:
            write(os.path.join(user, "settings.json"), {"autoCompactWindow": 300_000})
            shared = os.path.join(project, ".claude", "settings.json")
            local = os.path.join(project, ".claude", "settings.local.json")
            with patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": user}):
                os.environ.pop("CLAUDE_CODE_AUTO_COMPACT_WINDOW", None)
                get = context_window.get_auto_compact_window
                self.assertEqual(get("claude-fable-5-2"), 300_000)
                self.assertEqual(get("claude-fable-5-2", project_dir=project), 300_000)
                write(shared, {"autoCompactWindow": 500_000})
                self.assertEqual(get("claude-fable-5-2", project_dir=project), 500_000)
                write(local, {"autoCompactWindow": 600_000})
                self.assertEqual(get("claude-fable-5-2", project_dir=project), 600_000)
                # Without the project, only the user's file counts.
                self.assertEqual(get("claude-fable-5-2"), 300_000)
                # A per-model entry anywhere comes before any top-level value.
                write(os.path.join(user, "settings.json"),
                      {"modelSettings": {"claude-fable-5-2": {"autoCompactWindow": 700_000}}})
                self.assertEqual(get("claude-fable-5-2", project_dir=project), 700_000)
                # The env block of a project file counts as well.
                write(local, {"env": {"CLAUDE_CODE_AUTO_COMPACT_WINDOW": "250k",
                                      "CLAUDE_AUTOCOMPACT_PCT_OVERRIDE": "50"}})
                self.assertEqual(get("claude-fable-5-2", project_dir=project), 250_000)
                os.environ.pop("CLAUDE_AUTOCOMPACT_PCT_OVERRIDE", None)
                self.assertEqual(context_window.compaction_ceiling(400_000, project), 200_000)
                self.assertEqual(context_window.compaction_ceiling(400_000), 367_000)

    def test_settings_rewritten_within_one_clock_tick(self):
        with tempfile.TemporaryDirectory() as user:
            path = os.path.join(user, "settings.json")
            with patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": user}):
                os.environ.pop("CLAUDE_CODE_AUTO_COMPACT_WINDOW", None)
                with open(path, "w") as f:
                    json.dump({"autoCompactWindow": 300_000}, f)
                stamp = os.stat(path).st_mtime_ns
                self.assertEqual(context_window.get_auto_compact_window("claude-fable-5-2"), 300_000)
                with open(path, "w") as f:
                    json.dump({"autoCompactWindow": 500_000, "theme": "dark"}, f)
                os.utime(path, ns=(stamp, stamp))  # same mtime as the first write
                self.assertEqual(context_window.get_auto_compact_window("claude-fable-5-2"), 500_000)

    def test_response_counter(self):
        from claude_tui_core.models import ResponseCounter
        counter = ResponseCounter()
        usage = {"input_tokens": 1, "cache_read_input_tokens": 100, "output_tokens": 10}
        line = {"id": "msg_1", "usage": usage}
        self.assertTrue(counter.new_response(line))
        self.assertFalse(counter.new_response(line))
        self.assertTrue(counter.new_thinking(line))
        self.assertFalse(counter.new_thinking(line))
        self.assertEqual(counter.add_usage(line)["cache_read_input_tokens"], 100)
        self.assertEqual(counter.add_usage(line)["cache_read_input_tokens"], 0)  # repeat line
        # Lines without an id each stand for a response.
        self.assertTrue(counter.new_response({}))
        self.assertTrue(counter.new_response({}))

    def test_compaction_pre_tokens(self):
        pre = context_window.compaction_pre_tokens
        self.assertEqual(pre({"type": "system", "subtype": "compact_boundary",
                              "compactMetadata": {"trigger": "auto", "preTokens": 372140}}), 372140)
        for entry in ({"type": "summary"}, {"compactMetadata": {"preTokens": 0}},
                      {"compactMetadata": {"preTokens": "x"}}, {"compactMetadata": None}):
            self.assertIsNone(pre(entry))

    def test_compaction_ceiling(self):
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("CLAUDE_AUTOCOMPACT_PCT_OVERRIDE", None)
            self.assertEqual(context_window.compaction_ceiling(400_000), 367_000)
        # A lower percentage override moves the compaction point earlier ...
        with patch.dict(os.environ, {"CLAUDE_AUTOCOMPACT_PCT_OVERRIDE": "50"}):
            self.assertEqual(context_window.compaction_ceiling(400_000), 200_000)
        # ... but never later than the buffer allows, and junk is ignored.
        for value in ("99", "0", "abc", "150"):
            with patch.dict(os.environ, {"CLAUDE_AUTOCOMPACT_PCT_OVERRIDE": value}):
                self.assertEqual(context_window.compaction_ceiling(400_000), 367_000)
        # Digits int() cannot read are ignored, not a crash.
        for value in ("²", "５０", " 50 "):
            with patch.dict(os.environ, {"CLAUDE_AUTOCOMPACT_PCT_OVERRIDE": value}):
                expected = 200_000 if value == " 50 " else 367_000
                self.assertEqual(context_window.compaction_ceiling(400_000), expected)
        # Set in the settings env block, which a separate terminal does not inherit.
        with tempfile.TemporaryDirectory() as td:
            with open(os.path.join(td, "settings.json"), "w") as f:
                json.dump({"env": {"CLAUDE_AUTOCOMPACT_PCT_OVERRIDE": "50"}}, f)
            with patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": td}):
                os.environ.pop("CLAUDE_AUTOCOMPACT_PCT_OVERRIDE", None)
                self.assertEqual(context_window.compaction_ceiling(400_000), 200_000)
                # The process environment wins over the settings file.
                os.environ["CLAUDE_AUTOCOMPACT_PCT_OVERRIDE"] = "75"
                self.assertEqual(context_window.compaction_ceiling(400_000), 300_000)

    def test_settings_file_is_read_from_config_dir(self):
        with tempfile.TemporaryDirectory() as td:
            with open(os.path.join(td, "settings.json"), "w") as f:
                json.dump({"modelSettings": {"claude-fable-5-2": {"autoCompactWindow": 700_000}}}, f)
            with patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": td}):
                self.assertEqual(context_window.get_auto_compact_window("claude-fable-5-2"), 700_000)
        # A broken or missing file falls back to the default.
        with tempfile.TemporaryDirectory() as td:
            with open(os.path.join(td, "settings.json"), "w") as f:
                f.write("{not json")
            with patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": td}):
                self.assertEqual(context_window.get_auto_compact_window("claude-fable-5-2"), 400_000)


class TestSettings(unittest.TestCase):
    def setUp(self):
        reset_settings_cache()
        self.test_config_path = os.path.expanduser("~/.claude/claudeui_test.json")

    @patch("os.path.join")
    @patch("os.path.getmtime")
    def test_hot_reload(self, mock_mtime, mock_join):
        # Setup mock path
        mock_join.return_value = "dummy_config.json"
        
        # Fake config content
        config_v1 = {"sparkline": {"enabled": True}}
        config_v2 = {"sparkline": {"enabled": False}}
        
        with patch("builtins.open", unittest.mock.mock_open(read_data=json.dumps(config_v1))):
            mock_mtime.return_value = 100
            self.assertTrue(get_setting("sparkline", "enabled"))
            
        # Change mtime and content
        with patch("builtins.open", unittest.mock.mock_open(read_data=json.dumps(config_v2))):
            mock_mtime.return_value = 200
            self.assertFalse(get_setting("sparkline", "enabled"))

    def test_defaults(self):
        self.assertEqual(get_setting("nonexistent", default="ok"), "ok")
        self.assertEqual(get_setting("nested", "not", "there", default=123), 123)

class TestNetwork(unittest.TestCase):
    def test_format_api_status(self):
        # Operational
        self.assertEqual(format_api_status({"status": "none", "components": {}}), "")
        
        # Major outage
        status = {
            "status": "critical",
            "components": {"Claude Code": "major_outage"}
        }
        res = format_api_status(status)
        self.assertIn("outage", res.lower())

    def test_format_usage(self):
        usage = {
            "five_hour": {"utilization": 50.0, "resets_at": "2099-01-01T00:00:00Z"}
        }
        res = format_usage_session(usage)
        self.assertIn("S", res)
        self.assertIn("50%", res)

    def test_scoped_bars_without_their_names(self):
        from claude_tui_core.formatting import format_usage_scoped, format_usage_scoped_items
        usage = {"limits": [{"group": "weekly", "percent": 88, "resets_at": "2099-01-01T00:00:00Z",
                             "scope": {"model": {"display_name": "Fable"}}}]}
        strip = lambda s: re.sub(r"\x1b\[[0-9;]*m", "", s)
        self.assertIn("Fable weekly", strip(format_usage_scoped(usage)[0]))
        short = strip(format_usage_scoped(usage, named=False)[0])
        self.assertIn("F 88%", short)
        self.assertNotIn("Fable", short)
        self.assertEqual(format_usage_scoped_items(usage)[0][0], 88)

    def test_unnamed_scoped_bars_keep_names_that_share_an_initial(self):
        from claude_tui_core import format_usage_scoped_items  # exported from the package
        reset = "2099-01-01T00:00:00Z"
        usage = {"limits": [
            {"group": "weekly", "percent": 88, "resets_at": reset, "scope": {"model": {"display_name": "Fable"}}},
            {"group": "weekly", "percent": 40, "resets_at": reset, "scope": {"surface": {"name": "Fable Code"}}},
            {"group": "weekly", "percent": 10, "resets_at": reset, "scope": {"model": {"display_name": "Opus"}}},
        ]}
        strip = lambda s: re.sub(r"\x1b\[[0-9;]*m", "", s)
        lines = [strip(line) for _, line in format_usage_scoped_items(usage, named=False)]
        self.assertIn("Fable weekly", lines[0])
        self.assertIn("Fable Code weekly", lines[1])
        self.assertNotIn("Opus", lines[2])

    def test_cached_scoped_limits_only_while_fresh(self):
        from claude_tui_core import network
        limits = [{"kind": "weekly_scoped", "percent": 92,
                   "scope": {"model": {"id": "claude-fable-5-2", "display_name": "Fable"}}}]
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "usage-cache.json")
            with patch.object(network, "USAGE_CACHE_PATH", path):
                self.assertIsNone(network.cached_scoped_limits())  # no cache yet
                with open(path, "w") as f:
                    json.dump({"fetched_at": time.time(), "limits": limits}, f)
                self.assertEqual(network.cached_scoped_limits(), limits)
                with open(path, "w") as f:
                    json.dump({"fetched_at": time.time() - 3600, "limits": limits}, f)
                self.assertIsNone(network.cached_scoped_limits())  # stale
                with open(path, "w") as f:
                    json.dump({"fetched_at": time.time(), "limits": []}, f)
                self.assertIsNone(network.cached_scoped_limits())

    def test_format_usage_null_window(self):
        # /api/oauth/usage returns `five_hour: null` on weekly-only plans;
        # the key is present, so a `.get(key, {})` default does not apply.
        usage = {
            "five_hour": None,
            "seven_day": {"utilization": 48.0, "resets_at": "2099-01-01T00:00:00Z"},
        }
        self.assertEqual(format_usage_session(usage), "")
        self.assertIn("48%", format_usage_weekly(usage))

    def test_format_usage_scoped(self):
        # Shape of /api/oauth/usage `limits`: account-wide entries have no
        # scope; the Fable entry is the one the weekly bar does not show.
        usage = {
            "seven_day": {"utilization": 48.0, "resets_at": "2099-01-01T00:00:00Z"},
            "limits": [
                {"kind": "weekly_all", "group": "weekly", "percent": 48, "scope": None,
                 "resets_at": "2099-01-01T00:00:00Z"},
                {"kind": "weekly_scoped", "group": "weekly", "percent": 81, "percent_precise": 80.4,
                 "resets_at": "2099-01-01T00:00:00Z",
                 "scope": {"model": {"id": None, "display_name": "Fable"}, "surface": None}},
            ],
        }
        lines = format_usage_scoped(usage)
        self.assertEqual(len(lines), 1)
        plain = re.sub(r"\033\[[0-9;]*m", "", lines[0])
        # The displayed figure, as for the weekly bar; not the precise one.
        self.assertIn("F 81%", plain)
        self.assertIn("Fable weekly", plain)
        precise_only = {"limits": [dict(usage["limits"][1], percent=None)]}
        self.assertIn("F 80%", re.sub(r"\033\[[0-9;]*m", "", format_usage_scoped(precise_only)[0]))
        # Nothing scoped, no list, malformed entries: no bars, no crash.
        self.assertEqual(format_usage_scoped({"limits": usage["limits"][:1]}), [])
        self.assertEqual(format_usage_scoped({"limits": None}), [])
        self.assertEqual(format_usage_scoped(None), [])
        self.assertEqual(
            format_usage_scoped({"limits": ["x", {"scope": {"model": {"display_name": "Fable"}}, "percent": None}]}), []
        )

    def test_usage_cache_keeps_plan_limits(self):
        from claude_tui_core.network import _build_usage_cache
        cache = _build_usage_cache({"five_hour": None, "seven_day": {"utilization": 1}, "limits": [{"kind": "x"}, "junk"]})
        self.assertEqual(cache["limits"], [{"kind": "x"}])
        self.assertEqual(_build_usage_cache({})["limits"], [])

    @patch("claude_tui_core.network._read_json_file")
    @patch("threading.Thread")
    def test_background_refresh_trigger(self, mock_thread, mock_read):
        # Mock stale cache
        mock_read.return_value = {"fetched_at": 0, "status": "none"}

        # Call with background=True
        res = fetch_api_status(background=True)

        # Should return stale cache
        self.assertEqual(res["status"], "none")
        # Should have started a thread
        mock_thread.assert_called_once()

    @patch("claude_tui_core.network.fcntl.flock", side_effect=OSError("locked"))
    @patch("claude_tui_core.network.open")
    def test_lock_fd_closed_on_lock_failure(self, mock_open, _mock_flock):
        mock_fd = MagicMock()
        mock_open.return_value = mock_fd

        res = _try_acquire_lock("/tmp/claudetui-test.lock")
        self.assertIsNone(res)
        mock_fd.close.assert_called_once()

    @patch("claude_tui_core.network._try_acquire_lock", return_value=1)
    @patch("claude_tui_core.network._release_lock")
    @patch("claude_tui_core.network._load_oauth_token", return_value="tok")
    @patch("claude_tui_core.network._fetch_https_json", return_value=(429, {}))
    @patch("claude_tui_core.network._write_json_file")
    @patch("claude_tui_core.network._read_json_file")
    def test_429_persists_retry_after(self, mock_read, mock_write, _mfetch, _mtoken, _mrel, _mlock):
        """429 response must write updated retry_after to disk so other processes honour it."""
        mock_read.return_value = {"fetched_at": 0, "retry_count": 0, "retry_after": 0}
        from claude_tui_core.network import fetch_usage
        fetch_usage(background=False)
        mock_write.assert_called_once()
        written = mock_write.call_args[0][1]
        self.assertGreater(written["retry_after"], time.time())
        self.assertEqual(written["retry_count"], 1)


class TestProjects(unittest.TestCase):
    """Finding a project's transcripts, and which project a transcript is in."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = os.path.join(self._tmp.name, "projects")
        os.makedirs(self.root)

    def tearDown(self):
        self._tmp.cleanup()

    def transcript(self, folder, name, *cwds, mtime=None):
        """Write a transcript whose lines record `cwds`, in that order."""
        d = os.path.join(self.root, folder)
        os.makedirs(d, exist_ok=True)
        path = os.path.join(d, name + ".jsonl")
        with open(path, "w") as f:
            f.write(json.dumps({"type": "file-history-snapshot"}) + "\n")
            for cwd in cwds:
                f.write(json.dumps({"type": "user", "cwd": cwd}) + "\n")
        if mtime is not None:
            os.utime(path, (mtime, mtime))
        return path

    def test_folder_name_replaces_every_non_alphanumeric(self):
        self.assertEqual(projects.project_dir_name("/Users/me/my app.v2_x"),
                         "-Users-me-my-app-v2-x")

    def test_finds_a_path_with_spaces_and_dots(self):
        cwd = "/Users/me/Library/Application Support/my.app"
        path = self.transcript("-Users-me-Library-Application-Support-my-app", "s1", cwd)
        self.assertEqual(projects.find_transcript(cwd, root=self.root), path)

    def test_finds_the_newest_transcript(self):
        self.transcript("-a-b", "old", "/a/b", mtime=1000)
        new = self.transcript("-a-b", "new", "/a/b", mtime=2000)
        self.assertEqual(projects.find_transcript("/a/b", root=self.root), new)

    def test_unknown_directory(self):
        self.assertIsNone(projects.find_transcript("/nowhere", root=self.root))

    def test_finds_a_long_path_whose_folder_name_was_cut(self):
        cwd = "/deep/" + "/".join(["segment%02d" % i for i in range(25)])
        name = projects.project_dir_name(cwd)
        self.assertGreater(len(name), projects.MAX_NAME_LENGTH)
        cut = name[:projects.MAX_NAME_LENGTH]
        # Another long path with the same first 200 characters.
        self.transcript(cut + "-otherhash", "x", cwd + "-other")
        path = self.transcript(cut + "-somehash", "s1", cwd)
        self.assertEqual(projects.find_transcript(cwd, root=self.root), path)

    def test_cut_folder_whose_newest_transcript_has_no_cwd_yet(self):
        cwd = "/deep/" + "/".join(["segment%02d" % i for i in range(25)])
        cut = projects.project_dir_name(cwd)[:projects.MAX_NAME_LENGTH]
        older = self.transcript(cut + "-somehash", "older", cwd, mtime=1000)
        self.transcript(cut + "-somehash", "just-started", mtime=2000)
        self.assertEqual(projects.project_dir(cwd, root=self.root),
                         projects.Path(older).parent)

    def test_name_longer_than_a_file_name_is_looked_up_by_its_cut(self):
        cwd = "/" + "x" * 300
        self.assertIsNone(projects.find_transcript(cwd, root=self.root))
        cut = projects.project_dir_name(cwd)[:projects.MAX_NAME_LENGTH]
        path = self.transcript(cut + "-somehash", "s1", cwd)
        self.assertEqual(projects.find_transcript(cwd, root=self.root), path)

    def test_since_leaves_out_older_transcripts(self):
        self.transcript("-w-app", "old", "/w/app", mtime=1000)
        new = self.transcript("-w-app-pkg", "new", "/w/app/pkg", mtime=3000)
        self.transcript("-w-app-pkg", "stale", "/w/app/pkg", mtime=1500)
        found = projects.session_transcripts("/w/app", root=self.root,
                                             subdirectories=True, since=2000)
        self.assertEqual([str(p) for p in found], [new])

    def test_subagent_transcripts(self):
        main = self.transcript("-w-app", "s1", "/w/app")
        self.assertEqual(projects.subagent_transcripts(main), [])
        old = self.transcript("-w-app/s1/subagents", "agent-a", "/w/app", mtime=1000)
        new = self.transcript("-w-app/s1/subagents", "agent-b", "/w/app", mtime=3000)
        self.transcript("-w-app/s2/subagents", "agent-c", "/w/app")
        with open(os.path.join(os.path.dirname(old), "agent-a.meta.json"), "w") as f:
            f.write("{}")
        self.assertEqual([str(p) for p in projects.subagent_transcripts(main)], [new, old])
        self.assertEqual([str(p) for p in projects.subagent_transcripts(main, since=2000)], [new])

    def test_project_path_is_the_cwd_the_folder_is_named_after(self):
        # Started in a scratch directory, then moved: the folder follows the
        # move, and so does the project.
        path = self.transcript("-Users-me-app", "s1", "/tmp/scratch", "/Users/me/app")
        self.assertEqual(projects.project_path(path), "/Users/me/app")

    def test_project_path_falls_back_to_the_first_cwd(self):
        path = self.transcript("-elsewhere", "s1", "/Users/me/app", "/Users/me/app/sub")
        self.assertEqual(projects.project_path(path), "/Users/me/app")

    def test_project_path_without_cwd(self):
        path = self.transcript("-Users-me-app", "s1")
        self.assertEqual(projects.project_path(path), "")

    def test_project_name_keeps_dashes(self):
        path = self.transcript("-Users-me-dev-claude-tui", "s1", "/Users/me/dev/claude-tui")
        self.assertEqual(projects.project_name(path), "claude-tui")

    def test_project_name_without_cwd_drops_the_home_part(self):
        with patch.object(projects.Path, "home", return_value=projects.Path("/Users/me")):
            path = self.transcript("-Users-me-dev-claude-tui", "s1")
            self.assertEqual(projects.project_name(path), "dev-claude-tui")

    def test_subdirectories_are_included_but_siblings_are_not(self):
        own = self.transcript("-w-app", "own", "/w/app", mtime=3000)
        sub = self.transcript("-w-app-pkg", "sub", "/w/app/pkg", mtime=2000)
        # A sibling directory whose folder name starts the same way.
        self.transcript("-w-app-v2", "sibling", "/w/app-v2", mtime=1000)
        self.transcript("-w", "parent", "/w", mtime=4000)
        found = projects.session_transcripts("/w/app", root=self.root, subdirectories=True)
        self.assertEqual([str(p) for p in found], [own, sub])
        only = projects.session_transcripts("/w/app", root=self.root)
        self.assertEqual([str(p) for p in only], [own])

    def test_display_path(self):
        with patch.object(projects.Path, "home", return_value=projects.Path("/Users/me")):
            self.assertEqual(projects.display_path("/Users/me/dev/x"), "~/dev/x")
            self.assertEqual(projects.display_path("/Users/me"), "~")
            self.assertEqual(projects.display_path("/Users/mexico"), "/Users/mexico")

    def test_project_filter_matches_the_way_folders_are_named(self):
        folder = "-Users-me-my-app-v2"
        self.assertTrue(projects.matches_project("my app.v2", folder))
        self.assertTrue(projects.matches_project("MY-APP", folder))
        self.assertFalse(projects.matches_project("other", folder))


class TestSessionUsage(unittest.TestCase):
    """Main chat against subagents: tokens, cost, and what is counted once."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()

    def tearDown(self):
        self._tmp.cleanup()

    def write(self, path, *lines):
        path = os.path.join(self._tmp.name, path)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as f:
            for line in lines:
                f.write(json.dumps(line) + "\n")
        return path

    @staticmethod
    def response(msg_id, output, session="s1", model="claude-opus-4-6",
                 at="2026-12-21T10:00:00Z", **usage):
        return {"type": "assistant", "sessionId": session, "timestamp": at,
                "message": {"id": msg_id, "model": model,
                            "usage": {"output_tokens": output, **usage}}}

    def test_two_groups_each_response_at_its_own_models_price(self):
        main = self.write(
            "s1.jsonl",
            {"type": "user", "message": {"content": "hi"}},
            self.response("m1", 1_000_000, cache_read_input_tokens=1_000_000),
            self.response("m1", 1_000_000, cache_read_input_tokens=1_000_000),  # its second block
            self.response("m2", 1_000_000, model="claude-haiku-4-5"),
            self.response("m3", 0, model="<synthetic>"))
        agent = self.write(
            "s1/subagents/agent-a.jsonl",
            self.response("a1", 1_000_000, model="claude-sonnet-4-6",
                          cache_creation_input_tokens=1_000_000,
                          cache_creation={"ephemeral_1h_input_tokens": 1_000_000}))
        usage = session_usage(main, [agent])
        self.assertEqual(usage["main"]["responses"], 2)
        self.assertEqual(usage["main"]["tokens"]["output"], 2_000_000)
        self.assertEqual(usage["main"]["tokens"]["cache_read"], 1_000_000)
        self.assertAlmostEqual(usage["main"]["cost"]["output"], 25.0 + 5.0)
        self.assertAlmostEqual(usage["main"]["cost"]["total"], 25.0 + 5.0 + 0.5)
        self.assertEqual(usage["subagents"]["transcripts"], ["agent-a"])
        self.assertEqual(usage["subagents"]["tokens"]["cache_creation_1h"], 1_000_000)
        self.assertAlmostEqual(usage["subagents"]["cost"]["total"], 15.0 + 6.0)

    def test_same_response_in_two_subagent_files_counts_once(self):
        main = self.write("s1.jsonl", self.response("m1", 10))
        agents = [self.write("s1/subagents/agent-a.jsonl",
                             self.response("a1", 100), self.response("a2", 200)),
                  self.write("s1/subagents/agent-b.jsonl",
                             self.response("a1", 100), self.response("b1", 400))]
        usage = session_usage(main, agents)
        self.assertEqual(usage["subagents"]["responses"], 3)
        self.assertEqual(usage["subagents"]["tokens"]["output"], 700)
        self.assertEqual(usage["subagents"]["transcripts"], ["agent-a", "agent-b"])
        self.assertEqual(session_usage(main, agents[::-1]), usage)  # in either order
        self.assertEqual(usage["main"]["tokens"]["output"], 10)

    def test_since_counts_later_responses_only(self):
        main = self.write("s1.jsonl",
                          self.response("m1", 1, at="2026-12-20T22:59:59Z"),
                          self.response("m2", 2, at="2026-12-20T23:00:00Z"),
                          self.response("m3", 4, at=None))
        agent = self.write("s1/subagents/agent-a.jsonl",
                           self.response("a1", 8, at="2026-12-20T22:00:00Z"),
                           self.response("a2", 16, at="2026-12-21T08:00:00Z"))
        usage = session_usage(main, [agent], datetime.fromisoformat("2026-12-21T01:00+02:00"))
        self.assertEqual(usage["main"]["tokens"]["output"], 2)
        self.assertEqual(usage["subagents"]["tokens"]["output"], 16)
        everything = session_usage(main, [agent])
        self.assertEqual(everything["main"]["tokens"]["output"], 7)

    def test_copied_subagent_counts_for_the_session_that_ran_it(self):
        lines = [self.response("a1", 100, session="s1")]
        first = self.write("s1.jsonl", self.response("m1", 1))
        ran = self.write("s1/subagents/agent-a.jsonl", *lines)
        fork = self.write("s2.jsonl", self.response("m2", 2, session="s2"))
        copy = self.write("s2/subagents/agent-a.jsonl", *lines,
                          self.response("a2", 50, session="s2"))
        # The fork is read first, as the newest session is in a summary.
        counter = ResponseCounter()
        forked = session_usage(fork, [copy], counter=counter)
        original = session_usage(first, [ran], counter=counter)
        self.assertEqual(forked["subagents"]["tokens"]["output"], 50)
        self.assertEqual(original["subagents"]["tokens"]["output"], 100)
        total = total_usage([forked["subagents"], original["subagents"]])
        self.assertEqual(total["tokens"]["output"], 150)
        self.assertEqual(total["transcripts"], ["agent-a"])  # one subagent, two files

        # With the first session's transcript gone, the copy is all there is.
        os.remove(first)
        alone = session_usage(fork, [copy])
        self.assertEqual(alone["subagents"]["tokens"]["output"], 150)

    def test_shared_counter_counts_a_response_in_two_sessions_once(self):
        one = self.write("s1.jsonl", self.response("m1", 10))
        two = self.write("s2.jsonl", self.response("m1", 10), self.response("m2", 20))
        counter = ResponseCounter()
        groups = [session_usage(path, counter=counter)["main"] for path in (two, one)]
        self.assertEqual(total_usage(groups)["tokens"]["output"], 30)
        self.assertEqual(total_usage(groups)["responses"], 2)

    def test_cache_ttl_known_only_in_the_second_session(self):
        # The tokens were counted as 5-minute writes already: the second
        # session adds what 1-hour writes cost on top.
        one = self.write("s1.jsonl", self.response("m1", 0, cache_creation_input_tokens=1_000_000))
        two = self.write("s2.jsonl", self.response(
            "m1", 0, cache_creation_input_tokens=1_000_000,
            cache_creation={"ephemeral_1h_input_tokens": 1_000_000}))
        for order in ((one, two), (two, one)):
            counter = ResponseCounter()
            total = total_usage(session_usage(path, counter=counter)["main"] for path in order)
            self.assertEqual(total["tokens"]["cache_creation"], 1_000_000)
            self.assertEqual(total["tokens"]["cache_creation_1h"], 1_000_000)
            self.assertAlmostEqual(total["cost"]["cache_write"], 10.0)
            self.assertAlmostEqual(total["cost"]["total"], 10.0)

    def test_missing_transcript(self):
        usage = session_usage(os.path.join(self._tmp.name, "gone.jsonl"))
        self.assertEqual(usage["main"], total_usage([]))


if __name__ == "__main__":
    unittest.main()
