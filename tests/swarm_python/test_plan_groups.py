"""Lane delivery through isolated worktrees, a bare origin and stub gh."""

import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

TESTS = Path(__file__).resolve().parent
sys.path.insert(0, str(TESTS))

from test_plan import decisions_md, feature_md  # noqa: E402
from test_plan_flow import git  # noqa: E402

from swarm_python import plan as planlib  # noqa: E402
from swarm_python import plan_cli, plan_lanes  # noqa: E402
from swarm_python.entrypoints import done_with_current, handoffd, ready_for_next, swarm_handoff  # noqa: E402
from swarm_python.handoff.format import body, header_field  # noqa: E402
from swarm_python.plan_flow import PlanFlow, Result  # noqa: E402

def feature(fid, depends_on=(), paths=None):
    f = {"id": fid, "title": fid.upper(), "summary": f"Summary of {fid}", "depends_on": list(depends_on),
         "allowed_paths": paths or [f"src/{fid}/**"], "acceptance": [f"{fid} works"], "est_lines": 100,
         "status": "pending"}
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
            if head in self.prs:
                return Result(1, "", "PR already exists")
            self.prs[head] = {"state": "OPEN", "baseRefName": args[3], "headRefName": head,
                              "headRefOid": oid, "mergeCommit": None, "url": f"https://x.test/pr/{head}"}
            return Result(0, self.prs[head]["url"], "")
        if args[:2] == ["pr", "view"]:
            found = next((p for p in self.prs.values() if args[2] in (p["url"], p["headRefName"])), None)
            return Result(0, json.dumps(found), "") if found else Result(1, "", "no pr")
        return Result(0, "[]", "")


