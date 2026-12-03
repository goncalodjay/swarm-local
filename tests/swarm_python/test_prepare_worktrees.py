"""Tests for creating role worktrees at swarm start.

The bug this covers: a role folder (.worktrees/architect) existed without its
git worktree, holding only the swarm's own files (handoff inbox, scripts).
`git worktree add` refuses a non-empty folder, the failure was ignored, and
the architect ran git in a plain folder, i.e. on the main checkout. Every
restart failed the same way.

Run from the repo root:  python3 -m unittest discover -s tests/swarm_python
"""

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

SCRIPTS = Path(__file__).resolve().parents[2] / "template" / "swarmforge" / "scripts"
sys.path.insert(0, str(SCRIPTS))

from swarm_python.git_ops import WorktreeError, prepare_worktrees  # noqa: E402


def git(cwd, *args):
    return subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True, check=True).stdout.strip()


class PrepareWorktreesTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name) / "repo"
        self.root.mkdir()
        git(self.root, "init", "-q", "-b", "main")
        git(self.root, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "--allow-empty", "-m", "init")
        self.path = self.root / ".worktrees" / "architect"
        self.role = SimpleNamespace(role="architect", worktree_name="architect", worktree_path=self.path)

    def tearDown(self):
        self._tmp.cleanup()

    def registered(self):
        return str(self.path.resolve()) in git(self.root, "worktree", "list")

    def test_creates_a_missing_worktree(self):
        prepare_worktrees(self.root, [self.role])
        self.assertTrue(self.registered())
        self.assertEqual(git(self.path, "branch", "--show-current"), "swarmforge-architect")

    def test_recovers_a_folder_left_without_its_worktree(self):
        inbox = self.path / ".swarmforge" / "handoffs" / "inbox" / "in_process"
        inbox.mkdir(parents=True)
        (inbox / "batch_1").write_text("review 7470b99")
        (self.path / "swarmforge").mkdir()
        (self.path / "swarmforge" / "x.sh").write_text("echo")

        prepare_worktrees(self.root, [self.role])

        self.assertTrue(self.registered())
        self.assertEqual((inbox / "batch_1").read_text(), "review 7470b99", "the pending handoff must survive")
        self.assertTrue((self.path / "swarmforge" / "x.sh").exists())
        self.assertFalse((self.path.parent / ".architect.pre-worktree").exists())

    def test_keeps_the_commits_of_an_existing_role_branch(self):
        git(self.root, "branch", "swarmforge-architect")
        git(self.root, "worktree", "add", "-q", str(self.path), "swarmforge-architect")
        git(self.path, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "--allow-empty", "-m", "work")
        work = git(self.path, "rev-parse", "HEAD")
        git(self.root, "worktree", "remove", "--force", str(self.path))
        self.path.mkdir(parents=True)
        (self.path / "leftover").write_text("x")

        prepare_worktrees(self.root, [self.role])

        self.assertEqual(git(self.path, "rev-parse", "HEAD"), work)

    def test_leaves_existing_worktrees_and_master_roles_alone(self):
        prepare_worktrees(self.root, [self.role])
        head = git(self.path, "rev-parse", "HEAD")
        master = SimpleNamespace(role="specifier", worktree_name="master", worktree_path=self.root)
        prepare_worktrees(self.root, [self.role, master])
        self.assertEqual(git(self.path, "rev-parse", "HEAD"), head)

    def test_a_git_failure_is_reported_and_the_folder_restored(self):
        # An invalid branch name makes git refuse: the swarm must say so
        # instead of carrying on, and the folder must be left as it was.
        bad = self.root / ".worktrees" / "bad"
        bad.mkdir(parents=True)
        (bad / "keep").write_text("x")
        role = SimpleNamespace(role="architect", worktree_name="bad..name", worktree_path=bad)
        with self.assertRaises(WorktreeError):
            prepare_worktrees(self.root, [role])
        self.assertEqual((bad / "keep").read_text(), "x")


if __name__ == "__main__":
    unittest.main()
