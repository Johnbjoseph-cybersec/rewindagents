import os, sys, tempfile, unittest, subprocess
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
from rewindagents import gitscan

class D(unittest.TestCase):
    def test_diag(self):
        with tempfile.TemporaryDirectory() as t:
            d = Path(t).resolve()
            subprocess.run(["git", "init", "-q"], cwd=d, check=True)
            (d / "a.txt").write_text("a\n")
            subprocess.run(["git", "add", "-A"], cwd=d, check=True)
            r = subprocess.run(["git", "-C", str(d), "rev-parse", "--show-toplevel", "--git-path", "index"], capture_output=True)
            print("DIAG rc", r.returncode, repr(r.stdout), repr(r.stderr), "root", repr(str(d)), flush=True)
            lines = r.stdout.decode().split("\n")
            print("DIAG real", os.path.realpath(lines[0]), os.path.realpath(str(d)), flush=True)
            os.environ["REWINDAGENTS_BASH_SCAN"] = "git"
            print("DIAG plan", gitscan.plan(d), flush=True)
            print("DIAG cc", gitscan._conversion_configured(d), flush=True)
