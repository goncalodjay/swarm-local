"""Feature groups of the duo: parallel wave worktrees, held handoffs delivered
as one batch, per-feature verdicts and PRs, and the next group started once.

Real git, the real handoff and inbox scripts, a fake `gh`; no network.
"""

import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

TESTS = Path(__file__).resolve().parent
sys.path.insert(0, str(TESTS))

from test_plan import decisions_md, feature_md  # noqa: E402
from test_plan_flow import SCRIPTS, git  # noqa: E402

from swarm_python import plan as planlib  # noqa: E402
from swarm_python import plan_cli  # noqa: E402
from swarm_python.entrypoints import handoffd  # noqa: E402
from swarm_python.plan_flow import PlanFlow, Result  # noqa: E402

ENTRYPOINTS = SCRIPTS / "swarm_python" / "entrypoints"


def feature(fid, group="", depends_on=(), paths=None):
    f = {"id": fid, "title": fid.upper(), "summary": f"Summary of {fid}", "depends_on": list(depends_on),
         "allowed_paths": paths or [f"src/{fid}/**"], "acceptance": [f"{fid} works"], "est_lines": 100,
         "status": "pending"}
    if group:
        f["group"] = group
    return f


class Gh:
    """One PR per head branch; `state` is what the human did with it."""

    def __init__(self, root):
        self.root = root
        self.prs = {}

    def __call__(self, args, cwd=None, timeout=0):
        if args[:2] == ["pr", "create"]:
            head = args[5]
            oid = git(self.root, "ls-remote", "origin", f"refs/heads/{head}").split()[0]
            self.prs[head] = {"state": "OPEN", "baseRefName": args[3], "headRefName": head,
                              "headRefOid": oid, "mergeCommit": None, "url": f"https://x.test/pr/{head}"}
            return Result(0, self.prs[head]["url"], "")
        if args[:2] == ["pr", "view"]:
            found = next((p for p in self.prs.values() if args[2] in (p["url"], p["headRefName"])), None)
            return Result(0, json.dumps(found), "") if found else Result(1, "", "no pr")
        return Result(0, "[]", "")


