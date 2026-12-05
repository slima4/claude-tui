#!/usr/bin/env python3
"""Tests for lib.py parsing and formatting utilities."""

import os
import sys
import tempfile
import unittest

# Resolve auto-compact windows from Claude Code's defaults, not from whatever
# this machine's own Claude Code settings or environment happen to say.
_ISOLATED_CONFIG = tempfile.TemporaryDirectory(prefix="claudetui-test-")
os.environ["CLAUDE_CONFIG_DIR"] = _ISOLATED_CONFIG.name
os.environ.pop("CLAUDE_CODE_AUTO_COMPACT_WINDOW", None)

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
            self.assertEqual(result["context_history"], [10_900])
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
            self.assertEqual(result["last_context"], 1_100_510)
            # 1M model, but the session is past the 400K auto-compact window.
            self.assertEqual(result["context_limit"], 1_000_000)
            cost = calc_cost(result["tokens"], get_pricing(result["model"]))
            self.assertAlmostEqual(cost["cache_write"], 16.0)  # 1-hour writes: 2 x $8
        finally:
            os.unlink(path)


class TestFindTranscript(unittest.TestCase):
    """Tests for find_transcript function."""

    def test_nonexistent_directory(self):
        result = find_transcript("/nonexistent/path/to/project")
        self.assertIsNone(result)


if __name__ == "__main__":
    unittest.main()
