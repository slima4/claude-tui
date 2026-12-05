#!/usr/bin/env python3
"""Comprehensive tests for statusline SRP modules."""

import io
import json
import os
import re
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from unittest import mock

# Resolve auto-compact windows from Claude Code's defaults, not from whatever
# this machine's own Claude Code settings or environment happen to say.
_ISOLATED_CONFIG = tempfile.TemporaryDirectory(prefix="claudetui-test-")
os.environ["CLAUDE_CONFIG_DIR"] = _ISOLATED_CONFIG.name
os.environ.pop("CLAUDE_CODE_AUTO_COMPACT_WINDOW", None)
os.environ.pop("CLAUDE_AUTOCOMPACT_PCT_OVERRIDE", None)

import statusline
from statusline_core import api_clients, calculations, git_info, render, transcript
import claude_tui_core.network as core_network

# Nor from this machine's usage cache (the model-scoped bars read it).
core_network.USAGE_CACHE_PATH = os.path.join(_ISOLATED_CONFIG.name, "usage-cache.json")
from statusline_core.constants import DEFAULT_CONTEXT_LIMIT


def _write_jsonl(path, rows):
    with open(path, "w") as f:
        for row in rows:
            f.write(json.dumps(row) + "\n")


class TestTranscriptParsing(unittest.TestCase):
    def test_parse_input_data(self):
        data = {
            "model": {"display_name": "Sonnet", "id": "claude-sonnet-4-6"},
            "workspace": {"current_dir": "/tmp/project"},
            "transcript_path": "/tmp/t.jsonl",
            "session_id": "abcdef123456",
            "context_window": {
                "total_input_tokens": 425_000,
                "context_window_size": 1_000_000,
                "used_percentage": 42.5,
            },
            "cost": {"total_cost_usd": 1.23, "total_duration_ms": 125000},
            "rate_limits": {
                "five_hour": {"used_percentage": 25, "resets_at": 4102444800},
                "seven_day": {"used_percentage": 75, "resets_at": 4102444800},
            },
        }
        parsed = transcript.parse_input_data(data)
        self.assertEqual(parsed["model"], "Sonnet")
        self.assertEqual(parsed["cwd"], "project")
        self.assertEqual(parsed["session_id"], "abcdef12")
        self.assertEqual(parsed["context_tokens"], 425_000)
        self.assertEqual(parsed["context_limit"], 1_000_000)
        self.assertEqual(parsed["model_context_limit"], 1_000_000)
        self.assertEqual(parsed["used_percentage"], 42.5)
        self.assertEqual(parsed["cost_usd"], 1.23)
        self.assertEqual(parsed["duration_ms"], 125000)
        self.assertEqual(parsed["usage"]["five_hour"]["utilization"], 25)
        self.assertTrue(parsed["usage"]["five_hour"]["resets_at"])

    def test_parse_input_data_defaults_when_fields_absent(self):
        # No context_window_size and no resolvable model id -> flat default.
        parsed = transcript.parse_input_data({"model": {"display_name": "Unknown"}})
        self.assertEqual(parsed["context_tokens"], 0)
        self.assertEqual(parsed["context_limit"], DEFAULT_CONTEXT_LIMIT)
        self.assertIsNone(parsed["used_percentage"])
        self.assertEqual(parsed["cost_usd"], 0.0)
        self.assertEqual(parsed["duration_ms"], 0)
        self.assertIsNone(parsed["usage"])

    def test_parse_input_data_tolerates_null_sections(self):
        # A key that is present but null must read the same as an absent one.
        parsed = transcript.parse_input_data({
            "model": None, "workspace": None, "context_window": None, "cost": None,
            "rate_limits": None, "session_id": None, "transcript_path": None,
        })
        self.assertEqual(parsed["cwd"], "")
        self.assertEqual(parsed["session_id"], "")
        self.assertEqual(parsed["transcript_path"], "")
        self.assertEqual(parsed["context_limit"], DEFAULT_CONTEXT_LIMIT)
        self.assertIsNone(parsed["usage"])

    def test_parse_input_data_context_limit_falls_back_to_model(self):
        # When Claude Code omits context_window_size, resolve the window from the
        # model id so 1M models don't collapse to the 200k default (issue #12).
        parsed = transcript.parse_input_data(
            {"model": {"display_name": "Claude Fable 5", "id": "claude-fable-5"}}
        )
        self.assertEqual(parsed["model_context_limit"], 1_000_000)
        # ...and the bar measures against the 400K the session compacts in.
        self.assertEqual(parsed["context_limit"], 400_000)

    def _window(self, model_id, tokens, pct, size=1_000_000):
        return transcript.parse_input_data({
            "model": {"id": model_id},
            "context_window": {
                "total_input_tokens": tokens,
                "context_window_size": size,
                "used_percentage": pct,
            },
        })["context_limit"]

    def test_window_is_the_auto_compact_window_not_the_model_window(self):
        # Shape of a real Fable 5.2 payload: a 1M model reporting 58% at 232.6k
        # tokens, because Claude Code counts against its 400K auto-compact window.
        self.assertEqual(self._window("claude-fable-5-2", 232_636, 58), 400_000)
        self.assertEqual(self._window("claude-opus-5-5", 120_000, 30), 400_000)

    def test_window_follows_the_percentage_when_session_is_on_full_window(self):
        # `/autocompact 1M`, or a Claude Code that still counts against the
        # model's window: the percentage only fits 1M.
        self.assertEqual(self._window("claude-fable-5-2", 232_636, 23), 1_000_000)
        # A session past the default window can only be on a larger one.
        self.assertEqual(self._window("claude-fable-5-2", 613_000, 61), 1_000_000)

    def test_window_is_estimated_for_a_custom_size(self):
        # e.g. `claude --autocompact 500k`: fits neither 400K nor 1M.
        self.assertEqual(self._window("claude-fable-5-2", 250_000, 50), 500_000)

    def test_window_keeps_the_default_when_percentage_says_nothing(self):
        self.assertEqual(self._window("claude-fable-5-2", 0, None), 400_000)
        self.assertEqual(self._window("claude-fable-5-2", 3_000, 1), 400_000)
        # Too small a percentage to estimate a size from.
        self.assertEqual(self._window("claude-fable-5-2", 9_000, 3), 400_000)

    def test_window_survives_a_full_or_malformed_percentage(self):
        # One large turn past the window just before compaction: still 400K.
        self.assertEqual(self._window("claude-fable-5-2", 420_000, 100), 400_000)
        # A full bar on the model's own window is still that window.
        self.assertEqual(self._window("claude-fable-5-2", 990_000, 99), 1_000_000)
        self.assertEqual(self._window("claude-fable-5-2", 1_000_000, 100), 1_000_000)
        # Not a number: nothing to learn from it.
        self.assertEqual(self._window("claude-fable-5-2", 232_636, "58"), 400_000)
        self.assertEqual(self._window("claude-fable-5-2", 232_636, True), 400_000)

    def test_window_of_a_200k_model_is_its_context_window(self):
        self.assertEqual(self._window("claude-haiku-4-5", 50_000, 25, size=200_000), 200_000)

    def test_parse_transcript_metrics_and_tools(self):
        with tempfile.TemporaryDirectory() as td:
            p = os.path.join(td, "t.jsonl")
            rows = [
                {
                    "type": "user",
                    "timestamp": "2026-04-07T00:00:00Z",
                    "message": {"content": [{"type": "text", "text": "hi"}]},
                },
                {
                    "type": "assistant",
                    "message": {
                        "usage": {
                            "input_tokens": 100,
                            "cache_creation_input_tokens": 10,
                            "cache_read_input_tokens": 40,
                            "output_tokens": 20,
                        },
                        "content": [
                            {"type": "thinking", "text": "..."},
                            {
                                "type": "tool_use",
                                "name": "Edit",
                                "input": {"path": "/tmp/a.py"},
                            },
                            {
                                "type": "tool_use",
                                "id": "task_1",
                                "name": "Task",
                                "input": {},
                            },
                        ],
                    },
                },
                {
                    "type": "user",
                    "message": {"content": [{"type": "tool_result", "is_error": True}]},
                },
                {"type": "system", "subtype": "compact_boundary"},
            ]
            _write_jsonl(p, rows)
            m = transcript.parse_transcript(p, context_limit=200_000)
            self.assertEqual(m["turn_count"], 1)
            self.assertEqual(m["tool_calls"], 2)
            self.assertEqual(m["tool_errors"], 1)
            self.assertEqual(m["compact_count"], 1)
            self.assertEqual(m["thinking_count"], 1)
            self.assertIn("/tmp/a.py", m["files_touched"])
            self.assertEqual(m["subagent_count"], 1)

    def test_response_split_over_lines_is_counted_once(self):
        def line(msg_id, kind, output=10):
            return {"type": "assistant", "message": {
                "id": msg_id, "content": [{"type": kind}],
                "usage": {"input_tokens": 1, "cache_read_input_tokens": 1000, "output_tokens": output}}}
        with tempfile.TemporaryDirectory() as td:
            p = os.path.join(td, "t.jsonl")
            _write_jsonl(p, [
                {"type": "user", "message": {"content": [{"type": "text", "text": "hi"}]}},
                line("msg_1", "thinking"), line("msg_1", "thinking"), line("msg_1", "text"),
                line("msg_2", "text", output=20),
                {"type": "assistant", "message": {"id": "msg_3", "content": [{"type": "text"}],
                 "usage": {"input_tokens": 0, "cache_read_input_tokens": 0, "output_tokens": 0}}},
            ])
            m = transcript.parse_transcript(p, context_limit=400_000)
        self.assertEqual(m["thinking_count"], 1)
        self.assertEqual(m["context_history"], [10, 20])
        self.assertEqual(m["cache_read_tokens_total"], 2000)
        # The zero-usage synthetic line is not a context snapshot.
        self.assertEqual(m["context_per_turn"], [(1, 1021)])

    def test_scoped_limits_share_the_weekly_line(self):
        limit = {"kind": "weekly_scoped", "percent": 92, "resets_at": "2099-01-01T00:00:00Z",
                 "scope": {"model": {"id": "claude-fable-5-2", "display_name": "Fable"}}}
        usage = {"seven_day": {"utilization": 48, "resets_at": "2099-01-01T00:00:00Z"}, "limits": [limit]}
        ds = mock.Mock(usage=usage, bar_length=20, width=None, widget_column=9, metrics={"recent_tools": [], "current_turn_file_edits": {}})
        plain = re.sub(r"\x1b\[[0-9;]*m", "", render.build_line3_parts(ds)[0])
        self.assertIn("W 48%", plain)
        self.assertIn("F 92%", plain)
        self.assertIn("Fable", plain)
        # A config saved before the scoped bars existed that hides the weekly
        # bar hides them too; an explicit entry wins.
        def visible_with(custom):
            def get_setting(*keys, default=None):
                node = {"custom": custom}
                for key in keys:
                    if not isinstance(node, dict) or key not in node:
                        return default
                    node = node[key]
                return node
            with mock.patch.object(render, "get_setting", get_setting), \
                    mock.patch.object(render, "is_visible",
                                      lambda line, comp: get_setting("custom", line, comp, default=True)):
                return render._scoped_visible()
        self.assertTrue(visible_with({}))
        self.assertFalse(visible_with({"line3": {"usage_weekly": False}}))
        self.assertTrue(visible_with({"line3": {"usage_weekly": False, "usage_scoped": True}}))
        self.assertFalse(visible_with({"line3": {"usage_scoped": False}}))

    def _plan_ds(self, width):
        from statusline_core.display_state import DisplayState
        reset = "2099-01-01T00:00:00Z"
        usage = {
            "five_hour": {"utilization": 34, "resets_at": reset},
            "seven_day": {"utilization": 71, "resets_at": reset},
            "limits": [{"kind": "weekly_scoped", "group": "weekly", "percent": 88, "resets_at": reset,
                        "scope": {"model": {"display_name": "Fable"}}}],
        }
        return DisplayState(model="Fable 5.2", bar="C 42%", tokens_str="168.0k", limit_str="400.0k",
                            usage=usage, bar_length=16, width=width,
                            metrics={"recent_tools": [], "current_turn_file_edits": {}})

    def _visible(self, text):
        return re.sub(r"\x1b\[[0-9;]*m", "", text)

    def test_compact_line_fits_its_width(self):
        with mock.patch.object(render, "is_visible", lambda line, comp: True), \
                mock.patch.object(render, "_scoped_visible", lambda: True):
            wide = self._visible(render.build_compact_line(self._plan_ds(None)))
            self.assertIn("S 34%", wide)
            self.assertIn("Fable weekly", wide)
            for width in (180, 140, 110, 90, 60):
                line = self._visible(render.build_compact_line(self._plan_ds(width)))
                self.assertLessEqual(1 + len(line), width, (width, line))
            line_at = lambda width: self._visible(render.build_compact_line(self._plan_ds(width)))
            bars = lambda line: [label for label in ("S 34%", "W 71%", "F 88%") if label in line]
            # Short of room the plan bars shrink first, all still named ...
            full = 1 + len(wide)
            shrunk = line_at(full - 1)
            self.assertEqual(bars(shrunk), ["S 34%", "W 71%", "F 88%"])
            self.assertIn("Fable weekly", shrunk)
            self.assertLess(len(shrunk), len(wide))
            # ... then the scoped limit loses its name ...
            unnamed = line_at(1 + len(shrunk) - 1)
            self.assertEqual(bars(unnamed), ["S 34%", "W 71%", "F 88%"])
            self.assertNotIn("Fable weekly", unnamed)
            # ... then the bars furthest from their limits go: S, then W.
            self.assertEqual(bars(line_at(1 + len(unnamed) - 1)), ["W 71%", "F 88%"])
            self.assertEqual(bars(line_at(80)), ["F 88%"])

    def test_weekly_and_scoped_split_when_narrow(self):
        with mock.patch.object(render, "is_visible", lambda line, comp: True), \
                mock.patch.object(render, "_scoped_visible", lambda: True):
            one = render.build_line3_parts(self._plan_ds(150))
            two = render.build_line3_parts(self._plan_ds(60))
        self.assertIn("F 88%", self._visible(one[0]))
        self.assertIn("W 71%", self._visible(two[0]))
        self.assertNotIn("F 88%", self._visible(two[0]))
        self.assertIn("F 88%", self._visible(two[1]))

    def test_full_mode_drops_whole_parts_beside_the_widget(self):
        import contextlib, io
        from statusline_core import output
        widget = lambda frame, ratio: ["1234567"] * 3
        out = io.StringIO()
        with mock.patch.object(output, "load_widget", lambda *a: widget), contextlib.redirect_stdout(out):
            output.render_full(["A" * 30, "B" * 30], ["C" * 10], [], 0.4, {"tool_calls": 0}, 70, "")
        line1 = self._visible(out.getvalue().splitlines()[0])
        # 8 widget columns + " " + 30 + " ⋮ " + 30 = 72 > 70: B goes whole.
        self.assertEqual(line1, " 1234567 " + "A" * 30)

    def test_plan_fitting_review_cases(self):
        # A width at or under zero still fits (statusline clamps to 1).
        with mock.patch.object(render, "is_visible", lambda line, comp: True), \
                mock.patch.object(render, "_scoped_visible", lambda: True):
            self.assertLessEqual(len(self._visible(render.build_compact_line(self._plan_ds(1)))), 0)
            # Visibility is read once: a setting flipping mid-build can't
            # leave the variants with different bars.
            calls = iter([True, False, False])
            with mock.patch.object(render, "_scoped_visible", lambda: next(calls)):
                render.build_compact_line(self._plan_ds(60))
            # Without a widget the split leaves no extra indent and only
            # triggers when the row is wider than the whole width.
            ds = self._plan_ds(60)
            ds.widget_column = 0
            rows = render.build_line3_parts(ds)
            self.assertIn("W 71%", self._visible(rows[0]))
            self.assertFalse(self._visible(rows[1]).startswith(" "))
            # A row too wide even on its own is shortened, not cut mid-name.
            ds = self._plan_ds(45)
            for row in render.build_line3_parts(ds)[:2]:
                self.assertLessEqual(ds.widget_column + len(self._visible(row)), 45, row)

    def test_display_width_counts_wide_characters(self):
        from claude_tui_components.utils import display_width, truncate
        self.assertEqual(display_width("\x1b[93m⚡\x1b[0m1.0k"), 6)
        self.assertEqual(display_width("⏱ 1h"), 5)
        self.assertEqual(display_width(truncate("⚡⚡⚡", 3)), 2)

    def test_compaction_tick_follows_the_percentage_override(self):
        with mock.patch.dict(os.environ, {"CLAUDE_AUTOCOMPACT_PCT_OVERRIDE": "50"}):
            self.assertEqual(calculations.calculate_context_metrics(100_000, 400_000)["compact_ratio"], 0.5)
        with mock.patch.dict(os.environ):
            os.environ.pop("CLAUDE_AUTOCOMPACT_PCT_OVERRIDE", None)
            self.assertAlmostEqual(calculations.calculate_context_metrics(100_000, 400_000)["compact_ratio"], 0.9175)

    def test_compaction_prediction_and_efficiency(self):
        metrics = {
            "context_per_turn": [(1, 1000), (2, 1300), (3, 1700)],
            "context_at_last_compact": 900,
            "total_context_built": 10000,
            "tokens_wasted": 1000,
        }
        pred = calculations.calculate_compaction_prediction(
            1700, 200_000, 3, metrics, ratio=0.2
        )
        self.assertIn("ETA", pred)
        with mock.patch("statusline_core.calculations.is_visible", return_value=True):
            eff = calculations.calculate_efficiency(metrics, 2000)
        self.assertIn("eff", eff)

    def test_finished_segments_are_measured_against_their_own_window(self):
        def response(tokens):
            return {"type": "assistant", "message": {"usage": {
                "input_tokens": 0, "cache_read_input_tokens": tokens,
                "cache_creation_input_tokens": 0, "output_tokens": 0}, "content": []}}
        compaction = {"type": "system", "subtype": "compact_boundary"}
        rows = [
            response(640_000), compaction,   # ran well past 400K: on the model's 1M
            response(50_000), response(367_000), compaction,   # an ordinary 400K segment
            response(60_000),
        ]
        with tempfile.TemporaryDirectory() as td:
            p = os.path.join(td, "t.jsonl")
            _write_jsonl(p, rows)
            m = transcript.parse_transcript(p, context_limit=400_000, model_context_limit=1_000_000)
            self.assertEqual(m["compact_count"], 2)
            self.assertEqual(m["total_context_built"], 1_000_000 + 400_000)
            # headroom of each segment; the rebuilt context is all cache read here
            self.assertEqual(m["tokens_wasted"], (1_000_000 - 640_000) + (400_000 - 367_000))
            # Without the model's window there is nothing to widen to.
            flat = transcript.parse_transcript(p, context_limit=400_000)
            self.assertEqual(flat["total_context_built"], 800_000)

    def test_parse_input_data_reports_expected_and_live_windows(self):
        # The percentage says this session is on the full window; segments that
        # already ended are still expected to have compacted at the default.
        parsed = transcript.parse_input_data({
            "model": {"id": "claude-fable-5-2"},
            "context_window": {"total_input_tokens": 613_000, "context_window_size": 1_000_000,
                               "used_percentage": 61},
        })
        self.assertEqual(parsed["context_limit"], 1_000_000)
        self.assertEqual(parsed["auto_compact_window"], 400_000)
        self.assertEqual(parsed["model_context_limit"], 1_000_000)

    def test_context_metrics_ratio_is_tokens_over_window(self):
        # Tokens over the window is Claude Code's used_percentage without the
        # whole-number rounding, so it wins when both are present.
        m = calculations.calculate_context_metrics(232_636, 400_000, used_percentage=58)
        self.assertAlmostEqual(m["ratio"], 0.58159)
        m2 = calculations.calculate_context_metrics(50_000, 200_000)
        self.assertAlmostEqual(m2["ratio"], 0.25)
        # No token count yet: fall back to the reported percentage.
        m3 = calculations.calculate_context_metrics(0, 400_000, used_percentage=42.5)
        self.assertAlmostEqual(m3["ratio"], 0.425)
        self.assertEqual(calculations.calculate_context_metrics(0, 400_000)["ratio"], 0)

    def test_compaction_marker_sits_at_the_ceiling_of_the_window(self):
        # 400K window, fixed 33k buffer: Claude Code compacts at about 367K.
        m = calculations.calculate_context_metrics(232_636, 400_000)
        self.assertAlmostEqual(m["compact_ratio"], 367_000 / 400_000)