class GroupCase(unittest.TestCase):
    FEATURES = [feature("a", "g"), feature("b", "g"), feature("c", "g"), feature("d", depends_on=["a"])]

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        tmp = Path(tmp.name).resolve()
        for patch in (mock.patch.dict(os.environ, {"SWARMFORGE_APPROVALS_DIR": str(tmp / "approvals")}),
                      mock.patch.object(handoffd, "GROUP_SETTLE_S", 0),
                      mock.patch.object(handoffd, "pane_run",
                                        lambda session, pane, message: self.wakes.append(pane))):
            patch.start()
            self.addCleanup(patch.stop)
        self.wakes = []
        origin = tmp / "origin.git"
        git(tmp, "init", "-q", "--bare", "-b", "master", str(origin))
        self.root = tmp / "proj"
        self.root.mkdir()
        git(self.root, "init", "-q", "-b", "master")
        git(self.root, "config", "user.email", "t@example.com")
        git(self.root, "config", "user.name", "t")
        (self.root / "f.txt").write_text("x\n", encoding="utf-8")
        git(self.root, "add", "f.txt")
        git(self.root, "commit", "-q", "-m", "init")
        (self.root / ".git" / "info" / "exclude").write_text(".swarmforge/\n.worktrees/\n", encoding="utf-8")
        git(self.root, "remote", "add", "origin", str(origin))
        git(self.root, "push", "-q", "-u", "origin", "master")
        self.base = git(self.root, "rev-parse", "HEAD")

        state = self.root / ".swarmforge"
        self.roles, rows = {}, []
        for role in ("specifier", "reviewer"):
            path = self.root / ".worktrees" / role
            git(self.root, "worktree", "add", "-q", "-B", f"swarmforge-{role}", str(path), "HEAD")
            self.roles[role] = {"worktree-name": role, "worktree-path": str(path)}
            rows.append("\t".join([role, role, str(path), role, role, "claude", "task", f"pane-{role}"]))
        state.mkdir(exist_ok=True)
        (state / "roles.tsv").write_text("\n".join(rows) + "\n", encoding="utf-8")
        (state / "herdr-session").write_text("s\n", encoding="utf-8")
        self.state = state
        self.plan_dir = state / "plan"
        self.write_plan(self.FEATURES)
        planlib.approve(self.plan_dir, "now")
        self.gh = Gh(self.root)
        self.flow = PlanFlow(self.root, gh=self.gh, poll_interval=0)

    def write_plan(self, features):
        (self.plan_dir / "features").mkdir(parents=True, exist_ok=True)
        (self.plan_dir / "general.md").write_text("overview\n", encoding="utf-8")
        (self.plan_dir / "decisions.md").write_text(decisions_md(), encoding="utf-8")
        for i, f in enumerate(features, 1):
            name = planlib.expected_feature_name(i, len(features), f["id"])
            (self.plan_dir / "features" / name).write_text(feature_md(f["id"]), encoding="utf-8")
        planlib.save(self.plan_dir, {"id": "mod", "title": "Module", "status": "draft",
                                     "general_file": "general.md", "features": features})

    def feat(self, fid):
        return planlib.feature_by_id(planlib.load(self.plan_dir), fid)

    def wave(self, fid):
        return self.root / ".worktrees" / self.feat(fid)["worktree"]

    def cli(self, *argv):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = plan_cli.main(list(argv), plan_dir=self.plan_dir, env={}, flow=self.flow)
        return code, out.getvalue()

    def script(self, name, role, *args, cwd=None):
        env = {**os.environ, "SWARMFORGE_ROLE": role}
        return subprocess.run(
            [sys.executable, str(ENTRYPOINTS / f"{name}.py"), *args],
            cwd=str(cwd or self.roles[role]["worktree-path"]), env=env, capture_output=True, text=True)

    def send(self, role, to, task, verdict="", extra="", cwd=None):
        work = cwd or self.wave(task)
        commit = git(work, "rev-parse", "--short=10", "HEAD")
        draft = work / ".swarmforge" / "draft"
        draft.parent.mkdir(exist_ok=True)
        lines = ["type: git_handoff", f"to: {to}", "priority: 50", f"task: {task}", f"commit: {commit}"]
        lines += [f"verdict: {verdict}"] if verdict else []
        draft.write_text("\n".join(lines) + extra + f"\n\n## Cambios\n- {task}\n\n## Pendientes\n"
                         f"- revisar {task}\n- Ninguno.\n", encoding="utf-8")
        r = self.script("swarm_handoff", role, str(draft), cwd=work)
        self.assertEqual(r.returncode, 0, r.stderr)

    def commit(self, fid):
        work = self.wave(fid)
        (work / "src" / fid).mkdir(parents=True, exist_ok=True)
        path = work / "src" / fid / "x.py"
        path.write_text(path.read_text() + "y\n" if path.exists() else "x\n", encoding="utf-8")
        git(work, "add", "src")
        git(work, "commit", "-q", "-m", fid)

    def poll(self):
        handoffd.poll_once(self.state, self.state / "daemon", self.state / "daemon" / "stop",
                           self.state / "daemon" / "log", None, self.flow)

    def inbox(self, role, box="new"):
        d = Path(self.roles[role]["worktree-path"]) / ".swarmforge" / "handoffs" / "inbox" / box
        return sorted(d.glob("*.handoff"))


