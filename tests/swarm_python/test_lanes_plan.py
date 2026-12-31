"""Independent fixtures for lane plan schema, reservations, and delivery state."""

import contextlib
import io
import os
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest import mock

SCRIPTS = Path(__file__).resolve().parents[2] / "template" / "swarmforge" / "scripts"
sys.path.insert(0, str(SCRIPTS))

from swarm_python import plan as planlib  # noqa: E402
from swarm_python import plan_cli  # noqa: E402
from swarm_python import plan_lanes  # noqa: E402
from swarm_python import team  # noqa: E402
from swarm_python.handoff.validate import validate  # noqa: E402


def slice_(fid, depends=(), status="pending", paths=None, **extra):
    value = {
        "id": fid,
        "title": fid.title(),
        "summary": f"Summary of {fid}",
        "depends_on": list(depends),
        "allowed_paths": list(paths) if paths is not None else [f"src/{fid}/**"],
        "acceptance": [f"{fid} works"],
        "est_lines": 400,
        "status": status,
    }
    value.update(extra)
    return value


class LanePlanCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name) / "project"
        self.plan_dir = self.root / ".swarmforge" / "plan"
        self.roles_file = self.root / ".swarmforge" / "roles.tsv"
        self.roles_file.parent.mkdir(parents=True)
        self.roles_file.write_text(
            "".join(
                f"{role}\tagent\t{self.root}\n"
                for role in (
                    "specifier", "coder-1", "reviewer-1", "coder-2", "reviewer-2",
                    "coder-3", "reviewer-3",
                )
            ),
            encoding="utf-8",
        )
        conf = self.root / "swarmforge" / "swarmforge.conf"
        conf.parent.mkdir()
        conf.write_text(
            "lanes 3\nwindow specifier claude master\n"
            "window coder pi coder\nwindow reviewer claude reviewer\n",
            encoding="utf-8",
        )
        approvals = mock.patch.dict(
            os.environ, {"SWARMFORGE_APPROVALS_DIR": str(Path(self._tmp.name) / "approvals")}
        )
        approvals.start()
        self.addCleanup(approvals.stop)

    def write_plan(self, features, status="approved", **extra):
        value = {
            "id": "checkout",
            "title": "Checkout",
            "status": status,
            "general_file": "general.md",
            "target_branch": "master",
            "base_branch": "feature/checkout",
            "features": features,
        }
        value.update(extra)
        (self.plan_dir / "features").mkdir(parents=True, exist_ok=True)
        (self.plan_dir / "general.md").write_text("overview\n", encoding="utf-8")
        (self.plan_dir / "decisions.md").write_text(
            "".join(f"## D{n}: Question?\nDecision: Answer {n}\n\n" for n in range(1, 6)),
            encoding="utf-8",
        )
        for position, feature in enumerate(features, 1):
            name = planlib.expected_feature_name(position, len(features), feature["id"])
            (self.plan_dir / "features" / name).write_text(
                f"# {feature['id']}\n\n## Behavior\nBehavior.\n\n"
                "## Edge cases\nEdge.\n\n## Acceptance examples\nExample.\n\n"
                "## Out of scope\nNothing else.\n\n## Files\nsrc/x.py\n",
                encoding="utf-8",
            )
        planlib.save(self.plan_dir, value)
        if status == "approved":
            planlib.record_approval(self.plan_dir)
        return value

    def load(self):
        return planlib.load(self.plan_dir)

    def feature(self, fid):
        return planlib.feature_by_id(self.load(), fid)