class TestFormattingAndRender(unittest.TestCase):
    def test_token_cost_duration_format(self):
        from claude_tui_components.utils import format_tokens
        self.assertEqual(format_tokens(1200), "1.2k")
        self.assertEqual(calculations.format_cost(0.001), "<$0.01")
        self.assertEqual(calculations.format_duration_ms(0), "0m")
        self.assertEqual(calculations.format_duration_ms(125000), "2m")
        self.assertEqual(calculations.format_duration_ms(3_660_000), "1h 01m")
        self.assertEqual(calculations.format_duration_ms(None), "0m")
        self.assertEqual(calculations.format_duration_ms(-125000), "0m")

    def test_cache_ratio_and_part(self):
        metrics = {"input_tokens_total": 100, "cache_read_tokens_total": 100}
        pct, color = calculations.calculate_cache_ratio(metrics)
        part = calculations.format_cache_part(pct, color)
        self.assertIn("cache", part)

    def test_progress_bar_and_sparkline(self):
        bar = render.build_progress_bar(0.5, length=10, threshold=0.8)
        self.assertIn("%", bar)
        sp = render.build_sparkline([10, 20, None, 5], width=8)
        self.assertTrue(len(sp) > 0)

    def test_wrap_and_terminal_width(self):
        lines = render.wrap_line_parts(
            ["a", "b", "c"],
            ["file.py"],
            max_width=6,
        )
        self.assertTrue(len(lines) >= 1)
        self.assertIsInstance(render.calculate_terminal_width(), int)

    def test_line_builders(self):
        metrics = {
            "compact_count": 1,
            "turn_count": 2,
            "files_touched": {"a.py"},
            "tool_errors": 0,
            "thinking_count": 1,
            "subagent_count": 1,
            "recent_tools": ["Edit a.py"],
            "current_turn_file_edits": {"a.py": 2},
        }
        from statusline_core.display_state import DisplayState
        ds = DisplayState(
            model="Sonnet",
            session_id="abcd1234",
            cwd="proj",
            bar="bar",
            tokens_str="1k",
            limit_str="200k",
            metrics=metrics,
            usage={"five_hour": {"utilization": 10, "resets_at": ""}},
            compact_prediction="ETA 10 turns",
            sparkline_part="spark",
            cost_str="$1.00",
            duration_str="10m",
            efficiency_part="90% eff",
            branch_part="main",
            cache_part="80% cache",
            cache_pct=80,
            cost_per_turn="~$0.50/turn",
            bar_length=20,
        )
        with mock.patch("statusline_core.render.is_visible", return_value=True):
            l1 = render.build_line1_parts(ds)
            l2 = render.build_line2_parts(ds)
            ds_l3 = DisplayState(
                metrics=metrics,
                usage={"seven_day": {"utilization": 50, "resets_at": ""}},
                bar_length=20,
            )
            l3 = render.build_line3_parts(ds_l3)
            compact = render.build_compact_line(ds)
        self.assertTrue(len(l1) > 0)
        self.assertTrue(len(l2) > 0)
        self.assertIsInstance(l3, list)
        self.assertTrue(isinstance(compact, str))


