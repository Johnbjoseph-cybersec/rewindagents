"""`blame FILE[:LINE]`: which recorded step wrote each line, through the real hook."""
import io
import sys
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory

SRC = Path(__file__).resolve().parent.parent / "src"
sys.path.insert(0, str(SRC))

from rewindagents import blame, hook  # noqa: E402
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

    def bash(self, command, action):
        inp = {"command": command}
        hook.handle(self._p("PreToolUse", "Bash", inp))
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


def who(log, path):
    # write_text() writes "\r\n" on Windows; the attribution is what is tested, not the line ending
    return [(n, t.rstrip("\r\n")) for n, t in blame.blame(log, path)["lines"]]


class TestBlame(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.d = Path(self.tmp.name)
        self.a = Agent(self.d)

    def tearDown(self):
        self.tmp.cleanup()

    def f(self, name="app.py"):
        return str(self.d / name)

    def test_lines_are_credited_to_the_step_that_wrote_them(self):
        self.a.write("app.py", "a\nb\n")                     # step 1
        self.a.write("app.py", "a\nB\nc\n")                  # step 2
        self.assertEqual(who(self.a.log, self.f()), [(1, "a"), (2, "B"), (2, "c")])

    def test_lines_there_before_the_session_are_before(self):
        (self.d / "app.py").write_text("x\ny\n")
        self.a.write("app.py", "x\nY\n")                     # step 1
        self.assertEqual(who(self.a.log, self.f()), [(blame.BEFORE, "x"), (1, "Y")])

    def test_a_bash_edit_is_credited_to_the_bash_step(self):
        self.a.write("app.py", "one\ntwo\n")                 # step 1
        self.a.bash("sed -i s/two/TWO/ app.py", lambda d: (d / "app.py").write_text("one\nTWO\n"))   # step 2
        self.assertEqual(who(self.a.log, self.f()), [(1, "one"), (2, "TWO")])

    def test_a_line_changed_after_the_agent_is_by_hand(self):
        self.a.write("app.py", "a\n")                        # step 1
        with open(self.d / "app.py", "a") as fh:
            fh.write("mine\n")
        self.assertEqual(who(self.a.log, self.f()), [(1, "a"), (blame.HAND, "mine")])

    def test_undo_keeps_the_original_authors(self):
        self.a.write("app.py", "a\nb\n")                     # step 1
        self.a.write("app.py", "a\nWRECK\n")                 # step 2
        self.assertEqual(cli("--log", str(self.a.log), "undo")[0], 0)   # step 3: back to step 1's bytes
        self.assertEqual(who(self.a.log, self.f()), [(1, "a"), (1, "b")])

    def test_cli_file_line_explains_and_gives_revert(self):
        self.a.write("app.py", "a\nb\n")
        self.a.write("app.py", "a\nBUG\n")
        code, out, _ = cli("--log", str(self.a.log), "blame", self.f() + ":2")
        self.assertEqual(code, 0)
        self.assertIn("BUG", out)
        self.assertIn("step 2", out)
        self.assertIn("revert 2", out)
        self.assertIn("replay --step 2 --diff", out)

    def test_cli_whole_file_listing(self):
        self.a.write("app.py", "a\nb\n")
        code, out, _ = cli("--log", str(self.a.log), "blame", self.f())
        self.assertEqual(code, 0)
        self.assertIn("step 1", out)
        self.assertIn("| a", out)

    def test_cli_line_out_of_range_exits_two(self):
        self.a.write("app.py", "a\n")
        self.assertEqual(cli("--log", str(self.a.log), "blame", self.f() + ":9")[0], 2)

    def test_untouched_or_deleted_file_exits_one(self):
        self.a.write("app.py", "a\n")
        self.assertEqual(cli("--log", str(self.a.log), "blame", self.f("never.py"))[0], 1)
        self.a.bash("rm app.py", lambda d: (d / "app.py").unlink())
        self.assertEqual(cli("--log", str(self.a.log), "blame", self.f())[0], 1)

    def test_binary_file_is_refused(self):
        self.a.write("data.bin", "ok")
        (self.d / "data.bin").write_bytes(b"\x00\x01")
        self.a.bash("touch", lambda d: (d / "data.bin").write_bytes(b"\x00\x02"))
        code, _, err = cli("--log", str(self.a.log), "blame", self.f("data.bin"))
        self.assertEqual(code, 1)
        self.assertIn("not text", err)


    def test_lines_from_two_sessions_are_credited_to_each(self):
        # each agent chat is a new session; blame used to read only the newest, so after a chat that changed
        # nothing it said no recorded step changed the file
        Agent(self.d, "sess-aaa").write("app.py", "a\nb\n")          # sess-aaa step 1
        Agent(self.d, "sess-bbb").write("app.py", "a\nB\n")          # sess-bbb step 1
        Agent(self.d, "sess-ccc").bash("echo hi", lambda d: None)     # newest: changes nothing
        b = blame.blame(self.a.log, self.f())
        got = [(b["steps"][n]["session"], b["steps"][n]["step"], t.rstrip("\r\n")) for n, t in b["lines"]]
        self.assertEqual(got, [("sess-aaa", 1, "a"), ("sess-bbb", 1, "B")])
        code, out, _ = cli("--log", str(self.a.log), "blame", self.f() + ":1")
        self.assertEqual(code, 0)
        self.assertIn("written by sess-aaa step 1", out)
        self.assertIn("revert 1 --session sess-aaa", out)            # revert defaults to the newest session
        self.assertIn("replay --step 1 --diff --session sess-aaa", out)
        code, out, _ = cli("--log", str(self.a.log), "blame", self.f(), "--session", "sess-bbb")
        self.assertEqual(code, 0)
        self.assertIn("step 1", out)
        self.assertNotIn("sess-aaa", out)


class TestNoMatchSaysWhereToLook(unittest.TestCase):
    """`blame nope.py` said "`history nope.py` lists the steps that did" (there are none; and the hint had no
    command prefix) and named no session."""

    def test_names_the_session_the_command_and_the_other_sessions(self):
        with TemporaryDirectory() as t:
            d = Path(t).resolve()
            a = Agent(d, "sess-aaa")
            a.write("app.py", "a\n")
            Agent(d, "sess-bbb").bash("echo hi", lambda d: None)
            # blame reads every session by default, so the no-match path is the one asked for with --session
            code, _, err = cli("--log", str(a.log), "blame", str(d / "app.py"), "--session", "sess-bbb")
            self.assertEqual(code, 1)
            self.assertIn("no recorded step in session sess-bbb changed app.py", err)
            self.assertNotIn("lists the steps that did", err)
            self.assertIn("the log has 1 other session", err)
            self.assertIn("sessions --grep app.py", err)

    def test_no_session_searched_every_session(self):
        with TemporaryDirectory() as t:
            d = Path(t).resolve()
            a = Agent(d, "sess-aaa")
            a.write("app.py", "a\n")
            Agent(d, "sess-bbb").bash("echo hi", lambda d: None)
            code, _, err = cli("--log", str(a.log), "blame", str(d / "nope.py"))
            self.assertEqual(code, 1)
            self.assertIn("no recorded step in any recorded session changed nope.py", err)
            self.assertNotIn("other session", err)                    # every session was searched already


if __name__ == "__main__":
    unittest.main()