class SchemaTests(LanePlanCase):
    def test_lane_delivery_fields_and_numeric_lane_validate(self):
        self.write_plan([slice_("base", lane=2)], depends_on_plan="accounts")
        errors, warnings = planlib.validate(self.load(), self.plan_dir)
        self.assertEqual(errors, [])
        self.assertEqual(warnings, [])

    def test_invalid_plan_and_slice_fields_are_errors(self):
        cases = (
            ({"id": "Bad id"}, "id"),
            ({"target_branch": "swarm/checkout"}, "target_branch"),
            ({"depends_on_plan": "Bad dependency"}, "depends_on_plan"),
            ({"depends_on_plan": "checkout"}, "depends_on_plan"),
        )
        for extra, field in cases:
            with self.subTest(field=field, value=extra.get(field)):
                plan = self.write_plan([slice_("base")], **extra)
                errors, _ = planlib.validate(plan, self.plan_dir)
                self.assertTrue(any(field in error for error in errors), errors)
        for lane in (True, "1", 0, 4, 1.5):
            with self.subTest(lane=lane):
                plan = self.write_plan([slice_("base", lane=lane)])
                errors, _ = planlib.validate(plan, self.plan_dir)
                self.assertTrue(any("lane" in error for error in errors), errors)

    def test_estimates_above_the_guide_remain_advisory(self):
        plan = self.write_plan([slice_("base", est_lines=5000)])
        errors, warnings = planlib.validate(plan, self.plan_dir)
        self.assertEqual(errors, [])
        self.assertTrue(any("advisory only" in warning for warning in warnings))

    def test_lane_plans_use_dependencies_and_paths_instead_of_groups(self):
        plan = self.write_plan([slice_("base", group="shared")])
        errors, _ = planlib.validate(plan, self.plan_dir)
        self.assertTrue(any("group" in error.lower() for error in errors), errors)

    def test_lane_slices_do_not_enter_the_quad_architect_state(self):
        plan = self.write_plan([slice_("base", status="arch", lane=1)])
        errors, _ = planlib.validate(plan, self.plan_dir)
        self.assertTrue(any("arch" in error for error in errors), errors)


class ApprovalTests(LanePlanCase):
    def test_approval_pins_refs_without_contacting_github(self):
        self.write_plan(
            [slice_("base")], status="draft", depends_on_plan="accounts"
        )
        with mock.patch.object(plan_cli, "_gh_problem") as github:
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                code = plan_cli.main(["approve"], plan_dir=self.plan_dir, env={})
        self.assertEqual(code, 0)
        github.assert_not_called()
        pins = planlib.approval_pins(self.plan_dir)
        self.assertEqual(pins["base_branch"], "feature/checkout")
        self.assertEqual(pins["target_branch"], "master")
        self.assertEqual(pins["depends_on_plan"], "accounts")
        self.assertEqual(pins["plan_id"], "checkout")

    def test_lane_approval_derives_the_general_branch_from_the_plan_id(self):
        plan = self.write_plan([slice_("base")], status="draft")
        plan.pop("base_branch")
        plan.pop("target_branch")
        planlib.save(self.plan_dir, plan)
        with mock.patch.object(planlib, "detect_base_branch", return_value="main"), \
                mock.patch.object(plan_cli, "_gh_problem") as github:
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(plan_cli.main(["approve"], plan_dir=self.plan_dir, env={}), 0)
        github.assert_not_called()
        self.assertEqual(self.load()["base_branch"], "feature/checkout")
        self.assertEqual(self.load()["target_branch"], "main")

    def test_assignment_refuses_a_changed_approval_ref_without_mutation(self):
        self.write_plan([slice_("base")])
        plan = self.load()
        plan["target_branch"] = "develop"
        planlib.save(self.plan_dir, plan)
        before = self.plan_dir.joinpath("plan.json").read_bytes()
        with self.assertRaisesRegex(planlib.PlanError, "target_branch"):
            plan_lanes.assign_feature(self.plan_dir, "base", 1, base_commit="abc123")
        self.assertEqual(self.plan_dir.joinpath("plan.json").read_bytes(), before)


