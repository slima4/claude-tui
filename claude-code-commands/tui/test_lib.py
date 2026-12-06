#!/usr/bin/env python3
"""Tests for lib.py parsing and formatting utilities."""

import os
import sys
import tempfile
import unittest
from unittest.mock import patch

# Resolve auto-compact windows from Claude Code's defaults, not from whatever
# this machine's own Claude Code settings or environment happen to say.
_ISOLATED_CONFIG = tempfile.TemporaryDirectory(prefix="claudetui-test-")
os.environ["CLAUDE_CONFIG_DIR"] = _ISOLATED_CONFIG.name
os.environ.pop("CLAUDE_CODE_AUTO_COMPACT_WINDOW", None)
os.environ.pop("CLAUDE_AUTOCOMPACT_PCT_OVERRIDE", None)

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from lib import (
    parse_transcript,
    format_tokens,
    format_duration,
    get_pricing,
    calc_cost,
    get_context_limit,
    find_transcript,
    has_text_content,
    calc_user_turn,
    calc_usage,
    is_compaction_event,
)


class TestFormatTokens(unittest.TestCase):
    """Tests for format_tokens function."""

    def test_small_number(self):
        self.assertEqual(format_tokens(0), "0")
        self.assertEqual(format_tokens(1), "1")
        self.assertEqual(format_tokens(999), "999")

    def test_thousands(self):
        self.assertEqual(format_tokens(1000), "1.0k")
        self.assertEqual(format_tokens(15000), "15.0k")
        self.assertEqual(format_tokens(999999), "1000.0k")

    def test_millions(self):
        self.assertEqual(format_tokens(1_000_000), "1.0M")
        self.assertEqual(format_tokens(2_500_000), "2.5M")
        self.assertEqual(format_tokens(10_000_000), "10.0M")


class TestFormatDuration(unittest.TestCase):
    """Tests for format_duration function."""

    def test_none_input(self):
        self.assertEqual(format_duration(None), "unknown")

    def test_valid_duration(self):
        result = format_duration("2024-01-01T10:00:00Z", "2024-01-01T10:30:00Z")
        self.assertEqual(result, "30m")

    def test_hours_duration(self):
        result = format_duration("2024-01-01T10:00:00Z", "2024-01-01T12:00:00Z")
        self.assertEqual(result, "2h 0m")

    def test_invalid_format(self):
        self.assertEqual(format_duration("not-a-timestamp"), "unknown")

    def test_end_to_now(self):
        result = format_duration("2024-01-01T10:00:00Z")
        self.assertIn("m", result)


class TestGetPricing(unittest.TestCase):
    """Tests for get_pricing function."""

    def test_sonnet_4_6(self):
        pricing = get_pricing("claude-sonnet-4-6-20250529")
        self.assertEqual(pricing["input"], 3.0)
        self.assertEqual(pricing["output"], 15.0)

    def test_opus_4(self):
        pricing = get_pricing("claude-opus-4-6-20250529")
        self.assertEqual(pricing["input"], 5.0)
        self.assertEqual(pricing["output"], 25.0)

    def test_fable_5_2_is_not_priced_as_fable_5(self):
        pricing = get_pricing("claude-fable-5-2")
        self.assertEqual(pricing["input"], 8.0)
        self.assertEqual(pricing["output"], 40.0)
        self.assertEqual(get_pricing("claude-fable-5")["input"], 10.0)

    def test_haiku(self):
        pricing = get_pricing("claude-haiku-4-5")
        self.assertEqual(pricing["input"], 1.0)
        self.assertEqual(pricing["output"], 5.0)

    def test_unknown_model(self):
        pricing = get_pricing("unknown-model")
        self.assertEqual(pricing["input"], 3.0)
        self.assertEqual(pricing["output"], 15.0)