class TestApiClientFormatting(unittest.TestCase):
    def test_api_status_formatting(self):
        data = {
            "status": "none",
            "components": {"Claude Code API": "major_outage"},
            "incidents": [],
        }
        with mock.patch("claude_tui_core.formatting.get_setting", return_value=False):
            out = api_clients.format_api_status(data)
        self.assertIn("outage", out)

    def test_usage_bar_formatters(self):
        usage = {
            "five_hour": {"utilization": 25, "resets_at": "2099-01-01T00:00:00Z"},
            "seven_day": {"utilization": 75, "resets_at": "2099-01-02T00:00:00Z"},
        }
        s = api_clients.format_usage_session(usage)
        w = api_clients.format_usage_weekly(usage)
        self.assertIn("%", s)
        self.assertIn("W ", w)

    def test_usage_bar_skips_window_the_plan_does_not_have(self):
        # Weekly-only plans: the usage API sends `five_hour: null`, and the
        # stdin `rate_limits` simply omits the window. Neither may crash or
        # draw a phantom 0% session bar.
        weekly = {"utilization": 48, "resets_at": "2099-01-02T00:00:00Z"}
        for usage in (
            {"five_hour": None, "seven_day": weekly},
            {"seven_day": weekly},
            {"five_hour": {"utilization": None, "resets_at": None}, "seven_day": weekly},
        ):
            with self.subTest(usage=usage):
                self.assertEqual(api_clients.format_usage_session(usage), "")
                self.assertIn("W 48%", api_clients.format_usage_weekly(usage))

    def test_compact_line_omits_missing_session_window(self):
        parsed = transcript.parse_input_data({
            "model": {"display_name": "Fable 5.2", "id": "claude-fable-5-2"},
            "rate_limits": {"seven_day": {"used_percentage": 48, "resets_at": 4102444800}},
        })
        self.assertNotIn("five_hour", parsed["usage"])
        self.assertEqual(api_clients.format_usage_session(parsed["usage"]), "")
        self.assertIn("W 48%", api_clients.format_usage_weekly(parsed["usage"]))

    def test_fetch_short_circuit_when_disabled(self):
        with mock.patch("claude_tui_core.network.get_setting", return_value=False):
            self.assertIsNone(api_clients.fetch_usage())
            self.assertIsNone(api_clients.fetch_api_status())