class ReservationTests(LanePlanCase):
    def test_five_slice_contract_waits_for_base_then_uses_three_lanes(self):
        features = [slice_("base")] + [slice_(f"part-{n}", ["base"]) for n in range(1, 5)]
        self.write_plan(features)
        self.assertEqual([f["id"] for f in plan_lanes.ready_features(self.load(), 3)], ["base"])
        planlib.set_feature_status(self.plan_dir, "base", "merged", force=True)
        self.assertEqual(
            [f["id"] for f in plan_lanes.ready_features(self.load(), 3)],
            ["part-1", "part-2", "part-3", "part-4"],
        )
        for lane in (1, 2, 3):
            assigned = plan_lanes.assign_feature(
                self.plan_dir, f"part-{lane}", lane, base_commit=f"base-{lane}"
            )
            self.assertEqual(assigned["status"], "coding")
            self.assertEqual(assigned["lane"], lane)
            self.assertEqual(assigned["worktree"], f"wave-{lane}")
            self.assertEqual(assigned["base_commit"], f"base-{lane}")
        self.assertEqual(plan_lanes.available_lanes(self.load(), 3), [])
        self.assertEqual(plan_lanes.ready_features(self.load(), 3), [])

    def test_pr_open_reuses_the_lane_but_paths_stay_reserved_until_merge(self):
        self.write_plan([
            slice_("one", status="review", lane=1, paths=["src/shared/**"]),
            slice_("two"),
            slice_("overlap", paths=["src/shared/new.py"]),
        ])
        self.assertEqual(plan_lanes.available_lanes(self.load(), 3), [2, 3])
        plan = self.load()
        self.assertEqual([f["id"] for f in plan_lanes.ready_features(plan, 3)], ["two"])
        self.assertTrue(any("overlap" in e for e in plan_lanes.assignment_errors(plan, "overlap", 2, 3)))

        planlib.apply_handoff_transition(
            self.plan_dir, "reviewer-1", ["specifier"], "one", "pass"
        )
        self.assertEqual(plan_lanes.available_lanes(self.load(), 3), [2, 3])
        opened = plan_lanes.mark_pr_open(
            self.plan_dir, "one", pr_url="https://example.test/pr/1", final_commit="deadbeef"
        )
        self.assertEqual(opened["pr_url"], "https://example.test/pr/1")
        self.assertEqual(opened["final_commit"], "deadbeef")
        self.assertEqual(opened["status"], "awaiting_merge")
        self.assertEqual(opened["lane"], 1)
        self.assertEqual(plan_lanes.available_lanes(self.load(), 3), [1, 2, 3])
        self.assertTrue(plan_lanes.assignment_errors(self.load(), "overlap", 1, 3))

        merged = plan_lanes.mark_merged(self.plan_dir, "one", merge_commit="cafebabe")
        self.assertEqual(merged["status"], "merged")
        self.assertEqual(merged["merge_commit"], "cafebabe")
        self.assertEqual(merged["lane"], 1)
        self.assertEqual(plan_lanes.assignment_errors(self.load(), "overlap", 1, 3), [])

    def test_merge_requires_an_open_pr(self):
        self.write_plan([slice_("one", status="awaiting_merge", lane=1)])
        before = self.plan_dir.joinpath("plan.json").read_bytes()
        with self.assertRaisesRegex(planlib.PlanError, "PR"):
            plan_lanes.mark_merged(self.plan_dir, "one")
        self.assertEqual(self.plan_dir.joinpath("plan.json").read_bytes(), before)

    def test_rejected_assignment_leaves_every_feature_and_counter_unchanged(self):
        self.write_plan([slice_("one", status="coding", lane=1), slice_("two")])
        before = self.plan_dir.joinpath("plan.json").read_bytes()
        with self.assertRaisesRegex(planlib.PlanError, "Lane 1"):
            plan_lanes.assign_feature(self.plan_dir, "two", 1, base_commit="abc")
        self.assertEqual(self.plan_dir.joinpath("plan.json").read_bytes(), before)

    def test_concurrent_assignments_to_one_lane_have_one_winner(self):
        self.write_plan([slice_("one"), slice_("two")])
        with mock.patch.object(planlib, "LOCK_POLL", 0.001):
            with ThreadPoolExecutor(max_workers=2) as pool:
                futures = [
                    pool.submit(plan_lanes.assign_feature, self.plan_dir, fid, 1, 3, f"base-{fid}")
                    for fid in ("one", "two")
                ]
                outcomes = []
                for future in futures:
                    try:
                        outcomes.append(future.result()["id"])
                    except planlib.PlanError as error:
                        outcomes.append(str(error))
        winners = [value for value in outcomes if value in ("one", "two")]
        self.assertEqual(len(winners), 1, outcomes)
        loser = "two" if winners[0] == "one" else "one"
        self.assertEqual(self.feature(loser)["status"], "pending")
        self.assertNotIn("lane", self.feature(loser))
        self.assertEqual(self.feature(winners[0])["base_commit"], f"base-{winners[0]}")


