"""`uninstall` (R13): removes only the hook entries `install` wrote, for every agent; every other hook and key
survives; a file holding none of ours is left byte-identical and says so; .rewindagents/ is never touched."""
import io
import json
import os
import sys
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory

SRC = Path(__file__).resolve().parent.parent / "src"
sys.path.insert(0, str(SRC))

from rewindagents import agents, hook  # noqa: E402
from rewindagents.cli import main  # noqa: E402

ROOT = SRC.parent
OTHER_GROUPS = {"description": "mine", "hooks": {
    "PreToolUse": [{"matcher": "Bash", "hooks": [{"type": "command", "command": "other-pre"}]}],
    "Stop": [{"hooks": [{"type": "command", "command": "other-stop"}]}]}, "model": "x"}
OTHER_CURSOR = {"version": 1, "hooks": {"preToolUse": [{"command": "other-pre", "matcher": "Shell"}],
                                        "stop": [{"command": "other-stop"}]}}


def cli(*argv):
    out = io.StringIO()
    with redirect_stdout(out):
        code = main(list(argv))
    return code, out.getvalue()


class TestUninstall(unittest.TestCase):
    def test_install_then_uninstall_gives_back_the_same_settings_for_every_agent(self):
        for agent, before in (("claude", OTHER_GROUPS), ("codex", OTHER_GROUPS), ("cursor", OTHER_CURSOR)):
            with self.subTest(agent=agent), TemporaryDirectory() as d:
                f = Path(d, "settings.json")
                f.write_text(json.dumps(before), newline="")
                self.assertTrue(hook.install(f, command="rw", agent=agent))
                self.assertIn("rw", agents.commands_in(agents.AGENTS[agent], f)[agents.AGENTS[agent].events[1]])
                self.assertTrue(hook.uninstall(f, command="rw", agent=agent))
                self.assertEqual(json.loads(f.read_text()), before, "every other hook and key survives")
                for cmds in agents.commands_in(agents.AGENTS[agent], f).values():
                    self.assertNotIn("rw", cmds)

    def test_a_group_shared_with_another_hook_keeps_the_other_hook(self):
        with TemporaryDirectory() as d:
            f = Path(d, "settings.json")
            f.write_text(json.dumps({"hooks": {"PreToolUse": [{"matcher": "*", "hooks": [
                {"type": "command", "command": "other"}, {"type": "command", "command": "rw"}]}]}}), newline="")
            self.assertTrue(hook.uninstall(f, command="rw"))
            self.assertEqual(json.loads(f.read_text()), {"hooks": {"PreToolUse": [
                {"matcher": "*", "hooks": [{"type": "command", "command": "other"}]}]}})

    def test_only_the_exact_command_is_removed(self):
        # a command that merely contains ours (another Python, an extra flag) is not ours
        with TemporaryDirectory() as d:
            f = Path(d, "hooks.json")
            body = json.dumps({"version": 1, "hooks": {"preToolUse": [{"command": "rw --agent cursor x"},
                                                                      {"command": "/other/python rw"}]}})
            f.write_text(body, newline="")
            self.assertFalse(hook.uninstall(f, command="rw", agent="cursor"))
            self.assertEqual(f.read_text(), body)

    def test_a_file_with_nothing_of_ours_is_left_byte_identical(self):
        with TemporaryDirectory() as d:
            for agent, before in (("claude", OTHER_GROUPS), ("cursor", OTHER_CURSOR)):
                f = Path(d, agent + ".json")
                raw = json.dumps(before, indent=4) + "\n\n"        # formatting install would not write
                f.write_text(raw, newline="")
                mtime = f.stat().st_mtime_ns
                self.assertFalse(hook.uninstall(f, command="rw", agent=agent))
                self.assertEqual(f.read_bytes(), raw.encode())
                self.assertEqual(f.stat().st_mtime_ns, mtime, "not rewritten")
            f = Path(d, "empty.json")
            f.write_text("", newline="")
            self.assertFalse(hook.uninstall(f, command="rw"))
            self.assertEqual(f.read_text(), "")
            self.assertFalse(hook.uninstall(Path(d, "missing.json"), command="rw"))
            self.assertFalse(Path(d, "missing.json").exists(), "a missing file is not created")

    def test_not_a_json_object_is_refused_and_unchanged(self):
        with TemporaryDirectory() as d:
            f = Path(d, "s.json")
            f.write_text("[1]", newline="")
            with self.assertRaises(ValueError):
                hook.uninstall(f, command="rw")
            self.assertEqual(f.read_text(), "[1]")

    def test_the_default_command_is_the_one_install_writes(self):
        with TemporaryDirectory() as d:
            for agent in sorted(agents.AGENTS):
                f = Path(d, agent + ".json")
                self.assertTrue(hook.install(f, agent=agent))
                self.assertTrue(hook.uninstall(f, agent=agent))
                self.assertEqual(sum(map(len, agents.commands_in(agents.AGENTS[agent], f).values())), 0, agent)


