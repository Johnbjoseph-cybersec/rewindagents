"""`guard`: protected files. The hook never blocks, but on a guarded change Claude Code gets a systemMessage
(to the user) and additionalContext (to the agent); other agents keep their fixed stdout reply and get the
warning on stderr. `guard --check` lists guarded files still changed; `undo --only FILE` takes back the last
change to that file."""
import io
import json
import os
import shutil
import subprocess
import sys
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory

SRC = Path(__file__).resolve().parent.parent / "src"
sys.path.insert(0, str(SRC))

from rewindagents import guard, hook  # noqa: E402
from rewindagents.cli import main  # noqa: E402


def cli(*args):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = main(list(args))
    return code, out.getvalue(), err.getvalue()


def run_hook(payload, agent="claude"):
    """The real entry point (`python -m rewindagents hook`), stdin -> stdout/stderr."""
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = hook.run(io.StringIO(json.dumps(payload)), agent=agent)
    return code, out.getvalue(), err.getvalue()


class Project:
    def __init__(self, d):
        self.d = Path(d)
        self.log = self.d / ".rewindagents" / "log.jsonl"

    def p(self, event, tool, inp, resp=None, session="s1"):
        x = {"session_id": session, "cwd": str(self.d), "hook_event_name": event, "tool_name": tool,
             "tool_input": inp}
        if resp is not None:
            x["tool_response"] = resp
        return x

    def write(self, name, text, agent="claude"):
        inp = {"file_path": str(self.d / name), "content": text}
        run_hook(self.p("PreToolUse", "Write", inp), agent)
        (self.d / name).parent.mkdir(parents=True, exist_ok=True)
        (self.d / name).write_text(text)
        return run_hook(self.p("PostToolUse", "Write", inp, {"ok": True}), agent)

    def bash(self, command, action, agent="claude", session="s1"):
        inp = {"command": command}
        run_hook(self.p("PreToolUse", "Bash", inp, session=session), agent)
        action(self.d)
        return run_hook(self.p("PostToolUse", "Bash", inp, {"stdout": ""}, session=session), agent)


class TestMatch(unittest.TestCase):
    def test_patterns(self):
        pats = [".env", "secrets/", "*.pem", "config"]
        self.assertEqual(guard.match(".env", pats), ".env")
        self.assertEqual(guard.match("secrets/db.txt", pats), "secrets/")
        self.assertEqual(guard.match("keys/server.pem", pats), "*.pem")
        self.assertEqual(guard.match("config/app.yml", pats), "config")   # a bare name covers a directory
        self.assertIsNone(guard.match("src/.env.example", pats))
        self.assertIsNone(guard.match("app.py", pats))

    def test_normalize_strips_dot_slash(self):
        self.assertEqual(guard.normalize("./.env"), ".env")


