"""The CI workflow tests what pyproject promises, and every action it runs is pinned to a commit.

pyproject says requires-python >=3.10 and the README says 3.10 or newer, but CI ran only the runners' own
Python, so the floor was checked once by hand (2026-11-14) and never again. Read as
text: the package is standard library only, and there is no YAML parser in it.
"""
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WORKFLOWS = ROOT / ".github" / "workflows"


def floor() -> str:
    m = re.search(r'^requires-python\s*=\s*">=\s*([0-9.]+)"', (ROOT / "pyproject.toml").read_text(), re.M)
    assert m, "pyproject.toml has no requires-python"
    return m.group(1)


class TestWorkflow(unittest.TestCase):
    def setUp(self):
        self.tests = (WORKFLOWS / "tests.yml").read_text(encoding="utf-8")

    def test_the_declared_floor_is_a_ci_row(self):
        self.assertEqual(floor(), "3.10")
        self.assertRegex(self.tests, r'python-version:\s*"%s"' % re.escape(floor()))
        self.assertIn("uses: actions/setup-python@", self.tests)
        self.assertIn("python-version: ${{ matrix.python-version }}", self.tests)

    def test_the_rows_that_are_required_checks_keep_their_names(self):
        # Branch protection names jobs "test (<os>, <py>)"; a new key on these rows would rename them.
        for os_, py in (("ubuntu-latest", "python3"), ("macos-latest", "python3"), ("windows-latest", "python")):
            self.assertRegex(self.tests, r"- os: %s\n\s+py: %s\n\s+(- os:|#|runs-on:)" % (os_, py))

    def test_every_action_is_pinned_to_a_full_commit_sha(self):
        for wf in sorted(WORKFLOWS.glob("*.yml")):
            uses = re.findall(r"^\s*(?:-\s+)?uses:\s*(\S+)", wf.read_text(encoding="utf-8"), re.M)
            self.assertTrue(uses, wf.name)
            for u in uses:
                self.assertRegex(u, r"^[\w.-]+/[\w./-]+@[0-9a-f]{40}$", f"{wf.name}: {u}")


class TestDependabot(unittest.TestCase):
    """The actions are pinned to SHAs, which never update by themselves; nothing proposed updates for them, or
    for the VS Code extension's npm dev dependencies."""

    def test_actions_and_the_extension_get_version_updates(self):
        f = ROOT / ".github" / "dependabot.yml"
        self.assertTrue(f.is_file())
        text = f.read_text(encoding="utf-8")
        self.assertRegex(text, r"(?m)^version: 2$")
        blocks = re.split(r"(?m)^  - ", text)[1:]
        got = {}
        for b in blocks:
            eco = re.search(r"package-ecosystem:\s*(\S+)", b).group(1)
            got[eco] = (re.search(r"directory:\s*(\S+)", b).group(1), re.search(r"interval:\s*(\S+)", b).group(1))
        self.assertEqual(got.get("github-actions"), ("/", "weekly"))
        self.assertEqual(got.get("npm"), ("/vscode", "weekly"))
        self.assertTrue((ROOT / "vscode" / "package-lock.json").is_file())


if __name__ == "__main__":
    unittest.main()
