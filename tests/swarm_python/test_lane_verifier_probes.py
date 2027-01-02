"""Independent verifier probes: lane scheduling/delivery invariants (S1, S2, S4)."""
from test_plan_groups import LaneCase, feature

from swarm_python import plan as planlib, plan_lanes, team
from swarm_python.handoff.validate import validate_route


class LaneVerifierProbes(LaneCase):
    def test_pr_open_overlap_and_general_refs(self):
        self.write_plan([feature("a")] + [feature(x, ["a"]) for x in "bcde"], target_branch="master")
        planlib.approve(self.plan_dir, "now")
        self.poll()
        self.assertEqual([self.feat(x)["status"] for x in "abcde"], ["coding"] + ["pending"] * 4)
        self.finish("a")
        self.assertEqual(self.feat("a")["status"], "awaiting_merge")
        self.assertIn(1, plan_lanes.available_lanes(planlib.load(self.plan_dir), 3))
        self.assertTrue(validate_route("coder-1", ["reviewer-2"], "git_handoff", team.LANES))
        self.merge("swarm/mod/a")
        self.assertEqual([self.feat(x).get("lane") for x in "bcde"], [1, 2, 3, None])
        self.finish("b")
        self.assertEqual(self.feat("e")["lane"], 1)
        for x in "ced":
            self.finish(x)
        for x in "abcde":
            self.merge("swarm/mod/" + x)
        self.assertEqual(self.gh.prs["feature/mod"]["baseRefName"], "master")
        self.assertTrue((self.state / "plan-archive" / "mod" / "delivery.json").is_file())

    def test_overlap_and_squashed_prior_plan_stay_blocked(self):
        self.write_plan([feature("a"), feature("b", [], ["src/a/**"])])
        planlib.approve(self.plan_dir, "now")
        plan_lanes.assign_feature(self.plan_dir, "a", 1, 3)
        before = (self.plan_dir / "plan.json").read_bytes()
        with self.assertRaises(planlib.PlanError):
            plan_lanes.assign_feature(self.plan_dir, "b", 2, 3)
        self.assertEqual((self.plan_dir / "plan.json").read_bytes(), before)
