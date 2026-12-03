"""Nothing of the swarm may reach a project's history.

Covers the local layers that keep it out (info/exclude, the pre-commit
hook, no .gitignore lines) and the local acceptance suite that travels
between role worktrees with each handoff instead of through git.

Real git in temp dirs; nothing touches the network.
Run from the repo root:  python3 -m unittest discover -s tests/swarm_python
"""

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[2] / "template" / "swarmforge" / "scripts"
sys.path.insert(0, str(SCRIPTS))

from swarm_python import git_guard  # noqa: E402
from swarm_python.acceptance_sync import acceptance_dir, sync_acceptance  # noqa: E402
from swarm_python.git_ops import init_repo_if_missing  # noqa: E402


def git(cwd, *args, check=True):
    return subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True, check=check)


class GuardCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name) / "proj"
        self.root.mkdir()
        git(self.root, "init", "-q", "-b", "main")
        git(self.root, "config", "user.name", "t")
        git(self.root, "config", "user.email", "t@t")
        (self.root / "README.md").write_text("x\n")
        git(self.root, "add", "README.md")
        git(self.root, "commit", "-q", "-m", "init")

    def exclude(self):
        return (self.root / ".git" / "info" / "exclude").read_text().splitlines()

    def write(self, rel, text="x\n"):
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)


class ExcludeTests(GuardCase):
    def test_every_swarm_path_is_excluded_and_hidden_from_status(self):
        git_guard.protect(self.root)
        for line in (".swarmforge/", ".worktrees/", "swarmforge/", "/features/", "/acceptance/", "/swarm", "/swarm.cmd"):
            self.assertIn(line, self.exclude())
        for rel in ("features/a.feature", "acceptance/steps.ts", "swarm", "swarm.cmd", ".swarmforge/x", "swarmforge/x"):
            self.write(rel)
        self.assertEqual(git(self.root, "status", "--porcelain").stdout, "")

    def test_feature_folders_inside_the_code_are_not_excluded(self):
        git_guard.protect(self.root)
        self.write("src/features/login.ts")
        self.assertIn("src/", git(self.root, "status", "--porcelain").stdout)

    def test_protect_is_idempotent(self):
        git_guard.protect(self.root)
        git_guard.protect(self.root)
        self.assertEqual(self.exclude().count("/features/"), 1)

    def test_a_path_the_project_tracks_is_left_alone(self):
        self.write("features/kept.feature")
        git(self.root, "add", "features/kept.feature")
        git(self.root, "commit", "-q", "-m", "tracked on purpose")
        git_guard.protect(self.root)
        self.assertNotIn("/features/", self.exclude())
        self.write("features/kept.feature", "changed\n")
        git(self.root, "commit", "-q", "-am", "still allowed")

    def test_a_new_repository_never_gets_a_gitignore(self):
        fresh = Path(self._tmp.name) / "fresh"
        fresh.mkdir()
        (fresh / "main.py").write_text("print(1)\n")
        (fresh / "swarmforge").mkdir()
        (fresh / "swarmforge" / "swarmforge.conf").write_text("window x\n")
        init_repo_if_missing(fresh)
        files = git(fresh, "ls-files").stdout.split()
        self.assertEqual(files, ["main.py"])
        self.assertFalse((fresh / ".gitignore").exists())


class GitignoreTests(GuardCase):
    def test_legacy_lines_are_removed_and_the_rest_kept(self):
        self.write(".gitignore", "node_modules/\n.swarmforge/\n.worktrees/\ndist/\n")
        self.assertEqual(git_guard.clean_gitignore(self.root), [".swarmforge/", ".worktrees/"])
        self.assertEqual((self.root / ".gitignore").read_text(), "node_modules/\ndist/\n")

    def test_a_clean_gitignore_is_not_rewritten(self):
        self.write(".gitignore", "node_modules/")
        self.assertEqual(git_guard.clean_gitignore(self.root), [])
        self.assertEqual((self.root / ".gitignore").read_text(), "node_modules/")