class TestCalcCost(unittest.TestCase):
    """Tests for calc_cost function."""

    def test_basic_calculation(self):
        tokens = {"input": 1000, "cache_read": 0, "cache_creation": 0, "output": 500}
        pricing = {
            "input": 3.0,
            "cache_read": 0.30,
            "cache_write": 3.75,
            "output": 15.0,
        }
        cost = calc_cost(tokens, pricing)
        self.assertAlmostEqual(cost["input"], 0.003)
        self.assertAlmostEqual(cost["output"], 0.0075)
        self.assertAlmostEqual(cost["total"], 0.0105)

    def test_with_cache(self):
        tokens = {
            "input": 1000,
            "cache_read": 2000,
            "cache_creation": 500,
            "output": 500,
        }
        pricing = {
            "input": 3.0,
            "cache_read": 0.30,
            "cache_write": 3.75,
            "output": 15.0,
        }
        cost = calc_cost(tokens, pricing)
        self.assertEqual(cost["cache_read"], 0.0006)
        self.assertEqual(cost["cache_write"], 0.001875)


class TestGetContextLimit(unittest.TestCase):
    """Tests for get_context_limit function."""

    def test_opus_4(self):
        limit = get_context_limit("claude-opus-4-6-20250529")
        self.assertEqual(limit, 1_000_000)

    def test_default(self):
        limit = get_context_limit("claude-sonnet-4-6")
        self.assertEqual(limit, 200_000)

    def test_unknown(self):
        limit = get_context_limit("unknown-model")
        self.assertEqual(limit, 200_000)


class TestHasTextContent(unittest.TestCase):
    """Tests for has_text_content function."""

    def test_list_with_text(self):
        content = [{"type": "text", "text": "hello"}]
        self.assertTrue(has_text_content(content))

    def test_list_without_text(self):
        content = [{"type": "tool_use", "name": "Read"}]
        self.assertFalse(has_text_content(content))

    def test_string_with_text(self):
        self.assertTrue(has_text_content("hello world"))

    def test_empty_string(self):
        self.assertFalse(has_text_content(""))

    def test_none(self):
        self.assertFalse(has_text_content(None))


class TestCalcUserTurn(unittest.TestCase):
    """Tests for calc_user_turn function."""

    def test_user_turn_with_text(self):
        obj = {"type": "user", "message": {"content": "hello"}}
        result = calc_user_turn(obj)
        self.assertTrue(result["is_user_turn"])

    def test_user_turn_without_text(self):
        obj = {"type": "user", "message": {"content": ""}}
        result = calc_user_turn(obj)
        self.assertFalse(result["is_user_turn"])

    def test_assistant_turn(self):
        obj = {"type": "assistant", "message": {"content": "response"}}
        result = calc_user_turn(obj)
        self.assertFalse(result["is_user_turn"])

    def test_meta_turn(self):
        obj = {"type": "user", "isMeta": True, "message": {"content": "meta"}}
        result = calc_user_turn(obj)
        self.assertFalse(result["is_user_turn"])


class TestCalcUsage(unittest.TestCase):
    """Tests for calc_usage function."""

    def test_with_usage(self):
        usage = {
            "input_tokens": 1000,
            "cache_read_input_tokens": 500,
            "cache_creation_input_tokens": 200,
            "output_tokens": 300,
        }
        result = calc_usage(usage)
        self.assertIsNotNone(result)
        self.assertEqual(result["input"], 1000)
        self.assertEqual(result["total"], 2000)

    def test_empty_usage(self):
        self.assertIsNone(calc_usage({}))
        self.assertIsNone(calc_usage(None))


class TestIsCompactionEvent(unittest.TestCase):
    """Tests for is_compaction_event function."""

    def test_summary_event(self):
        obj = {"type": "summary", "text": "session summary"}
        self.assertTrue(is_compaction_event(obj))

    def test_compact_boundary(self):
        obj = {"type": "system", "subtype": "compact_boundary"}
        self.assertTrue(is_compaction_event(obj))

    def test_regular_message(self):
        obj = {"type": "user", "message": {"content": "hello"}}
        self.assertFalse(is_compaction_event(obj))


