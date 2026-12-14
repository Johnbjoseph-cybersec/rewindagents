"""The README documents the three launch fixes where users look (the "Replay, rewind, branch" section), and
every flag it names there is one the command actually takes."""
import io
import re
import sys
import unittest
from contextlib import redirect_stdout
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
from rewindagents.cli import main  # noqa: E402


def section(title: str) -> str:
    text = (ROOT / "README.md").read_text(encoding="utf-8")
    start = text.index(f"## {title}\n")
    end = text.find("\n## ", start + 1)
    return " ".join(text[start:end].split())


def help_of(*cmd: str) -> str:
    buf = io.StringIO()
    with redirect_stdout(buf):
        try:
            main([*cmd, "--help"])
        except SystemExit:
            pass
    return " ".join(buf.getvalue().split())


class TestReadme(unittest.TestCase):
    def setUp(self):
        self.s = section("Replay, rewind, branch")

    def test_overwrite_refusal_and_force(self):
        self.assertIn("A rewind does not silently overwrite later work.", self.s)
        self.assertIn("`rewind N` and `branch N` refuse and change nothing; `--force`", self.s)
        self.assertIn("`fork N` changes nothing in the project, so it only warns", self.s)
        self.assertIn("--force", help_of("rewind"))
        self.assertIn("--force", help_of("branch"))

    def test_replay_redaction_and_its_flag(self):
        self.assertRegex(self.s, r"`replay` replaces secrets the way `export` does")
        self.assertIn("`--no-redact` shows them as recorded", self.s)
        self.assertIn("--no-redact", help_of("replay"))

    def test_exit_codes(self):
        self.assertIn("Exit codes, the same in every command: 0", self.s)
        m = re.search(r"A step number the session does not have is a bad argument in (.+?) alike: exit 2", self.s)
        self.assertIsNotNone(m)
        for cmd in ("replay --step", "rewind", "diff", "branch", "fork"):
            self.assertIn(f"`{cmd}`", m.group(1))
        self.assertIn("Exit codes: 0 done; 1", help_of())


class TestAfterABadRun(unittest.TestCase):
    """The README said "`rewind` and `revert` refuse ... when they would overwrite a change made after the agent's
    step". `revert` merges: a later edit to other lines is kept, and only an edit to the same or adjacent lines
    is refused. Pinned here, and proven on a real session."""

    def setUp(self):
        self.s = section("After a bad run")

    def test_the_words(self):
        self.assertNotIn("`rewind` and `revert` refuse", self.s)
        self.assertIn("`rewind` refuses, changes nothing and exits 1 when it would overwrite a change", self.s)
        self.assertIn("`revert` keeps later changes", self.s)
        self.assertIn("only when a later change touched the same lines as step K or the lines right next to them",
                      self.s)
        self.assertIn("`redo` reverses an `undo` or a `rewind`, not a `revert`", self.s)

    def test_what_the_words_say_is_what_the_commands_do(self):
        import tempfile
        sys.path.insert(0, str(ROOT / "tests"))
        from test_rewind import Agent, cli
        with tempfile.TemporaryDirectory() as d:
            a = Agent(d)
            f = Path(d, "f.txt")
            a.write("f.txt", "1\n2\n3\n4\n5\n6\n7\n8\n")
            a.write("f.txt", "1\nTWO\n3\n4\n5\n6\n7\n8\n")             # step 2
            f.write_text("1\nTWO\n3\n4\n5\n6\n7\nmine\n", newline="")  # your edit, another line
            L = ("--log", str(a.log))
            self.assertEqual(cli(*L, "rewind", "1")[0], 1)                  # rewind refuses over it
            code, out, _ = cli(*L, "revert", "2")                            # revert keeps it
            self.assertEqual(code, 0)
            self.assertEqual(f.read_text(), "1\n2\n3\n4\n5\n6\n7\nmine\n")
            self.assertIn("undo it with: ", out)
            self.assertIn(" rewind 2 ", out)
            self.assertEqual(cli(*L, "redo")[0], 1)                          # redo does not reverse a revert
            a.write("f.txt", "1\nTWO\n3\n4\n5\n6\n7\nmine\n")         # step 4: step 2's line again
            f.write_text("1\nTWO!\n3\n4\n5\n6\n7\nmine\n", newline="")  # your edit to that same line
            self.assertEqual(cli(*L, "revert", "4")[0], 1)                   # the same line: refused
            self.assertEqual(f.read_text(), "1\nTWO!\n3\n4\n5\n6\n7\nmine\n")


if __name__ == "__main__":
    unittest.main()