class HookTests(GuardCase):
    def commit(self, *paths):
        git(self.root, "add", "-f", *paths)
        return git(self.root, "commit", "-q", "-m", "c", check=False)

    def test_the_hook_refuses_a_commit_with_swarm_files(self):
        self.assertEqual(git_guard.protect(self.root), "installed")
        self.write("features/a.feature")
        self.write("src/a.ts")
        result = self.commit("features/a.feature", "src/a.ts")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("features/a.feature", result.stderr)
        self.assertIn("nunca se publican", result.stderr)

    def test_the_hook_lets_project_files_through(self):
        git_guard.protect(self.root)
        self.write("src/features/a.ts")
        self.write("tests/a.test.ts")
        self.assertEqual(self.commit("src/features/a.ts", "tests/a.test.ts").returncode, 0)

    def test_the_hook_runs_in_every_worktree(self):
        git_guard.protect(self.root)
        wt = Path(self._tmp.name) / "wt"
        git(self.root, "worktree", "add", "-q", "-b", "side", str(wt))
        (wt / "swarm").write_text("#!/bin/sh\n")
        git(wt, "add", "-f", "swarm")
        self.assertNotEqual(git(wt, "commit", "-q", "-m", "c", check=False).returncode, 0)

    def test_a_projects_own_hook_is_never_replaced(self):
        hook = self.root / ".git" / "hooks" / "pre-commit"
        hook.write_text("#!/bin/sh\necho mine\n")
        self.assertEqual(git_guard.protect(self.root), "foreign-hook")
        self.assertEqual(hook.read_text(), "#!/bin/sh\necho mine\n")

    def test_a_custom_hooks_path_is_respected(self):
        git(self.root, "config", "core.hooksPath", ".husky")
        self.assertEqual(git_guard.protect(self.root), "custom-hooks-path")
        self.assertFalse((self.root / ".git" / "hooks" / "pre-commit").exists())

    def test_reinstalling_is_a_no_op_until_the_paths_change(self):
        git_guard.protect(self.root)
        self.assertEqual(git_guard.protect(self.root), "current")

    def test_swarm_paths_in_a_diff(self):
        changed = ["src/a.ts", "features/a.feature", "acceptance/run.ts", "swarm", "docs/features/x.md"]
        self.assertEqual(git_guard.swarm_paths_in(changed, self.root),
                         ["features/a.feature", "acceptance/run.ts", "swarm"])


class AcceptanceSyncTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.coder = Path(self._tmp.name) / "coder"
        self.reviewer = Path(self._tmp.name) / "reviewer"
        self.coder.mkdir()
        self.reviewer.mkdir()

    def test_the_senders_suite_replaces_the_recipients(self):
        src = acceptance_dir(self.coder)
        (src / "features").mkdir(parents=True)
        (src / "features" / "a.feature").write_text("Feature: a v2\n")
        stale = acceptance_dir(self.reviewer)
        (stale / "features").mkdir(parents=True)
        (stale / "features" / "gone.feature").write_text("old\n")
        self.assertTrue(sync_acceptance(self.coder, self.reviewer))
        self.assertEqual((stale / "features" / "a.feature").read_text(), "Feature: a v2\n")
        self.assertFalse((stale / "features" / "gone.feature").exists())
        self.assertEqual(sorted(p.name for p in stale.parent.iterdir()), ["acceptance"])

    def test_nothing_to_copy_leaves_the_recipient_alone(self):
        kept = acceptance_dir(self.reviewer)
        kept.mkdir(parents=True)
        (kept / "x").write_text("keep\n")
        self.assertFalse(sync_acceptance(self.coder, self.reviewer))
        self.assertEqual((kept / "x").read_text(), "keep\n")

    def test_dependencies_are_not_copied(self):
        src = acceptance_dir(self.coder)
        (src / "node_modules" / "dep").mkdir(parents=True)
        (src / "steps.ts").write_text("x\n")
        sync_acceptance(self.coder, self.reviewer)
        self.assertTrue((acceptance_dir(self.reviewer) / "steps.ts").exists())
        self.assertFalse((acceptance_dir(self.reviewer) / "node_modules").exists())

    def test_a_role_sharing_the_senders_worktree_is_skipped(self):
        (acceptance_dir(self.coder)).mkdir(parents=True)
        self.assertFalse(sync_acceptance(self.coder, self.coder))


if __name__ == "__main__":
    unittest.main()
