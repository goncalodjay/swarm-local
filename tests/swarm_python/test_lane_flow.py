"""Recovery and ref safeguards at the lane delivery boundary."""
import json
from unittest import mock

from test_plan_groups import LaneCase, feature, git

from swarm_python import plan as planlib
from swarm_python.handoff.format import header_field
from swarm_python.plan_flow import PlanFlow, Result


class LaneRecoveryTests(LaneCase):
    def test_assignment_survives_restart_after_outbox_write_without_duplicate(self):
        def interrupted(*args, **kwargs):
            result = write(*args, **kwargs)
            raise OSError(f"lost queue acknowledgement for {result.name}")

        write = self.flow._write_outbox
        with mock.patch.object(self.flow, "_write_outbox", interrupted):
            self.poll()
        self.assertEqual(self.feat("a")["status"], "coding")
        self.flow = PlanFlow(self.root, gh=self.gh, poll_interval=0)
        self.poll()
        self.poll()
        [assignment] = self.inbox("coder-1")
        self.assertEqual(header_field(assignment, "plan_id"), "mod")
        self.assertEqual(header_field(assignment, "task"), "a")
        self.assertEqual(self.feat("a")["review_rounds"], 0)

    def test_pass_from_another_plan_does_not_publish_the_current_slice(self):
        self.poll()
        self.poll()
        self.commit("a")
        self.reply("a")
        with mock.patch.object(self.flow, "_write_outbox", wraps=self.flow._write_outbox) as writer:
            def use_stale_id(*args, **kwargs):
                args = list(args)
                args[5] = [(k, "old" if k == "plan_id" else v) for k, v in args[5]]
                return writer._mock_wraps(*args, **kwargs)

            writer.side_effect = use_stale_id
            self.reply("a", "pass")
        self.assertFalse(git(self.root, "ls-remote", "origin", "refs/heads/swarm/*"))
        self.assertEqual(self.feat("a")["status"], "awaiting_merge")
        self.assertNotIn("final_commit", self.feat("a"))

    def test_independent_plan_starts_at_target_before_prior_general_merge(self):
        self.write_plan([feature("a")])
        planlib.approve(self.plan_dir, "now")
        self.poll()
        self.finish("a")
        prior_tip = self.merge("swarm/mod/a")
        self.write_plan([feature("b")], pid="next")
        planlib.approve(self.plan_dir, "now")
        self.poll()
        self.assertNotEqual(prior_tip, self.base)
        self.assertEqual(self.feat("b")["base_commit"], self.base)
        self.assertEqual(self.gh.prs["feature/mod"]["state"], "OPEN")

    def test_deleted_general_base_is_not_recreated_from_stale_start(self):
        self.poll()
        git(self.root, "push", "origin", "--delete", "feature/mod")
        self.poll()
        self.assertEqual(self.feat("a")["status"], "coding")
        self.assertEqual(git(self.root, "ls-remote", "origin", "refs/heads/feature/mod"), "")

    def test_narrow_fetch_config_does_not_hide_deleted_general_base(self):
        self.poll()
        git(self.root, "config", "remote.origin.fetch", "+refs/heads/master:refs/remotes/origin/master")
        origin = git(self.root, "remote", "get-url", "origin")
        git(origin, "update-ref", "-d", "refs/heads/feature/mod")
        self.poll()
        self.assertEqual(self.feat("a")["status"], "coding")
        self.assertFalse(git(self.root, "ls-remote", "origin", "refs/heads/feature/mod"))
        log = (self.state / "logs" / "plan-flow.log").read_text()
        self.assertIn("'feature/mod' disappeared or no longer contains its last observed tip.", log)

    def test_branch_creation_recovers_when_push_succeeds_without_acknowledgement(self):
        run = PlanFlow._g

        def lose_ack(flow, *args, **kwargs):
            result = run(flow, *args, **kwargs)
            if args[0] == "push" and args[-1].endswith(":refs/heads/feature/mod"):
                self.assertEqual(result.rc, 0)
                return Result(1, "", "lost push acknowledgement")
            return result

        with mock.patch.object(PlanFlow, "_g", lose_ack):
            self.poll()
        self.assertEqual(self.feat("a")["status"], "pending")
        self.assertFalse(self.inbox("coder-1"))
        self.assertEqual(git(self.root, "ls-remote", "origin", "refs/heads/feature/mod").split()[0], self.base)
        self.flow = PlanFlow(self.root, gh=self.gh, poll_interval=0)
        self.poll()
        self.poll()
        self.assertEqual(self.feat("a")["base_commit"], self.base)
        [assignment] = self.inbox("coder-1")
        self.assertEqual(header_field(assignment, "plan_id"), "mod")

    def test_reapproval_cannot_retarget_an_existing_general_branch(self):
        dirty = []
        for lane in range(1, 4):
            wave = self.root / ".worktrees" / f"wave-{lane}"
            git(self.root, "worktree", "add", "-qb", f"swarmforge-wave-{lane}", str(wave), self.base)
            dirty.append(wave / "mine.txt")
            dirty[-1].touch()
        self.poll()
        git(self.root, "push", "origin", "HEAD:refs/heads/other")
        plan = planlib.load(self.plan_dir)
        plan["target_branch"] = "other"
        planlib.save(self.plan_dir, plan)
        planlib.approve(self.plan_dir, "later")
        for path in dirty:
            path.unlink()
        self.poll()
        self.poll()
        self.assertEqual(self.feat("a")["status"], "pending")
        self.assertEqual(self.feat("a")["review_rounds"], 0)
        self.assertFalse(any(self.inbox(f"coder-{lane}") for lane in range(1, 4)))
        self.assertFalse(self.gh.prs)
        self.assertFalse(git(self.root, "ls-remote", "origin", "refs/heads/swarm/*"))

    def test_dependent_pr_waits_for_the_reported_merge_to_reach_target(self):
        self.write_plan([feature("a")])
        planlib.approve(self.plan_dir, "now")
        self.poll()
        self.finish("a")
        self.merge("swarm/mod/a")
        self.write_plan([feature("b")], pid="next", depends_on_plan="mod")
        planlib.approve(self.plan_dir, "now")
        self.poll()
        self.finish("b")
        unrelated_tip = self.merge("swarm/next/b")
        pr = self.gh.prs["feature/mod"]
        git(self.root, "push", "origin", f"{pr['headRefOid']}:refs/heads/master")
        pr.update(state="MERGED", mergeCommit={"oid": unrelated_tip})
        self.poll()
        self.assertNotIn("feature/next", self.gh.prs)
        self.assertEqual(self.feat("b")["status"], "merged")
        self.assertFalse((self.state / "plan-archive" / "next").exists())

    def test_dependent_pr_accepts_prior_review_fix_in_the_verified_merge(self):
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
        pr = self.gh.prs["feature/mod"]
        work = self.root / ".worktrees" / "merge-feature-mod"
        git(work, "commit", "-q", "--allow-empty", "-m", "address general review")
        git(work, "push", "-q", "origin", "HEAD:refs/heads/feature/mod")
        pr["headRefOid"] = git(work, "rev-parse", "HEAD")
        self.assertNotIn("feature/next", self.gh.prs)
        self.merge("feature/mod")
        self.assertEqual(self.gh.prs["feature/next"]["baseRefName"], "master")
        self.assertFalse(planlib.exists(self.plan_dir))

    def test_foreign_repository_at_wave_path_is_not_moved(self):
        wave = self.root / ".worktrees" / "wave-1"
        origin = git(self.root, "remote", "get-url", "origin")
        git(self.root, "clone", "-q", "--branch", "master", origin, str(wave))
        git(wave, "branch", "-m", "swarmforge-wave-1")
        git(self.root, "commit", "-q", "--allow-empty", "-m", "advance target")
        git(self.root, "push", "-q", "origin", "master")
        git(wave, "fetch", "-q", "origin")
        self.poll()
        self.assertEqual(git(wave, "rev-parse", "HEAD"), self.base)
        self.assertEqual(self.feat("a")["lane"], 2)
        self.assertEqual(self.feat("a")["base_commit"], git(self.root, "rev-parse", "HEAD"))
        self.assertFalse(self.inbox("coder-1"))

    def test_wrong_general_pr_head_does_not_archive(self):
        self.write_plan([feature("a")])
        planlib.approve(self.plan_dir, "now")
        self.poll()
        self.finish("a")

        def wrong_create(args, **kwargs):
            result = self.gh(args, **kwargs)
            if args[:2] == ["pr", "create"] and args[5] == "feature/mod":
                self.gh.prs["feature/mod"]["headRefOid"] = self.base
            return result

        self.flow.gh = wrong_create
        tip = self.merge("swarm/mod/a")
        self.assertNotEqual(tip, self.base)
        self.assertFalse((self.state / "plan-archive" / "mod").exists())
        self.assertEqual(self.feat("a")["status"], "merged")
        self.flow.gh = self.gh
        self.gh.prs["feature/mod"]["headRefOid"] = tip
        self.poll()
        self.assertFalse(planlib.exists(self.plan_dir))
        self.assertTrue((self.state / "plan-archive" / "mod").exists())

    def test_no_dependent_dispatch_without_merge_evidence(self):
        self.poll()
        self.assertEqual(self.cli("set-status", "a", "merged", "--force"),
                         (0, "Feature a: estado cambiado a merged.\n"))
        self.poll()
        self.assertEqual(self.feat("b")["status"], "pending")
        self.assertFalse(self.inbox("coder-2"))
        self.assertFalse(self.gh.prs)

    def test_rebase_requeues_idle_slice_and_keeps_its_previous_commits(self):
        self.poll()
        self.poll()
        self.commit("a")
        waved = self.wave("a")
        old = git(waved, "rev-parse", "HEAD")
        [mail] = self.inbox("coder-1")
        mail.unlink()
        code, output = self.cli("rebase", "a")
        self.assertEqual((code, output), (0, "Feature 'a' is back in 'pending'; the daemon will dispatch it again.\n"))
        self.assertEqual(self.feat("a")["status"], "pending")
        self.assertEqual(git(waved, "rev-parse", "HEAD"), old)
        self.poll()
        self.poll()
        self.assertEqual(self.feat("a")["status"], "coding")
        self.assertEqual(self.feat("a")["review_rounds"], 0)
        self.assertEqual(git(waved, "rev-parse", "HEAD"), self.base)
        self.assertEqual(git(self.root, "for-each-ref", "--format=%(objectname)", "refs/swarmforge/backup"), old)
        [assignment] = self.inbox("coder-1")
        self.assertEqual(header_field(assignment, "plan_id"), "mod")

    def test_rebase_waits_for_an_assignment_still_in_the_daemon_outbox(self):
        self.poll()
        self.assertFalse(self.inbox("coder-1"))
        self.assertEqual(self.cli("rebase", "a"), (1, "No se pudo reabrir 'a': Lane 1 still has work in its mailboxes.\n"))
        self.assertEqual(self.feat("a")["status"], "coding")
        self.assertEqual(self.feat("a")["review_rounds"], 0)
        self.poll()
        [assignment] = self.inbox("coder-1")
        self.assertEqual(header_field(assignment, "task"), "a")

    def test_rebase_does_not_reset_wave_or_role_worktrees_with_pending_mail(self):
        self.poll()
        self.poll()
        code, output = self.cli("rebase", "a")
        self.assertEqual((code, output), (1, "No se pudo reabrir 'a': Lane 1 still has work in its mailboxes.\n"))
        self.assertEqual(self.feat("a")["status"], "coding")
        self.assertEqual(len(self.inbox("coder-1")), 1)
        self.assertEqual(git(self.wave("a"), "rev-parse", "HEAD"), self.base)


