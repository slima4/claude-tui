#!/usr/bin/env python3
"""Tests for claudetui.py — version detection and sniffer discovery.

Usage: python3 test_claudetui.py -v
"""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import claudetui
from claudetui import (
    _FALLBACK_VERSION, _get_version, _is_sniffer_url, _sniffer_ports,
)

CLAUDETUI_PY = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                            "claudetui.py")
HAVE_GIT = shutil.which("git") is not None


# ── Version detection ─────────────────────────────────────────────

class TestGetVersion(unittest.TestCase):
    def test_reads_git_tag_in_a_checkout(self):
        with mock.patch("claudetui.os.path.exists", return_value=True), \
             mock.patch("claudetui.subprocess.check_output",
                        return_value=b"v1.2.3\n"):
            self.assertEqual(_get_version(), "1.2.3")

    def test_skips_git_entirely_outside_a_checkout(self):
        # git must not even run: from an installed libexec it walks up into
        # whatever repository contains it and reports that project's tag
        with mock.patch("claudetui.os.path.exists", return_value=False), \
             mock.patch("claudetui.subprocess.check_output") as run:
            self.assertEqual(_get_version(), _FALLBACK_VERSION)
            run.assert_not_called()

    def test_falls_back_when_git_fails(self):
        with mock.patch("claudetui.os.path.exists", return_value=True), \
             mock.patch("claudetui.subprocess.check_output",
                        side_effect=subprocess.CalledProcessError(1, "git")):
            self.assertEqual(_get_version(), _FALLBACK_VERSION)

    def test_falls_back_when_no_tag_exists(self):
        with mock.patch("claudetui.os.path.exists", return_value=True), \
             mock.patch("claudetui.subprocess.check_output", return_value=b"\n"):
            self.assertEqual(_get_version(), _FALLBACK_VERSION)


@unittest.skipUnless(HAVE_GIT, "git not available")
class TestGetVersionInstalled(unittest.TestCase):
    """A copy installed under an unrelated repo must not adopt that repo's tag."""

    def test_install_nested_in_another_repo_reports_own_version(self):
        with tempfile.TemporaryDirectory() as d:
            env = dict(os.environ)
            env.update({
                "GIT_CONFIG_GLOBAL": os.devnull,
                "GIT_CONFIG_SYSTEM": os.devnull,
                "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t",
                "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t",
            })

            def git(*argv):
                subprocess.run(["git", "-C", d, *argv], check=True, env=env,
                               stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL)

            git("init", "-q")
            git("commit", "-q", "--allow-empty", "-m", "x")
            git("tag", "v99.99.99")

            # Mirrors the Homebrew layout: libexec sits inside /opt/homebrew,
            # which is itself a git checkout
            libexec = os.path.join(d, "Cellar", "claude-tui", "0.0.0", "libexec")
            os.makedirs(libexec)
            shutil.copy(CLAUDETUI_PY, libexec)

            out = subprocess.run(
                [sys.executable, os.path.join(libexec, "claudetui.py"), "--version"],
                capture_output=True, text=True, check=True, env=env,
            ).stdout.strip()

            self.assertEqual(out, f"claudetui {_FALLBACK_VERSION}")
            self.assertNotIn("99.99.99", out)

    def test_checkout_still_reports_its_tag(self):
        out = subprocess.run([sys.executable, CLAUDETUI_PY, "--version"],
                             capture_output=True, text=True, check=True).stdout
        self.assertTrue(out.startswith("claudetui "), out)
        self.assertNotEqual(out.strip(), "claudetui ")


# ── Sniffer discovery ─────────────────────────────────────────────

class TestSnifferPorts(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir)

    def add_port(self, port):
        with open(os.path.join(self.dir, f".port.{port}"), "w") as f:
            f.write(str(port))

    def test_empty_dir(self):
        self.assertEqual(_sniffer_ports(self.dir), set())

    def test_missing_dir(self):
        self.assertEqual(_sniffer_ports(os.path.join(self.dir, "nope")), set())

    def test_finds_every_port_file(self):
        self.add_port(7735)
        self.add_port(7736)
        self.assertEqual(_sniffer_ports(self.dir), {"7735", "7736"})

    def test_ignores_log_files(self):
        self.add_port(7735)
        with open(os.path.join(self.dir, "sniffer-20260101-000000.jsonl"), "w") as f:
            f.write("{}\n")
        self.assertEqual(_sniffer_ports(self.dir), {"7735"})


