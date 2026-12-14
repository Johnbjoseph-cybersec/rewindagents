"""Marks: bookmarks in time. `mark NAME` labels the current point; `rewind-to NAME` jumps back to it with
every `rewind` safety check; `marks`/`unmark` manage them. Proven through the real hook."""
import io
import json
import re
import shlex
import sys
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory

SRC = Path(__file__).resolve().parent.parent / "src"
sys.path.insert(0, str(SRC))

from rewindagents import hook, marks, verify  # noqa: E402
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

    @property
    def log(self):
        return self.cwd / ".rewindagents" / "log.jsonl"


def cli(*args):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = main(list(args))
    return code, out.getvalue(), err.getvalue()


class TestMarks(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.d = Path(self.tmp.name)
        self.a = Agent(self.d)
        self.a.write("app.py", "safe")      # step 1

    def tearDown(self):
        self.tmp.cleanup()

    def L(self):
        return ("--log", str(self.a.log))

    def test_mark_then_rewind_to_returns_to_the_marked_state(self):
        code, out, _ = cli(*self.L(), "mark", "before-refactor")
        self.assertEqual(code, 0)
        self.assertIn("rewind-to before-refactor", out)
        self.a.write("app.py", "refactored-and-broken")   # step 2: the risky work
        self.a.write("extra.py", "junk")                  # step 3
        code, out, _ = cli(*self.L(), "rewind-to", "before-refactor")
        self.assertEqual(code, 0)
        self.assertEqual((self.d / "app.py").read_text(), "safe")
        self.assertFalse((self.d / "extra.py").exists())

    def test_mark_captures_a_fixed_step_that_later_work_does_not_move(self):
        cli(*self.L(), "mark", "here")
        m = marks.get(self.a.log, "here")
        self.assertEqual(m["step"], 1)
        self.a.write("app.py", "more")
        self.a.write("app.py", "yet more")
        self.assertEqual(marks.get(self.a.log, "here")["step"], 1)   # unchanged by new steps

    def test_marks_lists_and_unmark_removes(self):
        cli(*self.L(), "mark", "one")
        cli(*self.L(), "mark", "two")
        code, out, _ = cli(*self.L(), "marks")
        self.assertEqual(code, 0)
        self.assertIn("one", out)
        self.assertIn("two", out)
        code, _, _ = cli(*self.L(), "unmark", "one")
        self.assertEqual(code, 0)
        _, out, _ = cli(*self.L(), "marks")
        self.assertNotIn("one ", out)
        self.assertIn("two", out)

    def test_rewind_to_unknown_mark_exits_one_and_lists_marks(self):
        # README exit codes: a name that matches nothing exits 1 (2 is for what cannot be parsed)
        cli(*self.L(), "mark", "real")
        code, _, err = cli(*self.L(), "rewind-to", "typo")
        self.assertEqual(code, 1)
        self.assertIn("no mark named 'typo'", err)
        self.assertIn("real", err)

    def test_a_bare_number_is_rejected_as_a_mark_name(self):
        code, _, err = cli(*self.L(), "mark", "3")
        self.assertEqual(code, 2)
        self.assertIn("not a usable mark name", err)

    def test_rewind_to_then_redo_reverses_the_jump(self):
        cli(*self.L(), "mark", "pin")
        self.a.write("app.py", "changed")
        cli(*self.L(), "rewind-to", "pin")
        self.assertEqual((self.d / "app.py").read_text(), "safe")
        code, _, _ = cli(*self.L(), "redo")
        self.assertEqual(code, 0)
        self.assertEqual((self.d / "app.py").read_text(), "changed")
        self.assertTrue(verify(self.a.log)[0])

    def test_rewind_to_refuses_over_a_hand_edit(self):
        cli(*self.L(), "mark", "pin")
        self.a.write("app.py", "agent-change")
        (self.d / "app.py").write_text("my own edit")      # human edits after the agent
        code, _, err = cli(*self.L(), "rewind-to", "pin")
        self.assertEqual(code, 1)
        self.assertIn("refused", err)
        self.assertEqual((self.d / "app.py").read_text(), "my own edit")

    def test_rewind_to_preview_hint_names_the_mark(self):
        # it used to print "run `rewindagents rewind-to` without --dry-run", which is a parse error (no NAME)
        cli(*self.L(), "mark", "pin")
        self.a.write("app.py", "changed")
        self.a.write("other.py", "new")
        code, preview, _ = cli(*self.L(), "rewind-to", "pin", "--only", str(self.d / "app.py"), "-n")
        self.assertEqual(code, 0)
        m = re.search(r"run `([^`]+)` without --dry-run", preview)
        self.assertTrue(m, preview)
        words = shlex.split(m.group(1))
        again = words[words.index("rewindagents") + 1:]
        self.assertEqual(cli(*again, "-n")[1], preview)
        code, _, _ = cli(*again)
        self.assertEqual(code, 0)
        self.assertEqual((self.d / "app.py").read_text(), "safe")
        self.assertTrue((self.d / "other.py").exists())               # --only kept

    def test_rewind_to_preview_says_why_a_real_jump_would_refuse(self):
        cli(*self.L(), "mark", "pin")
        self.a.write("app.py", "agent-change")
        (self.d / "app.py").write_text("my own edit")
        code, out, _ = cli(*self.L(), "rewind-to", "pin", "-n")
        self.assertEqual(code, 1)
        self.assertIn("app.py: changed outside any recorded step", out)
        self.assertIn("a real rewind-to refuses this unless you add --force", out)

    def test_mark_with_nothing_recorded_exits_two(self):
        with TemporaryDirectory() as d:
            log = Path(d) / ".rewindagents" / "log.jsonl"
            log.parent.mkdir(parents=True)
            log.write_text("")
            code, _, err = cli("--log", str(log), "mark", "x")
            self.assertEqual(code, 2)

    def test_a_damaged_marks_file_is_never_overwritten(self):
        cli(*self.L(), "mark", "first")
        cli(*self.L(), "mark", "second")
        f = self.d / ".rewindagents" / "marks.json"
        f.write_bytes(f.read_bytes()[:-3])                   # torn: both marks are still in the bytes
        damaged = f.read_bytes()
        code, _, err = cli(*self.L(), "mark", "third")
        self.assertEqual(code, 1)
        self.assertIn("marks.json", err)
        self.assertIn("nothing was changed", err)
        self.assertEqual(f.read_bytes(), damaged)            # not replaced by a file holding only 'third'
        self.assertEqual(cli(*self.L(), "unmark", "first")[0], 1)
        self.assertEqual(f.read_bytes(), damaged)
        code, out, err = cli(*self.L(), "marks")               # not "no marks yet"
        self.assertEqual(code, 1)
        self.assertNotIn("no marks yet", out)
        self.assertIn("marks.json", err)
        code, _, err = cli(*self.L(), "rewind-to", "first")
        self.assertEqual(code, 1)
        self.assertIn("marks.json", err)

    def test_status_warns_about_a_damaged_marks_file(self):
        (self.d / ".rewindagents" / "marks.json").write_text("[1, 2")
        code, out, _ = cli(*self.L(), "status")
        self.assertEqual(code, 1)
        self.assertIn("marks.json", out)

    def test_mark_refuses_an_existing_name_and_force_moves_it(self):
        cli(*self.L(), "mark", "before")                     # at step 1
        self.a.write("app.py", "later")                      # step 2
        code, out, err = cli(*self.L(), "mark", "before")
        self.assertEqual(code, 1)
        self.assertEqual(out, "")
        self.assertIn("already exists (step 1", err)
        self.assertIn("mark --force before", err)
        self.assertEqual(marks.get(self.a.log, "before")["step"], 1)   # the first point is kept
        code, out, _ = cli(*self.L(), "mark", "--force", "before")
        self.assertEqual(code, 0)
        self.assertIn("moved mark 'before' from step 1", out)
        self.assertEqual(marks.get(self.a.log, "before")["step"], 2)

    def test_unmark_of_an_unknown_name_lists_the_marks(self):
        cli(*self.L(), "mark", "keep")
        code, _, err = cli(*self.L(), "unmark", "nope")
        self.assertNotEqual(code, 0)
        self.assertIn("marks: keep", err)

    def test_rewind_to_covers_a_session_that_started_after_the_mark(self):
        (self.d / "app.py").write_text("safe")
        cli(*self.L(), "mark", "m2")                         # session s1, step 1
        b = Agent(self.d, session="s2")                       # a new agent chat: a new session id
        b.write("new.py", "junk")
        b.write("app.py", "broken")
        code, out, err = cli(*self.L(), "rewind-to", "m2", "-n")
        self.assertEqual(code, 0, err)
        self.assertIn("new.py", out)
        self.assertIn("app.py", out)
        self.assertEqual((self.d / "app.py").read_text(), "broken")   # a preview changes nothing
        code, out, err = cli(*self.L(), "rewind-to", "m2")
        self.assertEqual(code, 0, err)
        self.assertIn("s2", out)
        self.assertEqual((self.d / "app.py").read_text(), "safe")
        self.assertFalse((self.d / "new.py").exists())
        code, _, err = cli(*self.L(), "redo")                 # and the jump can be reversed
        self.assertEqual(code, 0, err)
        self.assertEqual((self.d / "app.py").read_text(), "broken")
        self.assertEqual((self.d / "new.py").read_text(), "junk")

    def test_rewind_to_still_refuses_a_hand_edit_made_after_another_session(self):
        cli(*self.L(), "mark", "m")
        Agent(self.d, session="s2").write("app.py", "agent")
        (self.d / "app.py").write_text("my own edit")
        code, _, err = cli(*self.L(), "rewind-to", "m")
        self.assertEqual(code, 1)
        self.assertIn("refused", err)
        self.assertEqual((self.d / "app.py").read_text(), "my own edit")

    def test_a_mark_made_before_seq_was_stored_is_placed_by_its_head(self):
        cli(*self.L(), "mark", "old")
        f = self.d / ".rewindagents" / "marks.json"
        data = json.loads(f.read_text())
        del data["old"]["seq"]                                # as written by the first release of marks
        f.write_text(json.dumps(data))
        Agent(self.d, session="s2").write("x.py", "junk")
        self.assertEqual(cli(*self.L(), "rewind-to", "old")[0], 0)
        self.assertFalse((self.d / "x.py").exists())


if __name__ == "__main__":
    unittest.main()
