"""A rewind, undo or revert that cannot write one of its files must change nothing and record nothing.

Before: the record was written first and the files after it. With one file in a read-only directory, `rewind 0`
put the other file back, failed on that one, and left a record saying the whole step happened. `undo` then
said there was nothing to undo, and a retry of `rewind 0` refused, blaming the user for the file it had failed
to write ("changed outside any recorded step"). Now every new file is written to a temporary name first, the
originals are moved aside and swapped in, and only then is the step recorded; any failure puts back whatever
was swapped and names each file that could not be written.

POSIX only: a read-only directory is made with chmod, which Windows does not honour for directories."""
import io
import os
import stat
import sys
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_rewind import Agent  # noqa: E402

from rewindagents import log, rewind  # noqa: E402
from rewindagents.cli import main  # noqa: E402


def cli(*args):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = main(list(args))
    return code, out.getvalue(), err.getvalue()


@unittest.skipIf(os.name == "nt", "a read-only directory needs POSIX permissions")
@unittest.skipIf(hasattr(os, "geteuid") and os.geteuid() == 0, "root writes into read-only directories")
class TestApplyFailure(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.d = Path(self.tmp.name)
        (self.d / "ro").mkdir()
        (self.d / "a.txt").write_text("a before\n")
        (self.d / "ro" / "b.txt").write_text("b before\n")
        self.agent = Agent(self.d)
        self.agent.write("a.txt", "a after\n")          # step 1
        self.agent.write("ro/b.txt", "b after\n")       # step 2
        self.ro = self.d / "ro"

    def tearDown(self):
        os.chmod(self.ro, stat.S_IRWXU)
        self.tmp.cleanup()

    def L(self):
        return ("--log", str(self.agent.log))

    def lock(self):
        os.chmod(self.ro, stat.S_IRUSR | stat.S_IXUSR)          # r-x: files inside cannot be replaced

    def unlock(self):
        os.chmod(self.ro, stat.S_IRWXU)

    def records(self):
        return len(log.read(self.agent.log))

    def assert_untouched(self):
        self.assertEqual((self.d / "a.txt").read_text(), "a after\n")
        self.assertEqual((self.ro / "b.txt").read_text(), "b after\n")
        self.assertEqual(sorted(p.name for p in self.d.iterdir()), [".rewindagents", "a.txt", "ro"])
        self.assertEqual(sorted(p.name for p in self.ro.iterdir()), ["b.txt"])   # no temp file left over

    def test_rewind_that_cannot_write_changes_nothing_and_a_plain_retry_works(self):
        before = self.records()
        self.lock()
        code, out, err = cli(*self.L(), "rewind", "0")
        self.assertEqual(code, 1)
        self.assertIn("ro/b.txt", err)
        self.assertIn("NOT put back", err)
        self.assertIn("nothing", err)
        self.assert_untouched()
        self.assertEqual(self.records(), before)                # no step claims it happened
        self.unlock()
        code, out, err = cli(*self.L(), "rewind", "0")          # same command, no --force
        self.assertEqual(code, 0, err)
        self.assertEqual((self.d / "a.txt").read_text(), "a before\n")
        self.assertEqual((self.ro / "b.txt").read_text(), "b before\n")

    def test_undo_that_cannot_write_leaves_it_to_undo_again(self):
        self.lock()
        code, _, err = cli(*self.L(), "undo", "--all")
        self.assertEqual(code, 1)
        self.assertIn("ro/b.txt", err)
        self.assert_untouched()
        self.unlock()
        code, out, _ = cli(*self.L(), "undo", "-n")             # main said "nothing to undo" here
        self.assertEqual(code, 0)
        self.assertIn("b.txt", out)

    def test_rewind_that_cannot_delete_a_created_file_changes_nothing(self):
        self.agent.write("ro/new.txt", "made by the agent\n")   # step 3: created
        self.lock()
        code, _, err = cli(*self.L(), "rewind", "1")
        self.assertEqual(code, 1)
        self.assertIn("ro/new.txt", err)
        self.assertTrue((self.ro / "new.txt").exists())
        self.assertEqual((self.ro / "b.txt").read_text(), "b after\n")
        self.unlock()
        code, _, err = cli(*self.L(), "rewind", "1")
        self.assertEqual(code, 0, err)
        self.assertFalse((self.ro / "new.txt").exists())
        self.assertEqual((self.ro / "b.txt").read_text(), "b before\n")
        self.assertEqual((self.d / "a.txt").read_text(), "a after\n")

    def test_revert_that_cannot_write_changes_nothing_and_a_retry_works(self):
        before = self.records()
        self.lock()
        code, _, err = cli(*self.L(), "revert", "2")
        self.assertEqual(code, 1)
        self.assertIn("ro/b.txt", err)
        self.assert_untouched()
        self.assertEqual(self.records(), before)
        self.unlock()
        code, _, err = cli(*self.L(), "revert", "2")
        self.assertEqual(code, 0, err)
        self.assertEqual((self.ro / "b.txt").read_text(), "b before\n")
        self.assertEqual((self.d / "a.txt").read_text(), "a after\n")

    def test_a_failure_part_way_through_the_swap_puts_back_what_was_swapped(self):
        # every temp file writes fine, then swapping in the second fails: the first must be swapped back
        real = os.replace
        calls = []

        def flaky(src, dst):
            calls.append((str(src), str(dst)))
            if str(src).endswith(".b.txt.rewindagents.tmp"):     # swapping the new b.txt in
                raise PermissionError(13, "Permission denied", str(dst))
            return real(src, dst)

        before = self.records()
        rewind.os.replace = flaky
        try:
            code, _, err = cli(*self.L(), "rewind", "0")
        finally:
            rewind.os.replace = real
        self.assertEqual(code, 1)
        self.assertIn("ro/b.txt", err)
        self.assertTrue(any(dst.endswith("a.txt") for _, dst in calls))   # a.txt had been swapped in
        self.assert_untouched()                                           # ... and was swapped back
        self.assertEqual(self.records(), before)
        code, _, err = cli(*self.L(), "rewind", "0")
        self.assertEqual(code, 0, err)


if __name__ == "__main__":
    unittest.main()