class LaneDeliveryRegressionTests(LaneCase):
    def _merge_without_poll(self, branch):
        pr = self.gh.prs[branch]
        target = pr["baseRefName"]
        path = self.root / ".worktrees" / ("merge-race-" + target.replace("/", "-"))
        if not path.exists():
            git(self.root, "worktree", "add", "-q", "--detach", str(path), f"origin/{target}")
        git(path, "merge", "-q", "--no-ff", "-m", f"merge {branch}", pr["headRefOid"])
        git(path, "push", "-q", "origin", f"HEAD:refs/heads/{target}")
        oid = git(path, "rev-parse", "HEAD")
        pr.update(state="MERGED", mergeCommit={"oid": oid})
        return oid

    def _awaiting_slice(self):
        self.write_plan([feature("a"), feature("b")], auto_publish=False)
        planlib.approve(self.plan_dir, "now")
        self.poll()
        self.commit("a")
        final = git(self.wave("a"), "rev-parse", "HEAD")
        planlib.update_feature(self.plan_dir, "a", status="awaiting_merge", final_commit=final)
        return final

    def test_slice_created_and_merged_before_first_view_is_recorded_and_marked_merged(self):
        final = self._awaiting_slice()
        gh = self.gh

        def fast_merge(args, cwd=None, timeout=0):
            result = gh(args, cwd=cwd, timeout=timeout)
            if args[:2] == ["pr", "create"] and args[5] == "swarm/mod/a":
                self._merge_without_poll("swarm/mod/a")
            return result

        self.flow.gh = fast_merge
        try:
            published = self.flow.publish("a")
        finally:
            self.flow.gh = gh
        self.assertTrue(published.ok, published.message)
        self.assertEqual(self.feat("a")["pr_url"], "https://x.test/pr/swarm/mod/a")
        self.assertEqual(self.feat("a")["status"], "awaiting_merge")
        self.poll()
        merged = self.feat("a")
        self.assertEqual(merged["status"], "merged")
        self.assertEqual(merged["final_commit"], final)
        self.assertEqual(merged["merge_commit"], self.gh.prs["swarm/mod/a"]["mergeCommit"]["oid"])

    def test_merged_view_for_another_branch_base_or_commit_is_rejected(self):
        self._awaiting_slice()
        for field, value in (("baseRefName", "master"), ("headRefName", "swarm/mod/other"),
                             ("headRefOid", self.base)):
            with self.subTest(field=field):
                self.gh.prs.pop("swarm/mod/a", None)

                def wrong_pr(args, cwd=None, timeout=0, field=field, value=value):
                    result = self.gh(args, cwd=cwd, timeout=timeout)
                    if args[:2] == ["pr", "create"] and args[5] == "swarm/mod/a":
                        self.gh.prs["swarm/mod/a"][field] = value
                        self.gh.prs["swarm/mod/a"]["state"] = "MERGED"
                    return result

                self.flow.gh = wrong_pr
                try:
                    result = self.flow.publish("a")
                finally:
                    self.flow.gh = self.gh
                self.assertFalse(result.ok)
                self.assertNotIn("pr_url", self.feat("a"))
                self.assertEqual(self.feat("a")["status"], "awaiting_merge")

    def test_general_pr_merged_before_first_view_is_archived(self):
        self.write_plan([feature("a")])
        planlib.approve(self.plan_dir, "now")
        self.poll()
        gh = self.gh

        def fast_merge(args, cwd=None, timeout=0):
            result = gh(args, cwd=cwd, timeout=timeout)
            if args[:2] == ["pr", "create"] and args[5] == "feature/mod":
                self._merge_without_poll("feature/mod")
            return result

        self.flow.gh = fast_merge
        try:
            self.finish("a")
            self.merge("swarm/mod/a")
        finally:
            self.flow.gh = gh
        archive = self.state / "plan-archive" / "mod"
        self.assertFalse(planlib.exists(self.plan_dir))
        self.assertEqual(planlib.load(archive)["status"], "done")
        record = json.loads((archive / "delivery.json").read_text(encoding="utf-8"))
        self.assertEqual(record["general_pr"]["url"], "https://x.test/pr/feature/mod")

    def test_auto_next_false_bootstraps_without_dispatch_and_sync_does_not_dispatch(self):
        self.write_plan([feature("a"), feature("b")], auto_next=False)
        planlib.approve(self.plan_dir, "now")
        self.poll()
        self.assertEqual(self.feat("a")["status"], "pending")
        self.assertEqual(self.feat("b")["status"], "pending")
        self.assertFalse(self.inbox("coder-1"))
        self.assertEqual(git(self.root, "rev-parse", "origin/feature/mod"), self.base)
        record = json.loads((self.plan_dir / "delivery.json").read_text(encoding="utf-8"))
        self.assertEqual(record["start"], self.base)

        code, _ = self.cli("sync")
        self.assertEqual(code, 0)
        self.assertEqual(self.feat("a")["status"], "pending")
        self.assertEqual(self.feat("b")["status"], "pending")
        self.assertFalse(any(self.inbox(f"coder-{n}") for n in range(1, 4)))

        planlib.update_feature(self.plan_dir, "a", status="awaiting_merge", lane=1, worktree="wave-1",
                               base_commit=self.base, final_commit=self.base)
        published = self.flow.publish("a")
        self.assertTrue(published.ok, published.message)
        self.assertTrue(self.feat("a")["pr_url"])
        self.assertEqual(self.feat("b")["status"], "pending")
