"""`history FILE`: one file's timeline -- created / modified / deleted, by step, in order."""
import io
import sys
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory

SRC = Path(__file__).resolve().parent.parent / "src"
sys.path.insert(0, str(SRC))

from rewindagents import history, hook  # noqa: E402
from rewindagents.cli import main  # noqa: E402


class Agent:
    def __init__(self, cwd, session="s1"):
        self.cwd, self.session = Path(cwd), session

    def _p(self, event, tool, tool_input, response=None):
        p = {"session_id": self.session, "cwd": str(self.cwd), "hook_event_name": event,
             "tool_name": tool, "tool_input": tool_input}
        if response is not None:
            p["tool_response"] = response
        return p

    def write(self, name, text):
        inp = {"file_path": str(self.cwd / name), "content": text}
        hook.handle(self._p("PreToolUse", "Write", inp))
        (self.cwd / name).parent.mkdir(parents=True, exist_ok=True)
        (self.cwd / name).write_text(text)
        hook.handle(self._p("PostToolUse", "Write", inp, {"ok": True}))

    def bash(self, command, action=None):
        inp = {"command": command}
        hook.handle(self._p("PreToolUse", "Bash", inp))
        if action:
            action(self.cwd)
        hook.handle(self._p("PostToolUse", "Bash", inp, {"stdout": ""}))

    @property
    def log(self):
        return self.cwd / ".rewindagents" / "log.jsonl"


def cli(*args):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = main(list(args))
    return code, out.getvalue(), err.getvalue()