class TestGuardHook(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.pr = Project(self.tmp.name)
        (self.pr.d / ".env").write_text("KEY=original\n")
        self.pr.write("app.py", "v1")                          # step 1 (creates the log)
        code, _, _ = cli("--log", str(self.pr.log), "guard", ".env", "secrets/")
        self.assertEqual(code, 0)

    def tearDown(self):
        self.tmp.cleanup()

    def test_unguarded_change_prints_nothing_for_claude(self):
        code, out, err = self.pr.write("app.py", "v2")
        self.assertEqual((code, out), (0, ""))                 # no change to the normal contract

    def test_guarded_bash_change_warns_user_and_agent_in_claude_code(self):
        code, out, _ = self.pr.bash("echo KEY=leaked > .env", lambda d: (d / ".env").write_text("KEY=leaked\n"))
        self.assertEqual(code, 0)                               # never blocks
        reply = json.loads(out)
        self.assertIn(".env", reply["systemMessage"])
        self.assertIn("undo --only .env", reply["systemMessage"])
        self.assertEqual(reply["hookSpecificOutput"]["hookEventName"], "PostToolUse")
        self.assertIn("guarded", reply["hookSpecificOutput"]["additionalContext"])

    def test_guarded_write_into_a_guarded_directory_warns(self):
        code, out, _ = self.pr.write("secrets/token.txt", "abc")
        self.assertIn("secrets/token.txt", json.loads(out)["systemMessage"])

    def test_other_agents_keep_their_stdout_reply_and_get_stderr(self):
        code, out, err = self.pr.bash("echo x > .env", lambda d: (d / ".env").write_text("x\n"), agent="cursor")
        self.assertEqual(code, 0)
        self.assertEqual(out.strip(), "{}")                    # Cursor's documented post reply, unchanged
        self.assertIn("guarded file: .env", err)

    def test_check_lists_the_guarded_file_and_undo_only_puts_it_back(self):
        self.pr.bash("echo KEY=leaked > .env", lambda d: (d / ".env").write_text("KEY=leaked\n"))
        self.pr.write("app.py", "v2")                           # a later, unrelated change
        code, out, _ = cli("--log", str(self.pr.log), "guard", "--check")
        self.assertEqual(code, 1)
        self.assertIn(".env", out)
        code, _, _ = cli("--log", str(self.pr.log), "undo", "--only", str(self.pr.d / ".env"))
        self.assertEqual(code, 0)
        self.assertEqual((self.pr.d / ".env").read_text(), "KEY=original\n")
        self.assertEqual((self.pr.d / "app.py").read_text(), "v2")   # the later change is kept
        code, out, _ = cli("--log", str(self.pr.log), "guard", "--check")
        self.assertEqual(code, 0)

    def test_check_still_sees_the_change_after_a_new_session_that_only_reads(self):
        # each agent chat is a new session; one that only ran a command used to hide the earlier .env change
        self.pr.bash("echo KEY=leaked > .env", lambda d: (d / ".env").write_text("KEY=leaked\n"))
        self.pr.bash("echo hi", lambda d: None, session="s2")      # the newest session changed nothing
        code, out, _ = cli("--log", str(self.pr.log), "guard", "--check")
        self.assertEqual(code, 1)
        self.assertIn(".env", out)
        self.assertIn("session s1", out)
        self.assertIn("s2", out)                                    # says why it is not the newest session
        code, out, _ = cli("--log", str(self.pr.log), "guard", "--check", "--session", "s2")
        self.assertEqual(code, 0)                                   # --session still decides

    def test_list_and_unguard(self):
        _, out, _ = cli("--log", str(self.pr.log), "guard")
        self.assertIn(".env", out)
        self.assertEqual(cli("--log", str(self.pr.log), "unguard", ".env")[0], 0)
        self.assertEqual(cli("--log", str(self.pr.log), "unguard", ".env")[0], 1)
        code, out, _ = self.pr.bash("echo x > .env", lambda d: (d / ".env").write_text("x\n"))
        self.assertEqual(out, "")                               # no longer guarded

    def test_a_broken_guard_file_never_costs_the_recording(self):
        (self.pr.d / ".rewindagents" / "guard.json").write_text("{not json")
        before = len(self.pr.log.read_text().splitlines())
        code, out, _ = self.pr.write("app.py", "v3")
        self.assertEqual((code, out), (0, ""))
        self.assertEqual(len(self.pr.log.read_text().splitlines()), before + 2)

    def test_a_damaged_guard_file_is_never_overwritten_and_is_reported(self):
        f = self.pr.d / ".rewindagents" / "guard.json"
        f.write_text('["sub/../.env", ')
        damaged = f.read_bytes()
        code, _, err = cli("--log", str(self.pr.log), "guard", "*.pem")
        self.assertEqual(code, 1)
        self.assertIn("guard.json", err)
        self.assertEqual(f.read_bytes(), damaged)             # not replaced by a file holding only '*.pem'
        self.assertEqual(cli("--log", str(self.pr.log), "unguard", ".env")[0], 1)
        self.assertEqual(f.read_bytes(), damaged)
        for args in ((), ("--check",)):                       # not "nothing guarded"
            code, out, err = cli("--log", str(self.pr.log), "guard", *args)
            self.assertEqual(code, 1)
            self.assertNotIn("nothing guarded", out)
            self.assertIn("hook guards nothing", err)
        code, out, _ = cli("--log", str(self.pr.log), "status")
        self.assertEqual(code, 1)
        self.assertIn("guard.json", out)

    def test_an_absolute_pattern_is_stored_root_relative_and_matches(self):
        L = ("--log", str(self.pr.log))
        cli(*L, "unguard", ".env")
        code, out, _ = cli(*L, "guard", str(self.pr.d / ".env"))
        self.assertEqual(code, 0)
        self.assertIn("guarding 2 patterns: secrets/, .env", out)
        self.pr.bash("echo x > .env", lambda d: (d / ".env").write_text("x\n"))
        code, out, _ = cli(*L, "guard", "--check")
        self.assertEqual(code, 1)
        self.assertIn(".env", out)
        code, out, _ = cli(*L, "unguard", str(self.pr.d / ".env"))
        self.assertEqual((code, out.strip()), (0, "no longer guarding .env"))

    def test_a_dotdot_pattern_is_taken_from_the_current_directory(self):
        (self.pr.d / "sub").mkdir()
        cwd = os.getcwd()
        os.chdir(self.pr.d / "sub")
        try:
            code, out, _ = cli("--log", str(self.pr.log), "guard", "../keys/", "sub/../x.pem")
        finally:
            os.chdir(cwd)
        self.assertEqual(code, 0)
        self.assertEqual(guard.load(self.pr.d), [".env", "secrets/", "keys/", "sub/x.pem"])

    def test_a_pattern_outside_the_project_or_empty_is_refused(self):
        f = self.pr.d / ".rewindagents" / "guard.json"
        before = f.read_bytes()
        with TemporaryDirectory() as other:
            code, _, err = cli("--log", str(self.pr.log), "guard", "ok.txt", str(Path(other) / "passwd"))
            self.assertEqual(code, 2)
            self.assertIn("outside the project", err)
        code, _, err = cli("--log", str(self.pr.log), "guard", "")
        self.assertEqual(code, 2)
        self.assertIn("empty", err)
        self.assertEqual(f.read_bytes(), before)                # neither wrote anything, not even ok.txt


class TestGuardBeforeTheFirstSession(unittest.TestCase):
    """`guard` before anything is recorded, run from a subdirectory: the guard file goes where the hook will
    record (the repository's top level), not into a second store that splits the log."""

    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        (self.root / ".git").mkdir()                        # a repository with nothing recorded yet
        (self.root / "sub").mkdir()
        self.cwd = os.getcwd()
        self.env = os.environ.pop("CLAUDE_PROJECT_DIR", None)

    def tearDown(self):
        os.chdir(self.cwd)
        if self.env is not None:
            os.environ["CLAUDE_PROJECT_DIR"] = self.env
        self.tmp.cleanup()

    def test_guard_from_a_subdirectory_writes_the_repository_root_store(self):
        os.chdir(self.root / "sub")
        code, out, _ = cli("guard", ".env")
        self.assertEqual(code, 0)
        self.assertIn(f"project: {self.root}", out)
        self.assertTrue((self.root / ".rewindagents" / "guard.json").is_file())
        self.assertFalse((self.root / "sub" / ".rewindagents").exists())
        os.chdir(self.root)
        code, out, _ = cli("guard")
        self.assertEqual(code, 0)
        self.assertIn(".env", out)
        # an agent working in sub/ then records into the same, single store
        pr = Project(self.root / "sub")
        pr.write("x.txt", "x")
        self.assertTrue((self.root / ".rewindagents" / "log.jsonl").is_file())
        self.assertFalse((self.root / "sub" / ".rewindagents").exists())

    def test_guard_at_the_root_prints_no_project_line(self):
        os.chdir(self.root)
        code, out, _ = cli("guard", ".env")
        self.assertEqual(code, 0)
        self.assertNotIn("project:", out)
        self.assertTrue((self.root / ".rewindagents" / "guard.json").is_file())


@unittest.skipUnless(shutil.which("git"), "needs git")
class TestGuardStoreStaysOutOfGit(unittest.TestCase):
    def test_guard_before_the_first_session_leaves_git_status_clean(self):
        with TemporaryDirectory() as d:
            root = Path(d)
            subprocess.run(["git", "init", "-q", str(root)], check=True)
            code, _, _ = cli("--log", str(root / ".rewindagents" / "log.jsonl"), "guard", ".env")
            self.assertEqual(code, 0)
            self.assertTrue((root / ".rewindagents" / "guard.json").is_file())
            st = subprocess.run(["git", "-C", str(root), "status", "--porcelain", "-uall"],
                                capture_output=True, text=True, check=True).stdout
            self.assertEqual(st, "")                         # was: ?? .rewindagents/guard.json


if __name__ == "__main__":
    unittest.main()