class LaneCase(unittest.TestCase):
    FEATURES = [feature("a")] + [feature(fid, ["a"]) for fid in "bcde"]

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        tmp = Path(tmp.name).resolve()
        for patch in (mock.patch.dict(os.environ, {"SWARMFORGE_APPROVALS_DIR": str(tmp / "approvals")}),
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
        for role in ["specifier", *(f"{kind}-{n}" for n in range(1, 4) for kind in ("coder", "reviewer"))]:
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

    def write_plan(self, features, pid="mod", **extra):
        (self.plan_dir / "features").mkdir(parents=True, exist_ok=True)
        (self.plan_dir / "general.md").write_text("overview\n", encoding="utf-8")
        (self.plan_dir / "decisions.md").write_text(decisions_md(), encoding="utf-8")
        for i, f in enumerate(features, 1):
            name = planlib.expected_feature_name(i, len(features), f["id"])
            (self.plan_dir / "features" / name).write_text(feature_md(f["id"]), encoding="utf-8")
        planlib.save(self.plan_dir, {"id": pid, "title": "Module", "status": "draft",
                                     "general_file": "general.md", "features": features, **extra})

    def feat(self, fid):
        return planlib.feature_by_id(planlib.load(self.plan_dir), fid)

    def wave(self, fid):
        return self.root / ".worktrees" / self.feat(fid)["worktree"]

    def cli(self, *argv):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = plan_cli.main(list(argv), plan_dir=self.plan_dir, env={}, flow=self.flow)
        return code, out.getvalue()

    def reply(self, fid, verdict=None):
        lane = self.feat(fid)["lane"]
        coder, reviewer = f"coder-{lane}", f"reviewer-{lane}"
        sender = reviewer if verdict else coder
        recipient = {"pass": "specifier", "fail": coder}.get(verdict, reviewer)
        for mail in self.inbox(sender):
            mail.unlink()
        plan_lanes.apply_transition(self.plan_dir, sender, [recipient], fid, verdict)
        commit = git(self.wave(fid), "rev-parse", "--short=10", "HEAD")
        headers = [("role", sender), ("task", fid), ("plan_id", planlib.load(self.plan_dir)["id"]),
                   ("commit", commit)]
        if verdict:
            headers.append(("verdict", verdict))
        self.flow._write_outbox(self.roles, sender, sender, recipient, "git_handoff", headers,
                                f"work_in {self.wave(fid)} {commit}\n\nImplemented {fid}.")
        self.poll()

    def merge(self, head, squash=False):
        pr = self.gh.prs[head]
        base = pr["baseRefName"]
        path = self.root / ".worktrees" / ("merge-" + base.replace("/", "-"))
        if not path.exists():
            git(self.root, "worktree", "add", "-q", "--detach", str(path), f"origin/{base}")
        if squash:
            git(path, "merge", "--squash", pr["headRefOid"])
            git(path, "commit", "-qm", f"squash {head}")
        else:
            git(path, "merge", "-q", "--no-ff", "-m", f"merge {head}", pr["headRefOid"])
        git(path, "push", "-q", "origin", f"HEAD:refs/heads/{base}")
        pr.update(state="MERGED", mergeCommit={"oid": git(path, "rev-parse", "HEAD")})
        self.poll()
        return pr["mergeCommit"]["oid"]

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


    def finish(self, fid):
        self.poll()
        self.commit(fid)
        self.reply(fid)
        self.reply(fid, "pass")


class LaneDeliveryTests(LaneCase):
    def lane_cli(self, entry, cwd, role, plan_id, fid, *args):
        result = subprocess.run(
            [sys.executable, "-B", entry.__file__, *args], cwd=cwd,
            env={**os.environ, "SWARMFORGE_ROLE": role, "SWARMFORGE_PLAN_ID": plan_id,
                 "SWARMFORGE_SLICE": fid, "SWARMFORGE_PLAN_DIR": str(self.plan_dir),
                 "PYTHONDONTWRITEBYTECODE": "1", "PYTHONUNBUFFERED": "1"},
            capture_output=True, text=True, timeout=15,
        )
        return result.returncode, result.stdout, result.stderr

    def finish_through_cli(self, fid):
        self.poll()
        self.commit(fid)
        lane = self.feat(fid)["lane"]
        pid = planlib.load(self.plan_dir)["id"]
        wave = self.wave(fid)
        commit = git(wave, "rev-parse", "--short=10", "HEAD")
        for sender, recipient, verdict in ((f"coder-{lane}", f"reviewer-{lane}", ""),
                                           (f"reviewer-{lane}", "specifier", "verdict: pass\n")):
            [mail] = self.inbox(sender)
            role_worktree = Path(self.roles[sender]["worktree-path"])
            ready_cwd = wave if verdict else role_worktree
            self.assertEqual(header_field(mail, "plan_id"), pid)
            self.assertEqual(header_field(mail, "task"), fid)
            self.assertIn(f"work_in {wave} ", body(mail))
            self.assertEqual(self.lane_cli(ready_for_next, ready_cwd, sender, "stale", fid),
                             (0, "NO_TASK\n", ""))
            self.assertEqual(self.inbox(sender), [mail])
            self.assertFalse(self.inbox(sender, "in_process"))
            inbox = mail.parent.parent
            active = inbox / "in_process" / mail.name
            expected = (f"TASK: {active}\nFROM: {header_field(mail, 'from')}\nTYPE: git_handoff\n"
                        f"PRIORITY: 50\nTASK_NAME: {fid}\nPAYLOAD:\n{body(mail)}")
            self.assertEqual(self.lane_cli(ready_for_next, ready_cwd, sender, pid, fid), (0, expected, ""))
            self.assertFalse(self.inbox(sender))
            self.assertEqual(self.inbox(sender, "in_process"), [active])
            draft = self.state / "draft.md"
            draft.write_text(f"type: git_handoff\nto: {recipient}\npriority: 50\ntask: {fid}\n"
                             f"commit: {commit}\n{verdict}\n## Changes\n- Implemented {fid}.\n")
            code, stdout, stderr = self.lane_cli(swarm_handoff, wave, sender, pid, fid, str(draft))
            self.assertEqual(code, 0, stderr)
            self.assertTrue(stdout.startswith("HANDOFF QUEUED: "), stdout)
            self.assertFalse(draft.exists())
            completed = inbox / "completed" / mail.name
            self.assertEqual(self.lane_cli(done_with_current, wave, sender, pid, fid),
                             (0, f"COMPLETED: {completed}\nNO_TASK\n", ""))
            self.assertFalse(self.inbox(sender, "in_process"))
            self.assertTrue(completed.exists())
            self.poll()

    def test_five_slices_dispatch_and_publish_through_daemon(self):
        self.write_plan([{**self.FEATURES[0], "est_lines": 650}, *self.FEATURES[1:]])
        planlib.approve(self.plan_dir, "now")
        self.poll()
        self.assertEqual([self.feat(f)["status"] for f in "abcde"], ["coding"] + ["pending"] * 4)
        self.poll()
        [assignment] = self.inbox("coder-1")
        text = assignment.read_text()
        self.assertIn("from: swarmforge\n", text)
        self.assertIn("task: a\n", text)
        self.assertIn(f"work_in {self.wave('a')} {self.base}", text)
        self.assertFalse(self.inbox("reviewer-1"))
        self.assertEqual(git(self.wave("a"), "branch", "--show-current"), "swarmforge-wave-1")
        self.assertEqual(git(self.root, "rev-parse", "origin/feature/mod"), self.base)
        self.finish_through_cli("a")
        self.assertEqual(self.feat("b")["status"], "pending")
        merged = self.merge("swarm/mod/a")
        self.assertEqual([self.feat(f)["lane"] for f in "bcd"], [1, 2, 3])
        for fid in "bcd":
            self.assertEqual(git(self.wave(fid), "rev-parse", "HEAD"), merged)
        self.assertEqual(self.feat("e")["status"], "pending")
        self.finish_through_cli("b")
        self.assertEqual(self.feat("e")["lane"], 1)
        self.assertEqual(git(self.wave("e"), "rev-parse", "HEAD"), merged)
        self.finish_through_cli("e")
        self.finish_through_cli("d")
        self.finish_through_cli("c")
        self.assertEqual([self.feat(f)["status"] for f in "bcde"], ["awaiting_merge"] * 4)
        for fid in "edcb":
            self.assertNotIn("feature/mod", self.gh.prs)
            self.merge("swarm/mod/" + fid)
        general = self.gh.prs["feature/mod"]
        self.assertEqual(general["baseRefName"], "master")
        self.assertEqual(git(self.root, "rev-parse", "HEAD"), self.base)
        archive = self.state / "plan-archive" / "mod"
        self.assertEqual(planlib.load(archive)["status"], "done")
        self.assertFalse(planlib.exists(self.plan_dir))

    def test_dirty_wave_is_not_changed(self):
        self.write_plan([feature("a")])
        planlib.approve(self.plan_dir, "now")
        for lane in range(1, 4):
            wave = self.root / ".worktrees" / f"wave-{lane}"
            git(self.root, "worktree", "add", "-qb", f"swarmforge-wave-{lane}", str(wave), self.base)
            (wave / "mine.txt").write_text("keep\n")
        self.poll()
        self.assertEqual(self.feat("a")["status"], "pending")
        self.assertFalse(any(self.inbox(f"coder-{lane}") for lane in range(1, 4)))
        self.assertEqual((wave / "mine.txt").read_text(), "keep\n")
        self.assertIn("untracked file 'mine.txt'", (self.state / "logs" / "plan-flow.log").read_text())

    def test_wave_reuse_preserves_orphaned_commit(self):
        wave = self.root / ".worktrees" / "wave-1"
        git(self.root, "worktree", "add", "-qb", "swarmforge-wave-1", str(wave), self.base)
        git(wave, "commit", "-q", "--allow-empty", "-m", "left over")
        left = git(wave, "rev-parse", "HEAD")
        self.poll()
        self.assertEqual(self.feat("a")["lane"], 1)
        self.assertEqual(git(wave, "rev-parse", "HEAD"), self.base)
        self.assertEqual(git(self.root, "for-each-ref", "--format=%(objectname)", "refs/swarmforge/backup"), left)

    def test_approval_content_and_target_pin_gate_dispatch(self):
        general = self.plan_dir / "general.md"
        general.write_text("changed after approval\n")
        self.poll()
        self.assertEqual(self.feat("a")["status"], "pending")
        self.assertEqual(self.feat("a")["review_rounds"], 0)
        self.assertFalse(git(self.root, "ls-remote", "origin", "refs/heads/feature/*"))
        general.write_text("overview\n")
        plan = planlib.load(self.plan_dir)
        plan["target_branch"] = "other"
        planlib.save(self.plan_dir, plan)
        self.poll()
        self.assertEqual(self.feat("a")["status"], "pending")
        self.assertFalse(self.inbox("coder-1"))
        self.assertFalse(git(self.root, "ls-remote", "origin", "refs/heads/feature/*"))

    def test_rework_stays_on_the_same_wave(self):
        self.poll()
        self.poll()
        self.commit("a")
        tip = git(self.wave("a"), "rev-parse", "HEAD")
        self.reply("a")
        self.assertEqual(len(self.inbox("reviewer-1")), 1)
        self.reply("a", "fail")
        self.assertEqual(self.feat("a")["review_rounds"], 1)
        self.assertEqual(self.feat("a")["lane"], 1)
        self.assertEqual(git(self.wave("a"), "rev-parse", "HEAD"), tip)
        [rework] = self.inbox("coder-1")
        self.assertIn("verdict: fail", rework.read_text())
        self.assertFalse(self.gh.prs)

    def test_open_pr_holds_paths_but_failed_publish_holds_lane(self):
        self.write_plan([feature("a"), feature("b", paths=["src/a/**"]), feature("c")])
        planlib.approve(self.plan_dir, "now")
        self.poll()
        self.assertEqual([self.feat(f)["status"] for f in "abc"], ["coding", "pending", "coding"])
        gh = self.flow.gh
        self.flow.gh = lambda args, **kw: Result(1, "", "offline")
        self.finish("a")
        self.assertFalse(self.feat("a").get("pr_url"))
        self.assertEqual(self.feat("b")["status"], "pending")
        self.flow.gh = gh
        self.poll()
        self.assertIn("pr_url", self.feat("a"))
        self.assertEqual(self.feat("b")["status"], "pending")
        self.merge("swarm/mod/a")
        self.assertEqual(self.feat("b")["status"], "coding")

    def test_dependent_general_pr_waits_for_prior_merge_commit(self):
        self.write_plan([feature("a")])
        planlib.approve(self.plan_dir, "now")
        self.poll()
        self.finish("a")
        first_tip = self.merge("swarm/mod/a")
        self.write_plan([feature("b")], pid="next", depends_on_plan="mod")
        planlib.approve(self.plan_dir, "now")
        self.poll()
        self.assertEqual(self.feat("b")["base_commit"], first_tip)
        self.finish("b")
        self.merge("swarm/next/b")
        self.assertNotIn("feature/next", self.gh.prs)
        self.merge("feature/mod")
        self.assertEqual(self.gh.prs["feature/next"]["baseRefName"], "master")
        self.assertFalse(planlib.exists(self.plan_dir))

    def test_squashed_prior_general_pr_does_not_release_dependent_pr(self):
        self.write_plan([feature("a")])
        planlib.approve(self.plan_dir, "now")
        self.poll()
        self.finish("a")
        self.merge("swarm/mod/a")
        self.write_plan([feature("b")], pid="next", depends_on_plan="mod")
        planlib.approve(self.plan_dir, "now")
        self.poll()
        self.finish("b")
        self.merge("swarm/next/b")
        self.merge("feature/mod", squash=True)
        self.assertNotIn("feature/next", self.gh.prs)
        self.assertTrue(planlib.exists(self.plan_dir))