class TestNonAscii(unittest.TestCase):
    """Backlog 14: install/uninstall rewrote every non-ASCII character in the user's settings as \\uXXXX."""

    def test_non_ascii_text_survives_install_and_uninstall(self):
        mine = {"description": "caf\u00e9 \u2713 \u65e5\u672c", "hooks": {"PreToolUse": [
            {"matcher": "Bash", "hooks": [{"type": "command", "command": "echo caf\u00e9 \u2713"}]}]}}
        for agent in ("claude", "codex", "gemini"):
            with self.subTest(agent=agent), TemporaryDirectory() as d:
                f = Path(d, "settings.json")
                f.write_text(json.dumps(mine, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
                self.assertTrue(hook.install(f, command="rw", agent=agent))
                text = f.read_text(encoding="utf-8")
                self.assertIn("echo caf\u00e9 \u2713", text)
                self.assertIn("caf\u00e9 \u2713 \u65e5\u672c", text)
                self.assertNotIn("\\u00e9", text)
                self.assertTrue(hook.uninstall(f, command="rw", agent=agent))
                self.assertEqual(f.read_text(encoding="utf-8"),
                                 json.dumps(mine, indent=2, ensure_ascii=False) + "\n")


class TestCli(unittest.TestCase):
    def test_uninstall_cli_per_agent_and_history_stays(self):
        with TemporaryDirectory() as d:
            here = os.getcwd()
            os.chdir(d)
            try:
                store = Path(d, ".rewindagents")
                store.mkdir()
                Path(store, "log.jsonl").write_text("{}\n", newline="")
                for agent, path in (("cursor", ".cursor/hooks.json"), ("codex", ".codex/hooks.json"),
                                    ("claude", ".claude/settings.json")):
                    self.assertEqual(cli("uninstall", "--agent", agent),
                                     (0, "not installed in %s; left unchanged\n" % path))
                    self.assertFalse(Path(d, path).exists())
                    self.assertEqual(cli("install", "--agent", agent)[0], 0)
                    self.assertEqual(cli("uninstall", "--agent", agent), (0, "removed from %s\n" % path))
                    self.assertEqual(cli("uninstall", "--agent", agent),
                                     (0, "not installed in %s; left unchanged\n" % path))
                self.assertEqual(cli("install", "--settings", "u/s.json")[0], 0)
                self.assertEqual(cli("uninstall", "--settings", "u/s.json"), (0, "removed from u/s.json\n"))
                self.assertEqual(Path(store, "log.jsonl").read_text(), "{}\n", ".rewindagents/ untouched")
            finally:
                os.chdir(here)

    def test_uninstall_names_another_rewindagents_hook_and_the_command_that_removes_it(self):
        """Backlog 22: it said "not installed ...; left unchanged", exit 0, with a hook from another Python there."""
        from contextlib import redirect_stderr
        other = "/other/venv/bin/python3 -m rewindagents hook"   # never the hook command of this run
        with TemporaryDirectory() as d:
            here = os.getcwd()
            os.chdir(d)
            try:
                f = Path(d, ".claude", "settings.json")
                hook.install(f, command=other, agent="claude")
                before = f.read_bytes()
                for argv, fix in ((["uninstall"], "init --undo --agent claude"),
                                  (["uninstall", "--settings", ".claude/settings.json"], "init --undo --agent claude"),
                                  (["uninstall", "--settings", "elsewhere.json"], "delete that entry")):
                    if "elsewhere.json" in argv:
                        hook.install(Path(d, "elsewhere.json"), command=other, agent="claude")
                    with self.subTest(argv=argv):
                        err = io.StringIO()
                        with redirect_stderr(err):
                            code, out = cli(*argv)
                        self.assertEqual(code, 1, out + err.getvalue())
                        self.assertIn(f"holds another rewindagents hook ({other})", err.getvalue())
                        self.assertIn(fix, err.getvalue())
                        self.assertNotIn("not installed", out)
                self.assertEqual(f.read_bytes(), before)
            finally:
                os.chdir(here)

    def test_readme_gives_the_undo_line(self):
        readme = " ".join((ROOT / "README.md").read_text(encoding="utf-8").split())
        self.assertIn("rewindagents uninstall", readme)
        self.assertIn("never touches `.rewindagents/`", readme)



class TestMalformedConfig(unittest.TestCase):
    """Backlog 13: install/uninstall printed a Python traceback (AttributeError, JSONDecodeError) on a config
    file of the wrong shape; init reports the same files in one line."""

    BAD = {"hooks is a list": '{"hooks": []}', "bad JSON": "{bad",
           "entry is a string": '{"hooks": {"PreToolUse": ["x"]}}',
           "inner hooks is a string": '{"hooks": {"PreToolUse": [{"matcher": "*", "hooks": "x"}]}}'}

    def run_cli(self, d, *argv):
        import subprocess
        env = dict(os.environ, PYTHONPATH=str(SRC))
        return subprocess.run([sys.executable, "-m", "rewindagents", *argv], cwd=d, env=env,
                              capture_output=True, text=True, timeout=60)

    def test_install_and_uninstall_report_a_malformed_config_and_leave_it(self):
        for why, text in self.BAD.items():
            for cmd in ("install", "uninstall"):
                with self.subTest(why=why, cmd=cmd), TemporaryDirectory() as d:
                    f = Path(d, ".claude", "settings.json")
                    f.parent.mkdir()
                    f.write_bytes(text.encode())
                    p = self.run_cli(d, cmd)
                    self.assertEqual(p.returncode, 1, p.stderr)
                    self.assertNotIn("Traceback", p.stderr)
                    self.assertIn("settings.json", p.stderr)
                    self.assertIn("fix the file or move it aside", p.stderr)
                    self.assertEqual(f.read_bytes(), text.encode())

    def test_cursor_shape_entry_that_is_not_an_object(self):
        with TemporaryDirectory() as d:
            f = Path(d, ".cursor", "hooks.json")
            f.parent.mkdir()
            f.write_text('{"version": 1, "hooks": {"preToolUse": [7]}}')
            p = self.run_cli(d, "install", "--agent", "cursor")
            self.assertEqual(p.returncode, 1, p.stderr)
            self.assertIn("'hooks.preToolUse' entry 1 is not an object", p.stderr)


if __name__ == "__main__":
    unittest.main()