class FullGroupTests(GroupCase):
    def test_a_group_of_three_from_start_to_the_next_group(self):
        code, out = self.cli("start", "a")
        self.assertEqual(code, 0, out)
        self.assertEqual([(self.feat(f)["status"], self.feat(f)["base_commit"], self.feat(f)["worktree"])
                          for f in "abc"],
                         [("coding", self.base, f"wave-{n}") for n in (1, 2, 3)])
        self.assertEqual(self.feat("d")["status"], "pending")
        for fid in "abc":
            self.commit(fid)

        # Held while a sibling is being coded; a note still goes through.
        self.send("specifier", "reviewer", "a")
        note = self.wave("a") / ".swarmforge" / "note"
        note.write_text("type: note\nto: reviewer\npriority: 50\nmessage: hi\n", encoding="utf-8")
        self.assertEqual(self.script("swarm_handoff", "specifier", str(note), cwd=self.wave("a")).returncode, 0)
        self.send("specifier", "reviewer", "b")
        self.poll()
        self.assertEqual([p.read_text().count("type: note") for p in self.inbox("reviewer")], [1])
        self.inbox("reviewer")[0].unlink()
        self.wakes.clear()
        self.send("specifier", "reviewer", "c")
        self.poll()
        self.assertEqual(len(self.inbox("reviewer")), 3)
        self.assertEqual(self.wakes, ["pane-reviewer"])

        got = self.script("ready_for_next", "reviewer").stdout
        self.assertIn("BATCH:", got)
        self.assertIn("COUNT: 3", got)
        self.assertIn(f"work_in {self.wave('a')} ", got)
        self.assertNotIn("merge_and_process", got)
        self.assertEqual(self.script("ready_for_next", "reviewer").stdout, got)  # restart mid-batch

        self.send("reviewer", "specifier", "b", "pass")
        self.send("reviewer", "specifier", "c", "pass")
        early = self.script("done_with_current", "reviewer")
        self.assertIn("'a'", early.stderr)
        self.send("reviewer", "specifier", "a", "fail", "\ndefects: spec=2,security=1")
        done = self.script("done_with_current", "reviewer")
        self.assertIn("COMPLETED_BATCH", done.stdout, done.stderr)
        self.assertEqual(self.feat("a")["defects"], {"spec": 2, "security": 1})
        self.assertEqual([self.feat(f)["status"] for f in "abc"], ["coding", "awaiting_merge", "awaiting_merge"])
        self.poll()
        self.assertEqual([bool(self.feat(f).get("pr_url")) for f in "abc"], [False, True, True])

        # Only the failed feature comes back.
        self.commit("a")
        self.send("specifier", "reviewer", "a")
        self.poll()
        got = self.script("ready_for_next", "reviewer").stdout
        self.assertIn("TASK_NAME: a", got)
        self.send("reviewer", "specifier", "a", "pass")
        self.assertEqual(self.script("done_with_current", "reviewer").returncode, 0)
        self.poll()

        backlog = (self.state / "backlog.md").read_text()
        self.assertEqual(backlog.count("- revisar a\n"), 1)
        self.assertNotIn("Ninguno", backlog)

        # Merged out of order: nothing advances until the last PR is in.
        for path in self.inbox("specifier"):
            path.unlink()
        for fid in "cab":
            self.assertEqual(self.feat("d")["status"], "pending")
            head = f"swarm/mod/{fid}"
            git(self.root, "merge", "-q", "--no-ff", "-m", f"merge {fid}", self.gh.prs[head]["headRefOid"])
            git(self.root, "push", "-q", "origin", "master")
            self.gh.prs[head]["state"] = "MERGED"
            self.flow.poll_merges(self.roles, force=True)
            if fid == "c":
                self.assertIn("(1 de 3 mergeadas)", self.cli("status")[1])
        self.flow.poll_merges(self.roles, force=True)
        self.assertEqual(self.feat("d")["status"], "coding")
        self.assertNotIn("worktree", self.feat("d"))
        self.assertTrue(all(self.feat(f)["synced_at"] for f in "abc"))
        self.assertTrue((self.state / "fresh" / "specifier").is_file())
        self.poll()
        started = [p for p in self.inbox("specifier") if "started" in p.read_text()]
        self.assertEqual(len(started), 1)


class WaveTests(GroupCase):
    def test_a_dirty_wave_refuses_the_start_and_leaves_nothing_started(self):
        wave = self.root / ".worktrees" / "wave-2"
        git(self.root, "worktree", "add", "-q", "-B", "swarmforge-wave-2", str(wave), "HEAD")
        (wave / "mine.txt").write_text("work\n", encoding="utf-8")
        code, out = self.cli("start", "a")
        self.assertEqual(code, 1)
        self.assertIn(str(wave), out)
        self.assertEqual([self.feat(f)["status"] for f in "abc"], ["pending"] * 3)
        self.assertFalse((self.root / ".worktrees" / "wave-1").exists())

    def test_a_reused_wave_is_reset_with_its_commits_backed_up(self):
        wave = self.root / ".worktrees" / "wave-1"
        git(self.root, "worktree", "add", "-q", "-B", "swarmforge-wave-1", str(wave), "HEAD")
        git(wave, "commit", "-q", "--allow-empty", "-m", "left over")
        left = git(wave, "rev-parse", "HEAD")
        code, out = self.cli("start", "a")
        self.assertEqual(code, 0, out)
        self.assertEqual(git(wave, "rev-parse", "HEAD"), self.base)
        self.assertEqual(git(self.root, "for-each-ref", "--format=%(objectname)", "refs/swarmforge/backup"), left)

    def test_a_reopened_sibling_releases_the_others_and_restarts_in_a_free_wave(self):
        self.cli("start", "a")
        self.commit("a")
        self.commit("b")
        self.send("specifier", "reviewer", "a")
        self.send("specifier", "reviewer", "b")
        self.poll()
        self.assertEqual(self.inbox("reviewer"), [])
        planlib.set_feature_status(self.plan_dir, "c", "pending")
        self.poll()
        self.assertEqual(len(self.inbox("reviewer")), 2)
        code, out = self.cli("start", "c")
        self.assertEqual(code, 0, out)
        self.assertEqual(self.feat("c")["worktree"], "wave-3")