class TestParseTranscript(unittest.TestCase):
    """Tests for parse_transcript function."""

    def test_empty_file(self):
        with tempfile.NamedTemporaryFile(mode="w", suffix=".jsonl", delete=False) as f:
            f.write("")
            f.flush()
            path = f.name

        try:
            result = parse_transcript(path)
            self.assertEqual(result["turns"], 0)
            self.assertEqual(result["responses"], 0)
        finally:
            os.unlink(path)

    def test_invalid_json(self):
        with tempfile.NamedTemporaryFile(mode="w", suffix=".jsonl", delete=False) as f:
            f.write("not valid json\n")
            f.flush()
            path = f.name

        try:
            result = parse_transcript(path)
            self.assertEqual(result["turns"], 0)
        finally:
            os.unlink(path)

    def test_valid_jsonl(self):
        with tempfile.NamedTemporaryFile(mode="w", suffix=".jsonl", delete=False) as f:
            f.write(
                '{"type": "user", "timestamp": "2024-01-01T10:00:00Z", "message": {"content": "hello"}}\n'
            )
            f.write(
                '{"type": "assistant", "timestamp": "2024-01-01T10:00:01Z", "message": {"model": "claude-sonnet-4-6", "content": [], "usage": {"input_tokens": 100, "output_tokens": 50}}}\n'
            )
            f.flush()
            path = f.name

        try:
            result = parse_transcript(path)
            self.assertEqual(result["turns"], 1)
            self.assertEqual(result["responses"], 1)
            self.assertEqual(result["tokens"]["input"], 100)
            self.assertEqual(result["tokens"]["output"], 50)
            self.assertEqual(result["model"], "claude-sonnet-4-6")
        finally:
            os.unlink(path)

    def test_window_is_decided_per_segment(self):
        # One segment long ago ran on the full window; the current one is an
        # ordinary 400K segment and must be measured as such.
        import json
        def response(n, tokens):
            return json.dumps({"type": "assistant", "timestamp": "2026-01-01T10:00:01Z", "message": {
                "id": f"msg_{n}", "model": "claude-fable-5-2", "content": [],
                "usage": {"input_tokens": 0, "cache_read_input_tokens": tokens, "output_tokens": 0}}})
        compaction = json.dumps({"type": "system", "subtype": "compact_boundary"})
        with tempfile.NamedTemporaryFile(mode="w", suffix=".jsonl", delete=False) as f:
            f.write("\n".join([response(1, 640_000), compaction, response(2, 366_000), compaction,
                               response(3, 120_000)]) + "\n")
            path = f.name
        try:
            result = parse_transcript(path)
            self.assertEqual([e["limit"] for e in result["compact_events"]], [1_000_000, 400_000])
            self.assertEqual(result["context_limit"], 400_000)
            self.assertEqual(result["model_context_limit"], 1_000_000)
            self.assertNotIn("segment_peak", result["compact_events"][0])
        finally:
            os.unlink(path)

    def test_later_line_reporting_more_updates_the_stored_response(self):
        import json
        def line(output):
            return json.dumps({"type": "assistant", "timestamp": "2026-01-01T10:00:01Z", "message": {
                "id": "msg_1", "model": "claude-sonnet-4-6", "content": [],
                "usage": {"input_tokens": 100, "cache_read_input_tokens": 10_000, "output_tokens": output}}})
        with tempfile.NamedTemporaryFile(mode="w", suffix=".jsonl", delete=False) as f:
            f.write("\n".join([line(500), line(800), line(800)]) + "\n")
            path = f.name
        try:
            result = parse_transcript(path)
            self.assertEqual(result["tokens"]["output"], 800)
            self.assertEqual(len(result["per_response"]), 1)
            self.assertEqual(result["per_response"][0]["output"], 800)
            self.assertEqual(result["context_sizes"], [10_900])
        finally:
            os.unlink(path)

    def test_snapshot_before_a_compaction_keeps_its_own_window(self):
        # Nothing after the compaction yet: last_context is the old segment's,
        # and must not be measured against the next segment's window.
        import json
        response = json.dumps({"type": "assistant", "timestamp": "2026-01-01T10:00:01Z", "message": {
            "id": "msg_1", "model": "claude-fable-5-2", "content": [],
            "usage": {"input_tokens": 0, "cache_read_input_tokens": 640_000, "output_tokens": 0}}})
        with tempfile.NamedTemporaryFile(mode="w", suffix=".jsonl", delete=False) as f:
            f.write(response + "\n" + json.dumps({"type": "system", "subtype": "compact_boundary"}) + "\n")
            path = f.name
        try:
            result = parse_transcript(path)
            self.assertEqual(result["last_context"], 640_000)
            self.assertEqual(result["context_limit"], 1_000_000)
        finally:
            os.unlink(path)
        # Two compactions in a row: the snapshot still belongs to the last
        # segment that had a response, not to the empty one between them.
        with tempfile.NamedTemporaryFile(mode="w", suffix=".jsonl", delete=False) as f:
            boundary = json.dumps({"type": "system", "subtype": "compact_boundary"})
            f.write("\n".join([response, boundary, boundary]) + "\n")
            path = f.name
        try:
            result = parse_transcript(path)
            self.assertEqual([e["limit"] for e in result["compact_events"]], [1_000_000, 400_000])
            self.assertEqual((result["last_context"], result["context_limit"]), (640_000, 1_000_000))
        finally:
            os.unlink(path)

    def test_context_report_never_shows_negative_capacity(self):
        import context_report
        state = context_report.calc_current_state({
            "last_context": 460_000, "start_time": None, "end_time": None, "turns": 3,
            "compact_count": 0, "turns_since_compact": 3,
        }, 400_000)
        self.assertEqual(state["remaining"], 0)
        text = context_report.format_current_state(state)
        self.assertIn("(115.0%)", text)
        self.assertIn("0 (0.0%)", text)
        self.assertNotIn("-", text.split("Remaining capacity")[1].split("\n")[0])
        # A snapshot above the current window stretches the chart instead of clipping.
        chart = context_report.draw_chart([640_000, 800_000, None, 100_000], context_limit=400_000)
        self.assertTrue(chart.split("\n")[0].lstrip().startswith("800.0k"))

    def test_response_split_over_lines_and_1h_cache_writes(self):
        # Claude Code writes one line per content block, each repeating the
        # response's usage; cache writes carry a per-TTL breakdown.
        import json
        usage = {
            "input_tokens": 10, "cache_read_input_tokens": 100_000, "output_tokens": 500,
            "cache_creation_input_tokens": 1_000_000,
            "cache_creation": {"ephemeral_5m_input_tokens": 0, "ephemeral_1h_input_tokens": 1_000_000},
        }
        def line(kind):
            return json.dumps({"type": "assistant", "timestamp": "2026-01-01T10:00:01Z", "message": {
                "id": "msg_1", "model": "claude-fable-5-2", "content": [{"type": kind}], "usage": usage}})
        with tempfile.NamedTemporaryFile(mode="w", suffix=".jsonl", delete=False) as f:
            f.write('{"type": "user", "timestamp": "2026-01-01T10:00:00Z", "message": {"content": "hello"}}\n')
            f.write(line("thinking") + "\n" + line("tool_use") + "\n")
            path = f.name
        try:
            result = parse_transcript(path)
            self.assertEqual(result["tokens"]["cache_read"], 100_000)
            self.assertEqual(result["tokens"]["cache_creation"], 1_000_000)
            self.assertEqual(result["tokens"]["cache_creation_1h"], 1_000_000)
            self.assertEqual(result["tokens"]["output"], 500)
            self.assertEqual(len(result["per_response"]), 1)
            self.assertEqual((result["responses"], result["thinking_count"]), (1, 1))
            self.assertEqual(result["per_response"][0]["cache_creation_1h"], 1_000_000)
            self.assertEqual(result["last_context"], 1_100_510)
            # 1M model, but the session is past the 400K auto-compact window.
            self.assertEqual(result["context_limit"], 1_000_000)
            cost = calc_cost(result["tokens"], get_pricing(result["model"]))
            self.assertAlmostEqual(cost["cache_write"], 16.0)  # 1-hour writes: 2 x $8
        finally:
            os.unlink(path)