class TestHistory(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.d = Path(self.tmp.name)
        self.a = Agent(self.d)
        self.a.write("app.py", "v1")                                   # step 1: created
        self.a.write("other.py", "x")                                  # step 2: unrelated
        self.a.write("app.py", "v2")                                   # step 3: modified
        self.a.bash("rm app.py", action=lambda d: (d / "app.py").unlink())   # step 4: deleted

    def tearDown(self):
        self.tmp.cleanup()

    def test_history_lists_create_modify_delete_in_order(self):
        rows, target = history.file_history(self.a.log, str(self.d / "app.py"))
        self.assertEqual(target, str((self.d / "app.py").resolve()))
        self.assertEqual([(r["step"], r["change"]) for r in rows],
                         [(1, "created"), (3, "modified"), (4, "deleted")])

    def test_unrelated_file_is_not_in_another_files_history(self):
        rows, _ = history.file_history(self.a.log, str(self.d / "other.py"))
        self.assertEqual([(r["step"], r["change"]) for r in rows], [(2, "created")])

    def test_cli_history_prints_the_timeline_and_a_restore_hint(self):
        code, out, _ = cli("--log", str(self.a.log), "history", str(self.d / "app.py"))
        self.assertEqual(code, 0)
        self.assertIn("created", out)
        self.assertIn("deleted", out)
        self.assertIn("--only", out)       # tells the user how to put a version back

    def test_cli_history_of_untouched_file_exits_one(self):
        code, _, _ = cli("--log", str(self.a.log), "history", str(self.d / "never.py"))
        self.assertEqual(code, 1)



class TestHistoryAcrossSessions(unittest.TestCase):
    """Each agent chat is a new session. history used to read only the newest one, so after any new chat it
    said the agent never touched a file it had changed twice."""

    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.d = Path(self.tmp.name)
        Agent(self.d, "sess-aaa").write("app.py", "v1")             # sess-aaa step 1
        Agent(self.d, "sess-aaa").write("app.py", "v2")             # sess-aaa step 2
        Agent(self.d, "sess-bbb").write("app.py", "v3")             # sess-bbb step 1
        Agent(self.d, "sess-ccc").bash("echo hi")                   # newest session: changes nothing
        self.log = self.d / ".rewindagents" / "log.jsonl"

    def tearDown(self):
        self.tmp.cleanup()

    def test_history_lists_every_session_oldest_first(self):
        rows, _ = history.file_history(self.log, str(self.d / "app.py"))
        self.assertEqual([(r["session"], r["step"], r["change"]) for r in rows],
                         [("sess-aaa", 1, "created"), ("sess-aaa", 2, "modified"), ("sess-bbb", 1, "modified")])

    def test_cli_names_the_sessions(self):
        code, out, _ = cli("--log", str(self.log), "history", str(self.d / "app.py"))
        self.assertEqual(code, 0)
        self.assertIn("3 changes across 2 sessions", out)
        self.assertIn("sess-aaa step   1", out)
        self.assertIn("sess-bbb step   1", out)
        self.assertIn("rewind 0 --only app.py --session sess-aaa", out)

    def test_session_option_still_narrows_it(self):
        code, out, _ = cli("--log", str(self.log), "history", str(self.d / "app.py"), "--session", "sess-bbb")
        self.assertEqual(code, 0)
        self.assertIn("1 change in session sess-bbb", out)
        code, out, _ = cli("--log", str(self.log), "history", str(self.d / "app.py"), "--session", "sess-ccc")
        self.assertEqual(code, 1)
        self.assertIn("in session sess-ccc", out)
class TestTooBigToCheckpoint(unittest.TestCase):
    """A file over the hook's size limit (hook.MAX_CHECKPOINT_BYTES, 20 MB) is recorded with "skipped" and no
    hash. history read a file that GREW past the limit as "deleted" (its after-entry has no "after" hash, which
    it took for an absent file), and a big file the agent created the same way; the "too big" branch had no
    test. The limit is lowered here so the files stay small."""

    def test_a_file_that_grows_past_the_limit_is_changed_not_deleted(self):
        from unittest.mock import patch
        with TemporaryDirectory() as t:
            d = Path(t)
            a = Agent(d)
            a.write("big.bin", "x" * 10)                                   # step 1: created, copied
            with patch.object(hook, "MAX_CHECKPOINT_BYTES", 16):
                a.write("big.bin", "y" * 64)                               # step 2: grows past the limit
                a.write("big.bin", "z" * 64)                               # step 3: big before and after
                a.write("new.bin", "n" * 64)                               # step 4: created big
            rows, _ = history.file_history(a.log, str(d / "big.bin"))
            self.assertEqual([(r["step"], r["change"]) for r in rows],
                             [(1, "created"), (2, "changed (too big to checkpoint)"),
                              (3, "changed (too big to checkpoint)")])
            rows, _ = history.file_history(a.log, str(d / "new.bin"))
            self.assertEqual([(r["step"], r["change"]) for r in rows], [(4, "created (too big to checkpoint)")])
            code, out, _ = cli("--log", str(a.log), "history", str(d / "big.bin"))
            self.assertEqual(code, 0)
            self.assertRegex(out, r"step +3 +changed \(too big to checkpoint\)")


class TestNoMatchSaysWhereToLook(unittest.TestCase):
    """`history nope.py` said "never ... in this session" without naming it, and `history src` (a directory)
    said the same although steps changed src/util.py. Each agent chat is a new session, so the line must name
    the session and point at the others."""

    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.d = Path(self.tmp.name).resolve()
        a = Agent(self.d, "sess-aaa")
        a.write("src/util.py", "x\n")
        Agent(self.d, "sess-bbb").bash("echo hi")
        self.log = str(a.log)

    def tearDown(self):
        self.tmp.cleanup()

    def test_names_the_session_and_the_other_sessions(self):
        code, out, _ = cli("--log", self.log, "history", str(self.d / "nope.py"), "--session", "sess-bbb")
        self.assertEqual(code, 1)
        self.assertIn("never created, changed or deleted nope.py in session sess-bbb", out)
        self.assertIn("the log has 1 other session", out)
        self.assertIn("sessions --grep nope.py", out)

    def test_without_session_it_says_no_session_changed_it(self):
        code, out, _ = cli("--log", self.log, "history", str(self.d / "nope.py"))
        self.assertEqual(code, 1)
        self.assertIn("never created, changed or deleted nope.py in any recorded session", out)
        self.assertNotIn("other session", out)                        # every session was searched already
        code, out, _ = cli("--log", self.log, "history", str(self.d / "src"))
        self.assertIn("    src/util.py", out)                         # found in sess-aaa, not the newest

    def test_a_directory_lists_the_files_under_it_that_have_history(self):
        code, out, _ = cli("--log", self.log, "history", str(self.d / "src"), "--session", "sess-aaa")
        self.assertEqual(code, 1)
        self.assertIn("src is a directory", out)
        self.assertIn("    src/util.py", out)
        self.assertIn("history FILE", out)


if __name__ == "__main__":
    unittest.main()