class HoldTests(GroupCase):
    def test_a_plan_rewritten_constantly_does_not_keep_the_group_held(self):
        self.cli("start", "a")
        for fid in "abc":
            self.commit(fid)
            self.send("specifier", "reviewer", fid)
        path = planlib.plan_path(self.plan_dir)
        with mock.patch.object(handoffd, "GROUP_SETTLE_S", 0.2):
            for _ in range(2):
                path.write_text(path.read_text(encoding="utf-8"), encoding="utf-8")
                self.poll()
                time.sleep(0.3)
        self.assertEqual(len(self.inbox("reviewer")), 3)


class GroupValidationTests(GroupCase):
    def errors(self, features):
        self.write_plan(features)
        return "\n".join(planlib.validate(planlib.load(self.plan_dir), self.plan_dir)[0])

    def test_members_must_be_adjacent_independent_and_disjoint(self):
        self.assertIn("next to each other", self.errors(
            [feature("a", "g"), feature("x"), feature("b", "g")]))
        self.assertIn("at most 3", self.errors([feature(f, "g") for f in "abcd"]))
        self.assertIn("b depends on a", self.errors(
            [feature("a", "g"), feature("x", "g", ["a"]), feature("b", "g", ["x"])]))
        for left, right in (("src/api", "src/api/x.py"), ("src/**/*.py", "src/a/b.py"),
                            ("tests/**", "tests/api/*.py"), ("ARCHITECTURE.md", "ARCHITECTURE.md"),
                            ("src/api", "**/*.py"), ("src/api/", "src/*/handlers.py")):
            found = self.errors([feature("a", "g", paths=[left]), feature("b", "g", paths=[right])])
            self.assertIn(f"'{left}' and '{right}'", found)
        self.assertEqual(self.errors([feature("a", "g", paths=["src/a/**", "tests/a.py"]),
                                      feature("b", "g", paths=["src/ab/**", "tests/b.py"])]), "")

    def test_the_four_role_team_cannot_approve_a_parallel_group(self):
        (self.root / "swarmforge").mkdir()
        (self.root / "swarmforge" / "swarmforge.conf").write_text(
            "window specifier claude master\nwindow coder claude coder\n", encoding="utf-8")
        self.assertIn("only the two-agent team", self.errors(self.FEATURES))


class ApproveGhCheckTests(GroupCase):
    def test_a_github_origin_needs_push_permission(self):
        git(self.root, "remote", "set-url", "origin", "git@github.com:o/r.git")
        answers = [Result(0, '{"viewerPermission":"READ"}', "")]
        self.flow.gh = lambda args, cwd=None, timeout=0: answers[-1]
        code, out = self.cli("approve")
        self.assertEqual(code, 1, out)
        self.assertIn("permiso: READ", out)
        answers.append(Result(1, "", "error connecting to api.github.com"))
        code, out = self.cli("approve")
        self.assertEqual(code, 0, out)
        self.assertIn("Advertencia", out)
        answers.append(Result(127, "", "gh not found"))
        self.assertEqual(self.cli("approve")[0], 1)
        self.assertEqual(self.cli("approve", "--skip-gh-check")[0], 0)


class MetricsTests(GroupCase):
    def test_data_files_are_not_production_lines(self):
        for name in ("data.json", "seed.sql.gz", "schema.sql", "a.py"):
            (self.root / name).write_text("1\n2\n", encoding="utf-8")
        git(self.root, "add", "-A")
        git(self.root, "commit", "-q", "-m", "data")
        metrics = planlib.compute_metrics(self.base, "HEAD", [], cwd=self.root)
        self.assertEqual(metrics["prod_lines"], 4)


if __name__ == "__main__":
    unittest.main()