class TestIsSnifferUrl(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir)
        with open(os.path.join(self.dir, ".port.7735"), "w") as f:
            f.write("7735")

    def check(self, url):
        return _is_sniffer_url(url, self.dir)

    def test_running_sniffer(self):
        self.assertTrue(self.check("http://localhost:7735"))
        self.assertTrue(self.check("http://127.0.0.1:7735"))

    def test_local_gateway_is_not_a_sniffer(self):
        # The base URL a user routes through LiteLLM — replacing it silently
        # would send their traffic straight past the gateway
        self.assertFalse(self.check("http://localhost:4000"))

    def test_remote_gateway(self):
        self.assertFalse(self.check("https://gateway.corp/anthropic"))

    def test_url_without_a_port(self):
        self.assertFalse(self.check("http://localhost"))

    def test_ipv6_loopback(self):
        self.assertTrue(self.check("http://[::1]:7735"))

    def test_missing_port_dir(self):
        self.assertFalse(_is_sniffer_url("http://localhost:7735",
                                         os.path.join(self.dir, "nope")))

    def test_malformed_url(self):
        self.assertFalse(self.check("http://localhost:not-a-port"))
        self.assertFalse(self.check(""))


# ── Python environment scrub ──────────────────────────────────────

class TestRestorePythonEnv(unittest.TestCase):
    def test_restores_what_the_wrapper_saved(self):
        env = {"CLAUDETUI_ORIG_PYTHONHOME": "/opt/app/usr",
               "CLAUDETUI_ORIG_PYTHONPATH": "/opt/app/lib"}
        claudetui._restore_python_env(env)
        self.assertEqual(env, {"PYTHONHOME": "/opt/app/usr",
                               "PYTHONPATH": "/opt/app/lib"})

    def test_original_beats_the_path_the_dispatcher_injected(self):
        env = {"PYTHONPATH": "/install/dir:/opt/app/lib",
               "CLAUDETUI_ORIG_PYTHONHOME": "",
               "CLAUDETUI_ORIG_PYTHONPATH": "/opt/app/lib"}
        claudetui._restore_python_env(env)
        self.assertEqual(env, {"PYTHONPATH": "/opt/app/lib"})

    def test_unset_originals_are_removed_not_left_injected(self):
        # The wrapper saves an empty string when the variable was not set; the
        # dispatcher's own PYTHONPATH must not reach claude in that case.
        env = {"PYTHONPATH": "/install/dir",
               "CLAUDETUI_ORIG_PYTHONHOME": "", "CLAUDETUI_ORIG_PYTHONPATH": ""}
        claudetui._restore_python_env(env)
        self.assertEqual(env, {})

    def test_untouched_without_the_wrapper(self):
        # Run straight from a checkout there is nothing saved, so whatever
        # the environment holds is left alone.
        env = {"PYTHONPATH": "/mine", "HOME": "/h"}
        claudetui._restore_python_env(env)
        self.assertEqual(env, {"PYTHONPATH": "/mine", "HOME": "/h"})


INSTALL_SH = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                          "install.sh")
HAVE_BASH = shutil.which("bash") is not None and shutil.which("env") is not None


