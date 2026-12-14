"""`undo` / `redo`: the no-step-numbers front door over rewind. These prove the thing a panicking user
needs -- `undo` takes back the agent's last change, `undo N` the last N, repeated `undo` walks back through
the agent's work (never flip-flops with its own records), a Read/test-run in between is skipped, `redo`
reverses it, and a hand edit is protected."""
import io
import re
import shlex
import sys
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory

SRC = Path(__file__).resolve().parent.parent / "src"
sys.path.insert(0, str(SRC))

from rewindagents import hook, rewind, verify  # noqa: E402
from rewindagents.cli import main  # noqa: E402


class Agent:
    """Drives the real hook the way Claude Code does: pre record, the change, post record."""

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


def preview_hint(out):
    """The arguments of the command a dry run says to run for real (`run `...` without --dry-run`)."""
    m = re.search(r"run `([^`]+)` without --dry-run", out)
    assert m, f"no run-it-for-real hint in:\n{out}"
    words = shlex.split(m.group(1))
    return words[words.index("rewindagents") + 1:]     # drop `rewindagents` / `python3 -m rewindagents`


class TestUndo(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.d = Path(self.tmp.name)
        self.a = Agent(self.d)
        self.a.write("app.py", "v1")        # step 1
        self.a.write("app.py", "v2")        # step 2
        self.a.write("new.py", "junk")      # step 3: creates a file
        self.a.write("app.py", "wrecked")   # step 4

    def tearDown(self):
        self.tmp.cleanup()

    def _log_args(self):
        # every cli() call must point at this project's log (there is no cwd-based discovery in the test)
        return ("--log", str(self.a.log))

    def undo(self, *extra):
        return cli(*self._log_args(), "undo", *extra)

    def redo(self, *extra):
        return cli(*self._log_args(), "redo", *extra)

    def test_bare_undo_takes_back_the_last_change(self):
        code, out, _ = self.undo()
        self.assertEqual(code, 0)
        self.assertEqual((self.d / "app.py").read_text(), "v2")   # step 4's wreck is gone
        self.assertTrue((self.d / "new.py").exists())             # step 3 is untouched
        self.assertIn("reverse this with:", out)                  # the reverse is advertised
        self.assertTrue(verify(self.a.log)[0])

    def test_undo_n_takes_back_the_last_n_changes(self):
        code, _, _ = self.undo("2")
        self.assertEqual(code, 0)
        self.assertEqual((self.d / "app.py").read_text(), "v2")
        self.assertFalse((self.d / "new.py").exists())            # step 3 (new.py) also taken back

    def test_undo_all_returns_to_pristine(self):
        code, _, _ = self.undo("--all")
        self.assertEqual(code, 0)
        self.assertFalse((self.d / "app.py").exists())
        self.assertFalse((self.d / "new.py").exists())

    def test_repeated_undo_walks_back_and_never_flip_flops(self):
        self.undo()                                               # -> app.py v2, new.py present
        self.assertEqual((self.d / "app.py").read_text(), "v2")
        self.undo()                                               # -> takes back step 3, not the undo
        self.assertEqual((self.d / "app.py").read_text(), "v2")
        self.assertFalse((self.d / "new.py").exists())
        self.undo()                                               # -> app.py v1
        self.assertEqual((self.d / "app.py").read_text(), "v1")
        self.undo()                                               # -> pristine
        self.assertFalse((self.d / "app.py").exists())
        code, _, err = self.undo()                                # -> nothing left
        self.assertEqual(code, 1)
        self.assertIn("nothing to undo", err)
        self.assertTrue(verify(self.a.log)[0])

    def test_undo_skips_a_step_that_changed_no_file(self):
        with TemporaryDirectory() as d:
            a = Agent(d)
            a.write("app.py", "good")       # step 1: a real change
            a.bash("pytest", action=None)   # step 2: runs, changes nothing -> no checkpoints
            code, _, _ = cli("--log", str(a.log), "undo")
            self.assertEqual(code, 0)
            self.assertFalse((Path(d) / "app.py").exists())   # undo reached past the test run to the write

    def test_redo_reverses_the_last_undo(self):
        self.undo()
        self.assertEqual((self.d / "app.py").read_text(), "v2")
        code, out, _ = self.redo()
        self.assertEqual(code, 0)
        self.assertEqual((self.d / "app.py").read_text(), "wrecked")
        self.assertTrue((self.d / "new.py").exists())
        self.assertTrue(verify(self.a.log)[0])

    def test_a_second_redo_does_not_reverse_the_first(self):
        # undo, redo, redo used to flip-flop: the second redo took the first redo for an undo and reversed it
        self.undo()
        self.assertEqual((self.d / "app.py").read_text(), "v2")
        code, _, _ = self.redo()
        self.assertEqual(code, 0)
        self.assertEqual((self.d / "app.py").read_text(), "wrecked")
        code, _, err = self.redo()
        self.assertEqual(code, 1)
        self.assertIn("nothing to redo -- the last undo was already redone", err)
        self.assertEqual((self.d / "app.py").read_text(), "wrecked")       # unchanged
        code, _, _ = self.undo()                                            # undo still works after a redo
        self.assertEqual(code, 0)
        self.assertEqual((self.d / "app.py").read_text(), "v2")
        code, _, _ = self.redo()                                            # and that undo can be redone
        self.assertEqual(code, 0)
        self.assertEqual((self.d / "app.py").read_text(), "wrecked")
        self.assertTrue(verify(self.a.log)[0])

    def test_undo_right_after_a_revert_reverses_the_revert(self):
        # steps 1 f.txt a->A, 2 g.txt, 3 f.txt h->H; `revert 1` leaves "a ... H". `undo` used to aim at the
        # step before the agent's last change (step 2) and rewind past the revert too: f.txt became "A ... h",
        # undoing step 3 AND silently putting step 1's change back. Undo undoes the last action: the revert.
        with TemporaryDirectory() as d:
            d = Path(d)
            (d / "f.txt").write_text("a\nmiddle\nh\n")
            a = Agent(d)
            a.write("f.txt", "A\nmiddle\nh\n")        # step 1
            a.write("g.txt", "g\n")                    # step 2
            a.write("f.txt", "A\nmiddle\nH\n")        # step 3
            L = ("--log", str(a.log))
            code, _, err = cli(*L, "revert", "1")      # step 4
            self.assertEqual(code, 0, err)
            self.assertEqual((d / "f.txt").read_text(), "a\nmiddle\nH\n")
            code, out, err = cli(*L, "undo", "-n")
            self.assertEqual(code, 0, err)
            self.assertIn("undo the revert of step 1", out)
            code, out, err = cli(*L, "undo")
            self.assertEqual(code, 0, err)
            self.assertEqual((d / "f.txt").read_text(), "A\nmiddle\nH\n")   # as before the revert
            self.assertEqual((d / "g.txt").read_text(), "g\n")
            code, _, _ = cli(*L, "redo")                                        # redo re-applies the revert
            self.assertEqual(code, 0)
            self.assertEqual((d / "f.txt").read_text(), "a\nmiddle\nH\n")
            cli(*L, "undo")                                                     # the revert again
            code, _, _ = cli(*L, "undo")                                        # then the agent's step 3
            self.assertEqual(code, 0)
            self.assertEqual((d / "f.txt").read_text(), "A\nmiddle\nh\n")
            self.assertTrue((d / "g.txt").exists())
            self.assertTrue(verify(a.log)[0])

    def test_undo_after_undo_only_moves_one_file_one_step(self):
        # steps 1 a 1->2, 2 b 1->2, 3 a 2->3, 4 b 2->3. `undo --only a.txt` (a=2), then plain `undo` used to
        # take b from 3 to 1 -- undoing steps 2 and 4 as "the agent's last change" -- because the --only
        # undo moved the cursor for every file.
        with TemporaryDirectory() as d:
            d = Path(d)
            (d / "a.txt").write_text("1")
            (d / "b.txt").write_text("1")
            ag = Agent(d)
            ag.write("a.txt", "2")
            ag.write("b.txt", "2")
            ag.write("a.txt", "3")
            ag.write("b.txt", "3")
            L = ("--log", str(ag.log))
            code, out, _ = cli(*L, "undo", "--only", str(d / "a.txt"))
            self.assertEqual(code, 0)
            self.assertEqual(((d / "a.txt").read_text(), (d / "b.txt").read_text()), ("2", "3"))
            self.assertIn("a.txt now as after step 2", out)          # not "now at step 2" for every file
            code, out, _ = cli(*L, "undo", "-n")
            self.assertEqual(code, 0)
            self.assertIn("b.txt", out)
            self.assertNotIn("a.txt", out.split("this is a preview")[0])
            code, _, _ = cli(*L, "undo")
            self.assertEqual(code, 0)
            self.assertEqual(((d / "a.txt").read_text(), (d / "b.txt").read_text()), ("2", "2"))
            cli(*L, "undo")                                          # step 2: b 2 -> 1
            self.assertEqual(((d / "a.txt").read_text(), (d / "b.txt").read_text()), ("2", "1"))
            cli(*L, "undo")                                          # step 1: a 2 -> 1
            self.assertEqual(((d / "a.txt").read_text(), (d / "b.txt").read_text()), ("1", "1"))
            code, _, err = cli(*L, "undo")
            self.assertEqual(code, 1)
            self.assertIn("nothing to undo", err)
            code, _, _ = cli(*L, "redo")                             # redo reverses the last undo only
            self.assertEqual(code, 0)
            self.assertEqual(((d / "a.txt").read_text(), (d / "b.txt").read_text()), ("2", "1"))
            self.assertTrue(verify(ag.log)[0])

    def test_redo_with_nothing_to_redo_exits_one(self):
        code, _, err = self.redo()
        self.assertEqual(code, 1)
        self.assertIn("nothing to redo", err)

    def test_dry_run_changes_nothing(self):
        before = self.a.log.read_text()
        code, out, _ = self.undo("-n")
        self.assertEqual((self.d / "app.py").read_text(), "wrecked")
        self.assertEqual(self.a.log.read_text(), before)
        self.assertIn("preview", out)

    def test_undo_refuses_over_a_hand_edit_then_force_wins(self):
        (self.d / "app.py").write_text("mine")          # the human edits after the agent
        code, _, err = self.undo()
        self.assertEqual(code, 1)
        self.assertIn("refused", err)
        self.assertEqual((self.d / "app.py").read_text(), "mine")   # nothing was overwritten
        code, _, _ = self.undo("--force")
        self.assertEqual(code, 0)
        self.assertEqual((self.d / "app.py").read_text(), "v2")

    def test_only_restricts_to_one_file(self):
        # --only resolves against the process cwd (here the repo root), so pass the file's full path
        code, _, _ = self.undo("--all", "--only", str(self.d / "new.py"))
        self.assertEqual(code, 0)
        self.assertFalse((self.d / "new.py").exists())
        self.assertEqual((self.d / "app.py").read_text(), "wrecked")   # app.py left alone

    def test_preview_hint_keeps_every_argument(self):
        # `undo 2 -n` used to say "run `rewindagents undo` without --dry-run", which undoes only ONE change.
        # The hint, run as printed, must do exactly what the preview showed.
        for extra in (("2",), ("--all",), ("--only", str(self.d / "new.py")), ("--session", "s1", "3")):
            with self.subTest(extra=extra):
                code, preview, _ = self.undo(*extra, "-n")
                self.assertEqual(code, 0)
                again = preview_hint(preview)
                self.assertEqual(cli(*again, "-n")[1], preview)        # same plan, word for word

    def test_preview_hint_run_as_printed_does_what_the_preview_showed(self):
        _, preview, _ = self.undo("2", "-n")
        self.assertIn("would put back 2 files", preview)
        code, _, _ = cli(*preview_hint(preview))
        self.assertEqual(code, 0)
        self.assertEqual((self.d / "app.py").read_text(), "v2")       # step 4 taken back
        self.assertFalse((self.d / "new.py").exists())                # and step 3, as previewed

    def test_preview_hint_quotes_a_path_with_a_space(self):
        self.a.write("my notes.txt", "agent text")
        _, preview, _ = self.undo("--only", str(self.d / "my notes.txt"), "-n")
        self.assertEqual(preview_hint(preview)[-2:], ["--only", str(self.d / "my notes.txt")])

    def test_redo_preview_hint_keeps_session_and_force(self):
        self.undo()
        code, preview, _ = self.redo("--session", "s1", "-n")
        self.assertEqual(code, 0)
        again = preview_hint(preview)
        self.assertIn("--session", again)
        self.assertEqual(cli(*again, "-n")[1], preview)

    def test_preview_says_why_a_real_undo_would_refuse(self):
        # `undo -n` used to exit 1 listing only "put back app.py"; the real undo then refused over the hand edit
        (self.d / "app.py").write_text("mine")
        code, out, _ = self.undo("-n")
        self.assertEqual(code, 1)
        self.assertIn("WARNING", out)
        self.assertIn("app.py: changed outside any recorded step", out)
        self.assertIn("a real undo refuses this unless you add --force", out)
        self.assertEqual((self.d / "app.py").read_text(), "mine")
        code, out, _ = self.undo("-n", "--force")
        self.assertEqual(code, 0)
        self.assertIn("app.py: changed outside any recorded step", out)   # still shown: it will be overwritten
        self.assertNotIn("refuses", out)

    def test_redo_preview_says_why_a_real_redo_would_refuse(self):
        self.undo()
        (self.d / "app.py").write_text("mine")
        code, out, _ = self.redo("-n")
        self.assertEqual(code, 1)
        self.assertIn("app.py: changed outside any recorded step", out)
        self.assertIn("a real redo refuses this", out)

    def test_undo_and_redo_skip_a_newer_session_that_changed_nothing(self):
        # a new agent chat that only ran a command is the newest session; undo used to say "nothing to undo"
        Agent(self.d, session="s2").bash("pytest")
        code, out, err = self.undo()
        self.assertEqual(code, 0, err)
        self.assertEqual((self.d / "app.py").read_text(), "v2")    # s1's last change taken back
        self.assertIn("session s1", out)
        self.assertIn("newest session, s2", out)
        Agent(self.d, session="s3").bash("ls")                     # another read-only chat
        code, out, err = self.redo()
        self.assertEqual(code, 0, err)
        self.assertEqual((self.d / "app.py").read_text(), "wrecked")
        self.assertTrue(verify(self.a.log)[0])

    def test_undo_session_option_still_wins(self):
        Agent(self.d, session="s2").bash("pytest")
        code, _, err = self.undo("--session", "s2")
        self.assertEqual(code, 1)
        self.assertIn("nothing to undo", err)
        self.assertEqual((self.d / "app.py").read_text(), "wrecked")

    def test_undo_takes_the_newest_session_that_changed_something(self):
        Agent(self.d, session="s2").write("other.py", "from s2")
        code, out, _ = self.undo()
        self.assertEqual(code, 0)
        self.assertFalse((self.d / "other.py").exists())           # s2's own change, not s1's
        self.assertEqual((self.d / "app.py").read_text(), "wrecked")
        self.assertNotIn("newest session", out)

    def test_nothing_recorded_yet_exits_one(self):
        with TemporaryDirectory() as d:
            log = Path(d) / ".rewindagents" / "log.jsonl"
            log.parent.mkdir(parents=True)
            log.write_text("")
            code, _, err = cli("--log", str(log), "undo")
            self.assertEqual(code, 1)


if __name__ == "__main__":
    unittest.main()