class TestReports(unittest.TestCase):
    """The report scripts built on the parser."""

    def setUp(self):
        env = patch.dict(os.environ)
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop("CLAUDE_AUTOCOMPACT_PCT_OVERRIDE", None)

    def _transcript(self):
        import json
        def response(msg_id, cache_read, written, output):
            return json.dumps({"type": "assistant", "timestamp": "2026-01-01T10:00:01Z", "message": {
                "id": msg_id, "model": "claude-fable-5-2", "content": [{"type": "text"}],
                "usage": {"input_tokens": 0, "cache_read_input_tokens": cache_read, "output_tokens": output,
                          "cache_creation_input_tokens": written,
                          "cache_creation": {"ephemeral_5m_input_tokens": 0, "ephemeral_1h_input_tokens": written}}}})
        def user(n):
            return json.dumps({"type": "user", "timestamp": f"2026-01-01T10:00:0{n}Z", "message": {"content": f"task {n}"}})
        with tempfile.NamedTemporaryFile(mode="w", suffix=".jsonl", delete=False) as f:
            f.write("\n".join([
                user(0), response("msg_1", 300_000, 0, 1000),
                user(1), response("msg_2", 310_000, 10_000, 1000),
                user(2), response("msg_3", 330_000, 0, 1000),
            ]) + "\n")
            return f.name

    def test_cost_report_lists_cache_writes(self):
        import cost_report
        path = self._transcript()
        try:
            r = parse_transcript(path)
        finally:
            os.unlink(path)
        pricing = get_pricing(r["model"])
        cost = calc_cost(r["tokens"], pricing)
        text = cost_report.format_cost_summary(cost_report.calc_cost_summary(r, pricing, cost, "1m"))
        row = [l for l in text.split("\n") if "Cache Write" in l][0]
        # 10K written to the 1-hour cache at 2 x $8/M input.
        self.assertIn("10,000", row)
        self.assertIn("$     0.16", row)
        self.assertTrue(row.rstrip().endswith("$16.00"))
        # The response that wrote the cache costs that write too.
        per_turn = cost_report.calc_per_turn_costs(r, pricing)
        self.assertAlmostEqual(per_turn[1]["cost"] - per_turn[0]["cost"], 0.16 + 0.002, places=6)
        self.assertAlmostEqual(sum(t["cost"] for t in per_turn), cost["total"], places=6)

    def test_turns_left_count_to_the_compaction_point(self):
        import context_report
        from lib import tokens_until_compaction
        # A 400K window compacts near 367K, not at 400K.
        self.assertEqual(tokens_until_compaction(331_000, 400_000), 36_000)
        self.assertEqual(tokens_until_compaction(380_000, 400_000), 0)
        state = context_report.calc_current_state({
            "last_context": 331_000, "start_time": None, "end_time": None, "turns": 3,
            "compact_count": 0, "turns_since_compact": 3,
        }, 400_000)
        self.assertEqual((state["until_compact"], state["compacts_at"]), (36_000, 367_000))
        self.assertIn("Until compaction    │ 36.0k (compacts near 367.0k)", context_report.format_current_state(state))
        # 36K left at 12K a response is 3 responses, not 400K / 12K = 33.
        text = context_report.format_growth_analysis(12_000, 12_000, 0, state["until_compact"])
        self.assertIn("~            3", text.split("Last 5")[1].split("\n")[0])
        self.assertIn("~            ∞", text.split("Last 10")[1].split("\n")[0])

    def test_session_report_lists_cache_writes_and_counts_to_compaction(self):
        import contextlib
        import io
        import session_report
        path = self._transcript()
        out = io.StringIO()
        try:
            with patch.object(session_report, "get_transcript_path", return_value=path):
                with contextlib.redirect_stdout(out):
                    session_report.main()
        finally:
            os.unlink(path)
        text = out.getvalue()
        self.assertIn("Cache Write    │          10,000 │ $0.16", text)
        # 301K -> 331K over turns 1-3 is 15K a turn; 36K is left before 367K.
        self.assertIn("Turns to Compact  │ ~2 ", text)

    def test_most_expensive_turn_adds_up_its_responses(self):
        import cost_report
        per_turn = [
            {"turn": 1, "cost": 0.09, "output": 900},
            {"turn": 2, "cost": 0.05, "output": 500},
            {"turn": 2, "cost": 0.05, "output": 500},
        ]
        summary = cost_report.calc_per_turn_summary(per_turn, {"total": 0.19}, 2)
        self.assertEqual(summary["most_expensive"]["turn"], 2)
        self.assertAlmostEqual(summary["most_expensive"]["cost"], 0.10)
        self.assertEqual(summary["cheapest"]["turn"], 1)

    def test_growth_rows_name_their_span(self):
        import context_report
        self.assertIn("Overall ", context_report.format_growth_analysis(1000, 1000, 1000, 50_000))
        self.assertIn("Since compact ", context_report.format_growth_analysis(1000, 1000, 1000, 50_000, compacted=True))

    def test_breakdown_right_after_a_compaction_keeps_a_real_rate(self):
        import contextlib
        import io
        import json
        import context_report
        def response(n, ctx):
            return json.dumps({"type": "assistant", "timestamp": "2026-01-01T10:00:01Z", "message": {
                "id": f"msg_{n}", "model": "claude-fable-5-2", "content": [],
                "usage": {"input_tokens": 0, "cache_read_input_tokens": ctx, "output_tokens": 0}}})
        rows = [response(n, 100_000 + n * 10_000) for n in range(10)]
        rows += [json.dumps({"type": "system", "subtype": "compact_boundary"}), response(99, 50_000)]
        with tempfile.NamedTemporaryFile(mode="w", suffix=".jsonl", delete=False) as f:
            f.write("\n".join(rows) + "\n")
            path = f.name
        out = io.StringIO()
        try:
            with patch.object(context_report, "get_transcript_path", return_value=path):
                with contextlib.redirect_stdout(out):
                    context_report.main()
        finally:
            os.unlink(path)
        # Steady 10K steps are not "large growth" just because the new segment is young.
        self.assertNotIn("large growth", out.getvalue())

    def test_growth_is_measured_since_the_last_compaction(self):
        import context_report
        from lib import current_segment
        r = {
            "context_sizes": [300_000, 360_000, None, 60_000, 70_000, 80_000],
            "per_response": [{"turn": t, "ctx": c} for t, c in
                             [(1, 300_000), (2, 360_000), (3, 60_000), (4, 70_000), (5, 80_000)]],
        }
        self.assertEqual([s["ctx"] for s in current_segment(r)], [60_000, 70_000, 80_000])
        history = [s["ctx"] for s in current_segment(r)]
        overall, _, _ = context_report.calculate_growth_rates(history)
        self.assertEqual(overall, 10_000)
        # No compaction yet: the whole session is the segment.
        self.assertEqual(len(current_segment({"context_sizes": [1, 2], "per_response": [{}, {}]})), 2)

    def test_repeat_line_keeps_the_largest_of_each_counter(self):
        # The 1-hour split arrives only on the second line of the response:
        # the response's own row must be priced like the totals.
        import json
        def line(split):
            usage = {"input_tokens": 0, "cache_read_input_tokens": 0, "output_tokens": 100,
                     "cache_creation_input_tokens": 100_000}
            if split:
                usage["cache_creation"] = {"ephemeral_5m_input_tokens": 0, "ephemeral_1h_input_tokens": 100_000}
            return json.dumps({"type": "assistant", "timestamp": "2026-01-01T10:00:01Z", "message": {
                "id": "msg_1", "model": "claude-fable-5-2", "content": [], "usage": usage}})
        with tempfile.NamedTemporaryFile(mode="w", suffix=".jsonl", delete=False) as f:
            f.write(line(False) + "\n" + line(True) + "\n")
            path = f.name
        try:
            r = parse_transcript(path)
        finally:
            os.unlink(path)
        pricing = get_pricing(r["model"])
        self.assertEqual(r["per_response"][0]["cache_creation_1h"], 100_000)
        self.assertAlmostEqual(calc_cost(r["per_response"][0], pricing)["total"],
                               calc_cost(r["tokens"], pricing)["total"])

    def test_recent_rates_need_only_their_own_window(self):
        import context_report
        overall, last5, last10 = context_report.calculate_growth_rates([50_000, 60_000, 70_000, 80_000, 90_000])
        self.assertEqual((overall, last5), (10_000, 10_000))
        self.assertIsNone(last10)
        text = context_report.format_growth_analysis(overall, last5, last10, 40_000)
        self.assertIn("~            4", text.split("Last 5")[1].split("\n")[0])
        self.assertIn("n/a", text.split("Last 10")[1].split("\n")[0])
        self.assertNotIn("∞", text)
        self.assertEqual(context_report.calculate_growth_rates([1]), (None, None, None))

    def test_response_whose_first_line_had_no_usage_still_gets_a_row(self):
        import json
        def line(cache_read):
            return json.dumps({"type": "assistant", "timestamp": "2026-01-01T10:00:01Z", "message": {
                "id": "msg_1", "model": "claude-fable-5-2", "content": [],
                "usage": {"input_tokens": 0, "cache_read_input_tokens": cache_read, "output_tokens": 0}}})
        with tempfile.NamedTemporaryFile(mode="w", suffix=".jsonl", delete=False) as f:
            f.write(line(0) + "\n" + line(120_000) + "\n")
            path = f.name
        try:
            r = parse_transcript(path)
        finally:
            os.unlink(path)
        self.assertEqual(len(r["per_response"]), 1)
        self.assertEqual(r["context_sizes"], [120_000])

    def test_compaction_uses_the_recorded_pre_tokens(self):
        import json
        response = json.dumps({"type": "assistant", "timestamp": "2026-01-01T10:00:01Z", "cwd": "/nowhere", "message": {
            "id": "msg_1", "model": "claude-fable-5-2", "content": [],
            "usage": {"input_tokens": 0, "cache_read_input_tokens": 355_000, "output_tokens": 0}}})
        boundary = json.dumps({"type": "system", "subtype": "compact_boundary",
                               "compactMetadata": {"preTokens": 372_140}})
        with tempfile.NamedTemporaryFile(mode="w", suffix=".jsonl", delete=False) as f:
            f.write(response + "\n" + boundary + "\n")
            path = f.name
        try:
            r = parse_transcript(path)
        finally:
            os.unlink(path)
        self.assertEqual(r["compact_events"][0]["context_before"], 372_140)

    def test_synthetic_zero_usage_keeps_the_context_size(self):
        import json
        real = json.dumps({"type": "assistant", "timestamp": "2026-01-01T10:00:01Z", "message": {
            "id": "msg_1", "model": "claude-fable-5-2", "content": [],
            "usage": {"input_tokens": 0, "cache_read_input_tokens": 200_000, "output_tokens": 500}}})
        synthetic = json.dumps({"type": "assistant", "timestamp": "2026-01-01T10:00:02Z", "message": {
            "id": "msg_2", "model": "<synthetic>", "content": [{"type": "text", "text": "No response requested."}],
            "usage": {"input_tokens": 0, "cache_read_input_tokens": 0, "output_tokens": 0}}})
        with tempfile.NamedTemporaryFile(mode="w", suffix=".jsonl", delete=False) as f:
            f.write(real + "\n" + synthetic + "\n")
            path = f.name
        try:
            r = parse_transcript(path)
        finally:
            os.unlink(path)
        self.assertEqual(r["last_context"], 200_500)
        self.assertEqual(r["context_sizes"], [200_500])