@unittest.skipUnless(HAVE_BASH, "needs bash and env")
class TestInstalledWrapper(unittest.TestCase):
    """The claudetui wrapper install.sh writes, rendered and run for real."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()
        cls.addClassCleanup(shutil.rmtree, cls.tmp, ignore_errors=True)
        with open(INSTALL_SH) as f:
            match = re.search(r'cat > "\$BIN_DIR/claudetui" << EOF\n(.*?)\nEOF\n',
                              f.read(), re.S)
        assert match, "wrapper heredoc not found in install.sh"
        # Let bash expand the heredoc exactly as the installer would.
        rendered = subprocess.run(
            ["bash", "-c", f"cat <<EOF\n{match.group(1)}\nEOF"],
            env={**os.environ,
                 "PYTHON_ABS": sys.executable,
                 "INSTALL_DIR": os.path.dirname(CLAUDETUI_PY)},
            capture_output=True, text=True, check=True,
        ).stdout
        cls.wrapper = os.path.join(cls.tmp, "claudetui")
        with open(cls.wrapper, "w") as f:
            f.write(rendered)
        os.chmod(cls.wrapper, 0o755)

        # A stand-in for `claude` that reports what environment it received.
        cls.bin = os.path.join(cls.tmp, "bin")
        os.mkdir(cls.bin)
        fake = os.path.join(cls.bin, "claude")
        with open(fake, "w") as f:
            f.write('#!/bin/sh\n'
                    'echo "ARGS=$*"\n'
                    'echo "PYTHONHOME=${PYTHONHOME-unset}"\n'
                    'echo "PYTHONPATH=${PYTHONPATH-unset}"\n'
                    'echo "ORIG_HOME=${CLAUDETUI_ORIG_PYTHONHOME-unset}"\n'
                    'echo "ORIG_PATH=${CLAUDETUI_ORIG_PYTHONPATH-unset}"\n')
        os.chmod(fake, 0o755)

        # A session for `sessions resume` to find under the fake HOME.
        project = os.path.join(cls.tmp, ".claude", "projects", "proj")
        os.makedirs(project)
        with open(os.path.join(project, "abc123.jsonl"), "w") as f:
            f.write("{}\n")

    def run_wrapper(self, args, **env):
        base = {k: v for k, v in os.environ.items()
                if k not in ("PYTHONHOME", "PYTHONPATH")}
        # Keep the real HOME out of reach: sniff looks for running sniffers there.
        base.update(HOME=self.tmp, PATH=f"{self.bin}{os.pathsep}{base['PATH']}")
        base.update(env)
        return subprocess.run([self.wrapper, *args], env=base,
                              capture_output=True, text=True, timeout=30)

    def test_inherited_pythonhome_does_not_break_it(self):
        r = self.run_wrapper(["--version"], PYTHONHOME="/nonexistent/usr/")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("claudetui", r.stdout)

    def test_inherited_pythonpath_is_not_loaded(self):
        poisoned = os.path.join(self.tmp, "poisoned")
        os.makedirs(poisoned, exist_ok=True)
        with open(os.path.join(poisoned, "sitecustomize.py"), "w") as f:
            f.write('print("POISONED")\n')
        r = self.run_wrapper(["--version"], PYTHONPATH=poisoned)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn("POISONED", r.stdout)

    def test_sniff_hands_claude_the_original_environment(self):
        r = self.run_wrapper(["sniff"], PYTHONHOME="/nonexistent/usr/",
                             PYTHONPATH="/my/libs")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("PYTHONHOME=/nonexistent/usr/", r.stdout)
        self.assertIn("PYTHONPATH=/my/libs", r.stdout)
        # ...and the bookkeeping does not leak into claude.
        self.assertIn("ORIG_HOME=unset", r.stdout)
        self.assertIn("ORIG_PATH=unset", r.stdout)

    def test_sniff_adds_nothing_when_the_user_had_nothing(self):
        r = self.run_wrapper(["sniff"])
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("PYTHONHOME=unset", r.stdout)
        self.assertIn("PYTHONPATH=unset", r.stdout)

    def test_resume_hands_claude_the_original_environment(self):
        r = self.run_wrapper(["sessions", "resume", "abc123"],
                             PYTHONHOME="/nonexistent/usr/",
                             PYTHONPATH="/my/libs")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("ARGS=--resume abc123", r.stdout)
        self.assertIn("PYTHONHOME=/nonexistent/usr/", r.stdout)
        self.assertIn("PYTHONPATH=/my/libs", r.stdout)
        self.assertIn("ORIG_HOME=unset", r.stdout)
        self.assertIn("ORIG_PATH=unset", r.stdout)

    def test_resume_does_not_leak_the_dispatchers_pythonpath(self):
        # The dispatcher injects its own directory into PYTHONPATH for the
        # session manager; claude must not inherit that.
        r = self.run_wrapper(["sessions", "resume", "abc123"])
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("ARGS=--resume abc123", r.stdout)
        self.assertIn("PYTHONPATH=unset", r.stdout)
        self.assertIn("PYTHONHOME=unset", r.stdout)



def _load_script(name, relpath):
    import importlib.util
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), relpath)
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class TestCustomModeDetection(unittest.TestCase):
    def test_hidden_component_or_widget_is_custom(self):
        mode = _load_script("claude_ui_mode", "claude-ui-mode.py")
        # `--hide model` saves only False entries.
        self.assertTrue(mode.has_custom_components({"line1": {"model": False}}))
        self.assertTrue(mode.has_custom_components({"widget": "hex"}))
        # Everything visible, or nothing saved, is full mode.
        self.assertFalse(mode.has_custom_components({"line1": {"model": True}, "widget": "matrix"}))
        self.assertFalse(mode.has_custom_components({}))
        # `-b 10` saves only the buffer.
        self.assertTrue(mode.has_custom_components({"buffer": 10}))
        self.assertFalse(mode.has_custom_components({"buffer": 30}))


class TestChurnPathMatching(unittest.TestCase):
    def test_relative_and_symlinked_paths_match(self):
        churn = _load_script("pre_edit_churn", "claude-code-hooks/pre-edit-churn.py")
        with tempfile.TemporaryDirectory() as td:
            real = os.path.realpath(td)
            os.makedirs(os.path.join(real, "src"))
            link = os.path.join(real, "link")
            os.symlink(os.path.join(real, "src"), link)
            target = os.path.join(real, "src", "a.py")
            transcript = os.path.join(real, "t.jsonl")
            def edit(fp, cwd=None):
                obj = {"type": "assistant", "sessionId": "s1", "message": {"content": [
                    {"type": "tool_use", "name": "Edit", "input": {"file_path": fp}}]}}
                if cwd:
                    obj["cwd"] = cwd
                return json.dumps(obj)
            with open(transcript, "w") as f:
                f.write("\n".join([
                    edit(target),
                    edit("src/a.py", cwd=real),            # relative, from the session cwd
                    edit(os.path.join(link, "a.py")),      # through a symlink
                    edit(os.path.join(real, "src", "b.py")),
                    # Malformed entries are skipped, not fatal.
                    edit(["not", "a", "path"]),
                    edit("bad\x00path"),
                    edit("src/a.py", cwd=42),
                    json.dumps({"type": "assistant", "message": {"content": [
                        {"type": "tool_use", "name": "Edit", "input": "a.py"}]}}),
                    json.dumps(["a", "list"]),
                    json.dumps({"type": "assistant", "message": "text"}),
                ]) + "\n")
            edits, sessions = churn.get_file_churn(target, [transcript], real)
        # The non-string cwd falls back to the hook's cwd, so that one counts.
        self.assertEqual((edits, sessions), (4, 1))

    def test_project_directory_name(self):
        churn = _load_script("pre_edit_churn", "claude-code-hooks/pre-edit-churn.py")
        with tempfile.TemporaryDirectory() as home:
            projects = os.path.join(home, "projects")
            # Claude Code turns every character but letters and digits into "-".
            folder = os.path.join(projects, "-Users-x-my-app-v1-0")
            os.makedirs(folder)
            open(os.path.join(folder, "s.jsonl"), "w").close()
            with mock.patch.object(churn, "get_projects_dir", return_value=Path(projects)):
                found = churn.find_project_transcripts("/Users/x/my_app.v1.0")
        self.assertEqual([p.name for p in found], ["s.jsonl"])


class TestRunDirectly(unittest.TestCase):
    """Each tool also runs as `python3 <script>`, without the dispatcher's
    PYTHONPATH: the local-development setup and the hooks rely on it."""

    REPO = os.path.dirname(os.path.abspath(__file__))

    def setUp(self):
        self._home = tempfile.TemporaryDirectory()
        self.home = os.path.realpath(self._home.name)
        self.projects = os.path.join(self.home, ".claude", "projects")
        os.makedirs(self.projects)

    def tearDown(self):
        self._home.cleanup()

    def run_script(self, relpath, *args, stdin=""):
        env = {k: v for k, v in os.environ.items()
               if k not in ("PYTHONPATH", "PYTHONHOME")}
        env["HOME"] = self.home
        env["CLAUDE_CONFIG_DIR"] = os.path.join(self.home, ".claude")
        proc = subprocess.run(
            [sys.executable, os.path.join(self.REPO, relpath), *args],
            input=stdin, cwd=self.home, env=env,
            capture_output=True, text=True, timeout=30,
        )
        self.assertNotIn("Traceback", proc.stderr, relpath)
        self.assertEqual(proc.returncode, 0, relpath + "\n" + proc.stderr)
        return re.sub(r"\x1b\[[0-9;]*m", "", proc.stdout)

    def transcript(self, cwd, name="s1"):
        folder = os.path.join(self.projects, re.sub(r"[^A-Za-z0-9]", "-", cwd))
        os.makedirs(folder, exist_ok=True)
        path = os.path.join(folder, name + ".jsonl")
        with open(path, "w") as f:
            f.write(json.dumps({
                "type": "assistant", "cwd": cwd, "sessionId": name,
                "timestamp": "2026-12-01T10:00:00Z",
                "message": {"id": "m1", "model": "claude-opus-5-5", "content": [
                    {"type": "tool_use", "name": "Edit",
                     "input": {"file_path": cwd + "/main.py"}}]},
            }) + "\n")
        return path

    def test_statusline(self):
        self.run_script("claude-code-statusline/statusline.py", stdin="")

    def test_sniffer(self):
        self.run_script("claude-code-sniffer/sniffer.py", "--help")

    def test_chart_finds_the_session_of_its_directory(self):
        self.transcript(self.home)
        out = self.run_script("claude-code-monitor/chart.py")
        self.assertIn("No compactions yet", out)

    def test_session_manager(self):
        self.run_script("claude-code-session-manager/session-manager.py", "--help")

    def test_monitor_list_shows_the_real_path(self):
        self.transcript(os.path.join(self.home, "dev", "claude-tui"))
        out = self.run_script("claude-code-monitor/monitor.py", "--list")
        self.assertIn("~/dev/claude-tui ", out)

    def test_stats_takes_a_transcript_path(self):
        path = self.transcript(os.path.join(self.home, "dev", "my app.v2"))
        out = self.run_script("claude-code-session-stats/session-stats.py", path)
        self.assertIn("Project:  my app.v2", out)

    def session(self, name, responses, subagents=None, mtime=None):
        """A session's transcript and those of its subagents, each a list of
        (response ID, timestamp, output tokens)."""
        folder = os.path.join(self.projects, "-w-app")
        files = {name: responses}
        for agent, lines in (subagents or {}).items():
            files[os.path.join(name, "subagents", agent)] = lines
        for stem, lines in files.items():
            path = os.path.join(folder, stem + ".jsonl")
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w") as f:
                for msg_id, at, output in lines:
                    f.write(json.dumps({"type": "user", "cwd": "/w/app", "sessionId": name,
                                        "timestamp": at, "message": {"content": "go"}}) + "\n")
                    f.write(json.dumps({
                        "type": "assistant", "cwd": "/w/app", "sessionId": name, "timestamp": at,
                        "message": {"id": msg_id, "model": "claude-opus-4-6", "content": [],
                                    "usage": {"output_tokens": output}}}) + "\n")
            if mtime is not None and stem == name:
                os.utime(path, (mtime, mtime))

    def stats(self, *args):
        return self.run_script("claude-code-session-stats/session-stats.py", *args)

    def row(self, out, label):
        """The cells of one line of the Main chat / Subagents block."""
        block = out[out.index("Main chat / Subagents"):]
        return next(line.split() for line in block.splitlines() if line.split()[:1] == [label])

    def test_stats_splits_main_chat_and_subagents(self):
        self.session("s1", [("m1", "2026-12-21T10:00:00Z", 1_000)],
                     {"agent-a": [("a1", "2026-12-21T10:01:00Z", 2_000)],
                      "agent-b": [("a1", "2026-12-21T10:01:00Z", 2_000),
                                  ("b1", "2026-12-21T10:02:00Z", 1_000)]})
        out = self.stats("s1")
        self.assertIn("Cost Breakdown (main chat)", out)
        self.assertIn("Main chat / Subagents  2 subagents", out)
        self.assertEqual(self.row(out, "Output"), ["Output", "1.0k", "3.0k", "4.0k", "75%"])

    def test_stats_without_subagents_has_no_split(self):
        self.session("s1", [("m1", "2026-12-21T10:00:00Z", 1_000)])
        out = self.stats("s1")
        self.assertNotIn("Main chat", out)
        self.assertNotIn("(main chat)", out)

    def test_stats_since_counts_the_later_part_of_an_earlier_session(self):
        before, after = "2026-12-20T22:00:00Z", "2026-12-21T10:00:00Z"
        self.session("early", [("m1", before, 1_000), ("m2", after, 2_000)],
                     {"agent-a": [("a1", before, 4_000), ("a2", after, 8_000)]})
        # Shares m2 with the session above: counted once between them.
        self.session("fork", [("m2", after, 2_000), ("m3", after, 1_000)])
        # Its main chat ended before the start, a subagent ran on after it.
        long_ago = 1_000_000_000
        self.session("tail", [("m4", before, 1_000)],
                     {"agent-b": [("b1", after, 2_000)]}, mtime=long_ago)
        self.session("stale", [("m5", before, 1_000)], mtime=long_ago)
        self.session("idle", [("m6", before, 1_000)])  # touched, not used

        out = self.stats("--since", "2026-12-21T01:00+02:00")
        self.assertIn("Session Summary (3 sessions since ", out)
        self.assertNotIn("stale", out)
        self.assertNotIn("idle", out)
        self.assertIn("Main chat / Subagents  2 subagents", out)
        self.assertEqual(self.row(out, "Output"), ["Output", "3.0k", "10.0k", "13.0k", "77%"])
        self.assertEqual(self.row(out, "Responses"), ["Responses", "2", "2", "4", "50%"])

        report = json.loads(self.stats("early", "--since", "2026-12-21T01:00+02:00", "--json"))
        self.assertEqual(report["turns"], 1)
        self.assertEqual(report["tokens"]["output_total"], 2_000)
        self.assertEqual(report["usage"]["subagents"]["tokens"]["output"], 8_000)

    def test_stats_since_keeps_a_session_that_only_adds_to_a_counted_response(self):
        before, after = "2026-12-20T22:00:00Z", "2026-12-21T10:00:00Z"
        for name, output, mtime in (("one", 1_000, 1_000_000_001), ("two", 2_000, 1_000_000_000)):
            self.session(name, [("m-" + name, before, 500)],
                         {"agent-a": [("a1", after, output)]}, mtime=mtime)
        out = self.stats("--since", "2026-12-21T01:00+02:00")
        self.assertIn("Session Summary (2 sessions since ", out)
        self.assertEqual(self.row(out, "Output"), ["Output", "0", "2.0k", "2.0k", "100%"])

    def test_heatmap_skips_sibling_projects(self):
        app = os.path.join(self.home, "dev", "app")
        self.transcript(app, "own")
        self.transcript(app + "-v2", "sibling")
        out = self.run_script("claude-code-hooks/session-heatmap.py",
                              stdin=json.dumps({"cwd": app}))
        self.assertIn("1 session)", out)
        self.assertIn("main.py", out)
        self.assertNotIn("app-v2", out)


if __name__ == "__main__":
    unittest.main()