class CliAndRepairTests(LanePlanCase):
    def test_awaiting_merge_rework_keeps_its_lane(self):
        self.write_plan([slice_("one", status="awaiting_merge", lane=2, worktree="wave-2")])
        planlib.set_feature_status(self.plan_dir, "one", "coding")
        self.assertEqual(self.feature("one")["lane"], 2)
        self.assertEqual(self.feature("one")["worktree"], "wave-2")

    def test_manual_transitions_allow_distinct_lanes_and_enforce_occupancy(self):
        self.write_plan([
            slice_("one", status="coding", lane=1),
            slice_("two", lane=2),
            slice_("three", lane=2),
        ])
        planlib.set_feature_status(self.plan_dir, "two", "coding")
        self.assertEqual(self.feature("two")["status"], "coding")
        with self.assertRaisesRegex(planlib.TransitionError, "Lane 2"):
            planlib.set_feature_status(self.plan_dir, "three", "coding")
        self.assertEqual(self.feature("three")["status"], "pending")

    def test_status_shows_delivery_refs_lanes_and_ready_slices(self):
        self.write_plan(
            [slice_("one", status="awaiting_merge", lane=1), slice_("two")],
            depends_on_plan="accounts",
        )
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = plan_cli.main(["status"], plan_dir=self.plan_dir, env={})
        self.assertEqual(code, 0)
        text = out.getvalue()
        self.assertIn("feature/checkout", text)
        self.assertIn("master", text)
        self.assertIn("accounts", text)
        self.assertIn("carril: 1", text)
        self.assertIn("two", text.splitlines()[-1])