class TestGitInfo(unittest.TestCase):
    def test_git_helpers_fail_closed(self):
        with mock.patch("subprocess.run", side_effect=RuntimeError("boom")):
            self.assertEqual(git_info.get_git_branch(), "")
            self.assertEqual(git_info.get_git_diff_stat(), "")


class TestEntrypointIntegration(unittest.TestCase):
    def _minimal_payload(self, transcript_path):
        return {
            "model": {"display_name": "Sonnet", "id": "claude-sonnet-4-6"},
            "workspace": {"current_dir": "/tmp/proj"},
            "transcript_path": transcript_path,
            "session_id": "abcdef123456",
            "context_window": {
                "total_input_tokens": 5000,
                "context_window_size": 200_000,
            },
            "cost": {"total_cost_usd": 0.5, "total_duration_ms": 60000},
        }

    def _write_min_transcript(self):
        td = tempfile.TemporaryDirectory()
        p = os.path.join(td.name, "session.jsonl")
        _write_jsonl(
            p,
            [
                {
                    "type": "user",
                    "timestamp": "2026-04-07T00:00:00Z",
                    "message": {"content": [{"type": "text", "text": "hi"}]},
                },
                {
                    "type": "assistant",
                    "message": {
                        "usage": {
                            "input_tokens": 100,
                            "cache_creation_input_tokens": 10,
                            "cache_read_input_tokens": 40,
                            "output_tokens": 20,
                        },
                        "content": [],
                    },
                },
            ],
        )
        return td, p

    def test_compact_line_shows_tokens_against_the_auto_compact_window(self):
        td, p = self._write_min_transcript()
        self.addCleanup(td.cleanup)
        payload = self._minimal_payload(p)
        payload["model"] = {"display_name": "Fable 5.2", "id": "claude-fable-5-2"}
        payload["context_window"] = {
            "total_input_tokens": 232_636,
            "context_window_size": 1_000_000,
            "used_percentage": 58,
        }
        payload["rate_limits"] = {"seven_day": {"used_percentage": 48, "resets_at": 4102444800}}
        out = io.StringIO()
        with mock.patch.object(sys, "argv", ["statusline.py", "--compact"]), mock.patch(
            "sys.stdin", io.StringIO(json.dumps(payload))
        ), mock.patch.dict(os.environ, {"COLUMNS": "200"}), redirect_stdout(out):
            statusline.main()
        line = re.sub(r"\033\[[0-9;]*m", "", out.getvalue())
        self.assertIn("C 58%", line)
        self.assertIn("232.6k/400.0k", line)
        self.assertNotIn("1.0M", line)
        self.assertIn("W 48%", line)
        self.assertNotIn("S ", line)

    def test_main_compact_mode_outputs_line(self):
        td, p = self._write_min_transcript()
        self.addCleanup(td.cleanup)
        payload = self._minimal_payload(p)
        out = io.StringIO()
        with mock.patch.object(sys, "argv", ["statusline.py", "--compact"]), mock.patch(
            "sys.stdin", io.StringIO(json.dumps(payload))
        ), mock.patch(
            "statusline.fetch_api_status", return_value=None
        ), mock.patch(
            "statusline.format_api_status", return_value=""
        ), redirect_stdout(
            out
        ):
            statusline.main()
        self.assertTrue(out.getvalue().strip())

    def test_main_full_mode_outputs_lines(self):
        td, p = self._write_min_transcript()
        self.addCleanup(td.cleanup)
        payload = self._minimal_payload(p)
        out = io.StringIO()
        with mock.patch.object(sys, "argv", ["statusline.py"]), mock.patch(
            "sys.stdin", io.StringIO(json.dumps(payload))
        ), mock.patch(
            "statusline.fetch_api_status", return_value=None
        ), mock.patch(
            "statusline.format_api_status", return_value=""
        ), mock.patch.dict(
            os.environ, {"STATUSLINE_WIDGET": "none"}, clear=False
        ), redirect_stdout(
            out
        ):
            statusline.main()
        self.assertTrue(len(out.getvalue().splitlines()) >= 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
