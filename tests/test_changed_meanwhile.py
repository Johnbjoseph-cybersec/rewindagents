"""A file that changes between working out a rewind/revert and writing it is not overwritten.

`revert` and `rewind` work out their plan (the merged bytes, the drift check) before taking the store lock. An
agent still running or an editor saving can change a file in that gap; the old code then wrote bytes computed
from the older version, silently dropping the newer edit from the tree. Now the write phase re-hashes every
file the plan read, under the lock, and changes nothing (exit 1, no record) when one moved."""
import io
import sys
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_rewind import Agent  # noqa: E402

from rewindagents import log, revert, rewind  # noqa: E402
from rewindagents.cli import main  # noqa: E402

CONFIG = "debug: false\nport: 8080\nretries: 3\n"


def cli(*args):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = main(list(args))
    return code, out.getvalue(), err.getvalue()


class TestChangedMeanwhile(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.d = Path(self.tmp.name)
        # newline="": the bytes as written, as an agent's Write tool does (Windows would write "\r\n")
        (self.d / "config.yml").write_text(CONFIG, encoding="utf-8", newline="")
        self.agent = Agent(self.d)
        self.agent.write("config.yml", CONFIG.replace("false", "true"))       # step 1: the bad change
        self.agent.write("notes.txt", "later work\n")                         # step 2

    def tearDown(self):
        self.tmp.cleanup()

    def L(self):
        return ("--log", str(self.agent.log))

    def edit_after(self, module, text):
        """Run module.plan as usual, then change config.yml, as an agent or editor would in that gap."""
        real = module.plan

        def plan_then_edit(*a, **k):
            p = real(*a, **k)
            (self.d / "config.yml").write_text(text, encoding="utf-8", newline="")
            return p
        return mock.patch.object(module, "plan", plan_then_edit)

    def test_revert_does_not_overwrite_a_concurrent_edit(self):
        records = len(log.read(self.agent.log))
        edit = CONFIG.replace("false", "true").replace("3", "5")
        with self.edit_after(revert, edit):
            code, _, err = cli(*self.L(), "revert", "1")
        self.assertEqual(code, 1)
        self.assertIn("config.yml changed while this revert was being worked out", err)
        self.assertEqual((self.d / "config.yml").read_text(), edit)          # the newer edit is still there
        self.assertEqual(len(log.read(self.agent.log)), records)              # nothing recorded
        code, _, err = cli(*self.L(), "revert", "1")                          # again: merges the newer edit
        self.assertEqual(code, 0, err)
        self.assertEqual((self.d / "config.yml").read_text(), CONFIG.replace("3", "5"))

    def test_rewind_does_not_overwrite_a_concurrent_edit(self):
        records = len(log.read(self.agent.log))
        with self.edit_after(rewind, "typed in the editor\n"):
            code, _, err = cli(*self.L(), "rewind", "0")
        self.assertEqual(code, 1)
        self.assertIn("config.yml changed while this rewind was being worked out", err)
        self.assertEqual((self.d / "config.yml").read_text(), "typed in the editor\n")
        self.assertTrue((self.d / "notes.txt").exists())                      # nothing else changed either
        self.assertEqual(len(log.read(self.agent.log)), records)

    def test_no_concurrent_edit_still_works(self):
        code, _, err = cli(*self.L(), "rewind", "0")
        self.assertEqual(code, 0, err)
        self.assertEqual((self.d / "config.yml").read_text(), CONFIG)


if __name__ == "__main__":
    unittest.main()