class HandoffContractTests(LanePlanCase):
    def test_numbered_coder_context_contains_only_its_slice(self):
        self.write_plan([slice_("one"), slice_("two")])
        context = planlib.coder_context("one", self.plan_dir, role="coder-1")
        self.assertIn("overview", context)
        self.assertIn("# one", context)
        self.assertNotIn("# two", context)
        self.assertEqual(planlib.coder_context("one", self.plan_dir, role="reviewer-1"), "")

    def test_the_full_same_lane_cycle_and_review_counters(self):
        self.write_plan([slice_("one", status="coding", lane=1)])
        transition = plan_lanes.apply_transition(
            self.plan_dir, "coder-1", ["reviewer-1"], "one", metrics={"prod_lines": 20}
        )
        self.assertIsNotNone(transition.snapshot)
        self.assertEqual(self.feature("one")["status"], "review")
        self.assertEqual(self.feature("one")["metrics"], {"prod_lines": 20})
        plan_lanes.apply_transition(
            self.plan_dir, "reviewer-1", ["coder-1"], "one", "fail",
            defects={"bug": 2},
        )
        self.assertEqual(self.feature("one")["status"], "coding")
        self.assertEqual(self.feature("one")["review_rounds"], 1)
        self.assertEqual(self.feature("one")["defects"], {"bug": 2})
        plan_lanes.apply_transition(self.plan_dir, "coder-1", ["reviewer-1"], "one")
        plan_lanes.apply_transition(
            self.plan_dir, "reviewer-1", ["specifier"], "one", "pass"
        )
        self.assertEqual(self.feature("one")["status"], "awaiting_merge")
        self.assertEqual(self.feature("one")["lane"], 1)

    def test_stale_cross_lane_and_unknown_handoffs_are_errors(self):
        plan = self.write_plan([slice_("one", status="review", lane=1)])
        self.assertTrue(any("expected 'coding'" in e for e in plan_lanes.handoff_errors(
            plan, "coder-1", ["reviewer-1"], "one"
        )))
        self.assertTrue(any("lane 1" in e for e in plan_lanes.handoff_errors(
            plan, "reviewer-2", ["specifier"], "one", "pass"
        )))
        self.assertTrue(plan_lanes.handoff_errors(
            plan, "reviewer-1", ["specifier"], "missing", "pass"
        ))
        self.assertEqual(plan_lanes.handoff_errors(
            plan, "reviewer-1", ["specifier"], "one", "pass"
        ), [])

    def test_atomic_transition_rejection_does_not_change_the_plan(self):
        self.write_plan([slice_("one", status="review", lane=1)])
        before = self.plan_dir.joinpath("plan.json").read_bytes()
        with self.assertRaisesRegex(planlib.PlanError, "lane 1"):
            plan_lanes.apply_transition(
                self.plan_dir, "reviewer-2", ["specifier"], "one", "pass"
            )
        self.assertEqual(self.plan_dir.joinpath("plan.json").read_bytes(), before)
        direct = planlib.apply_handoff_transition(
            self.plan_dir, "reviewer-2", ["specifier"], "one", "pass"
        )
        self.assertIn("lane 1", direct.skipped)
        self.assertEqual(self.plan_dir.joinpath("plan.json").read_bytes(), before)

    def test_notes_require_an_active_slice_on_the_addressed_lane(self):
        plan = self.write_plan([
            slice_("one", status="coding", lane=1),
            slice_("two", status="review", lane=2),
            slice_("three", status="awaiting_merge", lane=3),
        ])
        self.assertEqual(plan_lanes.note_errors(plan, "coder-1", ["specifier"]), [])
        self.assertEqual(plan_lanes.note_errors(plan, "reviewer-2", ["specifier"]), [])
        self.assertEqual(plan_lanes.note_errors(plan, "specifier", ["coder-1", "reviewer-2"]), [])
        self.assertTrue(plan_lanes.note_errors(plan, "coder-3", ["specifier"]))
        self.assertTrue(plan_lanes.note_errors(plan, "specifier", ["reviewer-3"]))
        self.assertTrue(plan_lanes.note_errors(plan, "coder-1", ["reviewer-2"]))

    def test_a_note_cannot_name_an_unrelated_or_inactive_slice(self):
        plan = self.write_plan([
            slice_("one", status="coding", lane=1),
            slice_("two", status="review", lane=2),
            slice_("three", status="awaiting_merge", lane=3),
        ])
        self.assertEqual(
            plan_lanes.note_errors(plan, "coder-1", ["specifier"], task="one"), []
        )
        for sender, recipients, task in (
            ("coder-1", ["specifier"], "two"),
            ("specifier", ["coder-1"], "two"),
            ("coder-1", ["specifier"], "three"),
            ("coder-1", ["specifier"], "missing"),
        ):
            with self.subTest(sender=sender, task=task):
                self.assertTrue(plan_lanes.note_errors(plan, sender, recipients, task=task))

    def validation_errors(self, sender, to, task="one", verdict=None, type_="git_handoff"):
        headers = {"type": type_, "to": to, "priority": "50"}
        ordered = ["type", "to", "priority"]
        if type_ == "git_handoff":
            headers.update(task=task, commit="a" * 10)
            ordered += ["task", "commit"]
        else:
            headers["message"] = "question"
            ordered.append("message")
        if verdict:
            headers["verdict"] = verdict
            ordered.append("verdict")
        with mock.patch("swarm_python.handoff.validate.role_known", return_value=True), \
                mock.patch("swarm_python.handoff.validate.canonical_commit", return_value=("a" * 10, None)), \
                mock.patch("swarm_python.team.current_team", return_value=team.LANES):
            return validate(headers, ordered, sender, plan_dir=self.plan_dir)["errors"]

    def test_every_runtime_mutation_rechecks_the_approval(self):
        self.write_plan([slice_("one", status="review", lane=1)])
        (self.plan_dir / "general.md").write_text("unapproved\n", encoding="utf-8")
        with self.assertRaisesRegex(planlib.PlanError, "content changed"):
            plan_lanes.apply_transition(
                self.plan_dir, "reviewer-1", ["specifier"], "one", "pass"
            )
        self.assertEqual(self.feature("one")["status"], "review")

    def test_pr_and_merge_mutations_recheck_the_approval(self):
        for operation in ("pr", "merge"):
            with self.subTest(operation=operation):
                self.write_plan([slice_("one", status="awaiting_merge", lane=1)])
                (self.plan_dir / "general.md").write_text("unapproved\n", encoding="utf-8")
                with self.assertRaisesRegex(planlib.PlanError, "content changed"):
                    if operation == "pr":
                        plan_lanes.mark_pr_open(self.plan_dir, "one", "https://example.test/pr/1")
                    else:
                        plan_lanes.mark_merged(self.plan_dir, "one")
                self.assertEqual(self.feature("one")["status"], "awaiting_merge")
                self.assertNotIn("pr_url", self.feature("one"))

    def test_public_validation_rejects_spoofed_stale_and_cross_lane_work(self):
        self.write_plan([
            slice_("one", status="review", lane=1),
            slice_("two", status="awaiting_merge", lane=2),
        ])
        self.assertEqual(self.validation_errors("reviewer-1", "specifier", verdict="pass"), [])
        self.assertTrue(self.validation_errors("reviewer-2", "specifier", verdict="pass"))
        self.assertTrue(self.validation_errors("coder-1", "reviewer-1"))
        self.assertTrue(self.validation_errors(
            "reviewer-1", "specifier", task="two", verdict="pass"
        ))
        self.assertTrue(self.validation_errors("specifier", "coder-2", type_="note"))


if __name__ == "__main__":
    unittest.main()