class TestInstalledLayout(unittest.TestCase):
    """The slash commands run each script with plain python3 through the
    ~/.claude/commands/tui symlink, without the dispatcher's PYTHONPATH."""

    def test_reports_import_without_pythonpath(self):
        import subprocess
        tui_dir = os.path.dirname(os.path.abspath(__file__))
        with tempfile.TemporaryDirectory() as home:
            commands = os.path.join(home, ".claude", "commands")
            os.makedirs(commands)
            os.symlink(tui_dir, os.path.join(commands, "tui"))
            env = {"HOME": home, "PATH": os.environ.get("PATH", "")}
            for script in ("cost_report.py", "context_report.py", "session_report.py", "perf_report.py"):
                # -I: no PYTHONPATH, no user site, no script dir added implicitly.
                proc = subprocess.run(
                    [sys.executable, "-I", os.path.join(commands, "tui", script)],
                    cwd=home, env=env, capture_output=True, text=True, timeout=30,
                )
                self.assertNotIn("Traceback", proc.stderr, script)
                self.assertIn("No transcript found", proc.stdout, script)


class TestFindTranscript(unittest.TestCase):
    """Tests for find_transcript function."""

    def test_nonexistent_directory(self):
        result = find_transcript("/nonexistent/path/to/project")
        self.assertIsNone(result)

    def test_directory_with_spaces_and_dots(self):
        # Claude Code turns every character but letters and digits into "-",
        # not only "/".
        from pathlib import Path
        from claude_tui_core import projects
        with tempfile.TemporaryDirectory() as root:
            folder = Path(root, "-Users-me-Application-Support-my-app")
            folder.mkdir()
            (folder / "s1.jsonl").write_text("{}\n")
            with patch.object(projects, "projects_dir", return_value=Path(root)):
                found = find_transcript("/Users/me/Application Support/my.app")
        self.assertEqual(Path(found).name, "s1.jsonl")


if __name__ == "__main__":
    unittest.main()
