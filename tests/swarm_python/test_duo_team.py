"""The two-agent team (team.py): specifier (spec + code) and reviewer
(review + architecture + security).

Covers the routes and verdicts, the plan status moves, `swarm-kura plan
start`, publication on the reviewer's passing handoff, the automatic start of
the next feature, the launch tools and the duo skill bank.
"""

import contextlib
import io
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

TESTS = Path(__file__).resolve().parent
sys.path.insert(0, str(TESTS))

from test_plan import PlanTestCase, feature, make_plan, write_plan  # noqa: E402
from test_plan_flow import FlowCase, git  # noqa: E402

from swarm_python import bank, team  # noqa: E402
from swarm_python import plan as planlib  # noqa: E402
from swarm_python import plan_cli  # noqa: E402
from swarm_python.handoff.validate import validate, validate_route  # noqa: E402
from swarm_python.launch import web_access_args  # noqa: E402

REPO = TESTS.parents[1]
DUO_BANK = REPO / "template" / "teams" / "duo" / "swarmforge" / "bank"
TEMPLATE_BANK = REPO / "template" / "swarmforge" / "bank"


class TeamDetectionTests(unittest.TestCase):
    def test_a_specifier_and_a_reviewer_alone_are_the_duo(self):
        self.assertEqual(team.team_of(["specifier", "reviewer"]), team.DUO)

    def test_the_four_roles_and_custom_teams_keep_the_classic_rules(self):
        self.assertEqual(team.team_of(["specifier", "coder", "reviewer", "architect"]), team.QUAD)
        self.assertEqual(team.team_of(["specifier", "reviewer", "architect"]), team.QUAD)
        self.assertEqual(team.team_of(["specifier"]), team.QUAD)

    def test_the_team_of_a_conf_file(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        conf = Path(tmp.name) / "swarmforge.conf"
        conf.write_text("# x\nwindow specifier claude specifier\nwindow reviewer codex reviewer\n",
                        encoding="utf-8")
        self.assertEqual(team.team_of_conf(conf), team.DUO)
        self.assertEqual(team.team_of_conf(Path(tmp.name) / "missing.conf"), team.QUAD)


class DuoRouteTests(unittest.TestCase):
    def test_each_role_sends_only_to_the_other(self):
        self.assertEqual(validate_route("specifier", ["reviewer"], "git_handoff", team.DUO), [])
        self.assertEqual(validate_route("reviewer", ["specifier"], "git_handoff", team.DUO), [])
        self.assertTrue(validate_route("specifier", ["coder"], "git_handoff", team.DUO))

    def test_the_four_role_routes_are_unchanged(self):
        self.assertTrue(validate_route("specifier", ["reviewer"], "git_handoff", team.QUAD))
        self.assertTrue(validate_route("reviewer", ["specifier"], "git_handoff", team.QUAD))


@mock.patch("swarm_python.handoff.validate.role_known", return_value=True)
@mock.patch("swarm_python.team.current_team", return_value=team.DUO)
class DuoValidationTests(PlanTestCase):
    def errors(self, sender, to, task="a", verdict=None):
        head = git(REPO, "rev-parse", "--short=10", "HEAD")
        headers = {"type": "git_handoff", "to": to, "priority": "50", "task": task, "commit": head}
        ordered = ["type", "to", "priority", "task", "commit"]
        if verdict:
            headers["verdict"] = verdict
            ordered.append("verdict")
        cwd = os.getcwd()
        os.chdir(REPO)
        try:
            return validate(headers, ordered, sender, plan_dir=self.dir)["errors"]
        finally:
            os.chdir(cwd)

    def test_a_feature_must_be_started_before_it_goes_to_review(self, *_):
        write_plan(self.dir, make_plan())
        errors = self.errors("specifier", "reviewer")
        self.assertTrue(any("swarm-kura plan start a" in e for e in errors), errors)

    def test_a_started_feature_goes_to_review(self, *_):
        write_plan(self.dir, make_plan([feature("a", status="coding")]))
        self.assertEqual(self.errors("specifier", "reviewer"), [])

    def test_both_verdicts_go_to_the_specifier(self, *_):
        write_plan(self.dir, make_plan([feature("a", status="review")]))
        self.assertEqual(self.errors("reviewer", "specifier", verdict="pass"), [])
        self.assertEqual(self.errors("reviewer", "specifier", verdict="fail"), [])
        self.assertTrue(self.errors("reviewer", "specifier"))

    def test_at_the_round_cap_the_reviewer_must_close_the_feature_itself(self, *_):
        write_plan(self.dir, make_plan([feature("a", status="review", review_rounds=3)]))
        errors = self.errors("reviewer", "specifier", verdict="fail")
        self.assertTrue(any("Fix the remaining defects yourself" in e for e in errors), errors)
        self.assertEqual(self.errors("reviewer", "specifier", verdict="pass"), [])


class DuoTransitionTests(PlanTestCase):
    def move(self, sender, to, verdict=None):
        return planlib.apply_handoff_transition(self.dir, sender, [to], "a", verdict)

    def status(self):
        return planlib.feature_by_id(planlib.load(self.dir), "a")

    def test_the_cycle_review_rework_and_completion(self):
        write_plan(self.dir, make_plan([feature("a", status="coding")]))
        self.move("specifier", "reviewer")
        self.assertEqual(self.status()["status"], "review")
        self.move("reviewer", "specifier", "fail")
        self.assertEqual((self.status()["status"], self.status()["review_rounds"]), ("coding", 1))
        self.move("specifier", "reviewer")
        self.move("reviewer", "specifier", "pass")
        self.assertEqual(self.status()["status"], "awaiting_merge")


class DuoFlowCase(FlowCase):
    """FlowCase rebuilt as the duo: the specifier works in its own worktree and
    the reviewer's commit is the one that gets published."""

    def setUp(self):
        super().setUp()
        spec = self.root / ".worktrees" / "specifier"
        git(self.root, "worktree", "add", "-q", "-B", "swarmforge-specifier", str(spec), self.base_head)
        (spec / ".swarmforge" / "handoffs" / "outbox").mkdir(parents=True)
        self.roles = {"specifier": {"worktree-name": "specifier", "worktree-path": str(spec)},
                      "reviewer": self.roles["reviewer"]}
        rev = Path(self.roles["reviewer"]["worktree-path"])
        git(rev, "merge", "-q", "--ff-only", self.final)

    def deliver_completion(self, task="a", verdict="pass"):
        self.flow.on_delivered(
            self.roles, "reviewer",
            {"type": "git_handoff", "task": task, "commit": self.final[:10], "verdict": verdict},
            ["specifier"], "## Resumen\nHace a.\n\n## Qué cambia\n- src/a.py: nuevo.")


class DuoPublishTests(DuoFlowCase):
    def test_a_passing_review_publishes_the_feature(self):
        self.deliver_completion()
        a = self.feat("a")
        self.assertEqual(a["final_commit"], self.final)
        self.assertEqual(a["pr_url"], "https://example.test/o/r/pull/7")

    def test_a_failing_review_publishes_nothing(self):
        self.deliver_completion(verdict="fail")
        self.assertNotIn("final_commit", self.feat("a"))


class DuoDispatchTests(DuoFlowCase):
    def test_after_the_merge_the_next_feature_starts_on_the_specifier_worktree(self):
        self.deliver_completion()
        self.merge_on_origin()
        self.flow.poll_merges(self.roles, force=True)
        b = self.feat("b")
        self.assertEqual((b["status"], b["base_commit"]), ("coding", self.final))
        spec = self.roles["specifier"]["worktree-path"]
        self.assertEqual(git(spec, "rev-parse", "HEAD"), self.final)
        (note,) = self.outbox("reviewer")
        headers = self.read_headers(note)
        self.assertEqual((headers["to"], headers["type"]), ("specifier", "note"))
        self.assertIn("b started", headers["message"])
        self.assertEqual(self.outbox("specifier"), [])


class PlanStartTests(DuoFlowCase):
    def setUp(self):
        super().setUp()
        self.write_plan([feature("a"), feature("b", ["a"])])

    def run_cli(self, argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err), \
                mock.patch("swarm_python.plan_flow.roles_from_tsv", return_value=self.roles):
            code = plan_cli.main(argv, plan_dir=self.plan_dir, env={"SWARMFORGE_ROLE": "specifier"},
                                 flow=self.flow)
        return code, out.getvalue(), err.getvalue()

    def test_the_specifier_starts_the_next_ready_feature_on_the_remote_base(self):
        code, out, err = self.run_cli(["start", "a"])
        self.assertEqual(code, 0, err)
        self.assertIn("started on the base", out)
        a = self.feat("a")
        self.assertEqual((a["status"], a["base_commit"]), ("coding", self.base_head))

    def test_a_feature_whose_dependencies_are_not_merged_is_refused(self):
        code, _, err = self.run_cli(["start", "b"])
        self.assertEqual(code, 1)
        self.assertIn("not merged yet", err)
        self.assertEqual(self.feat("b")["status"], "pending")

    def test_a_worktree_holding_unmerged_work_is_refused_and_kept(self):
        spec = Path(self.roles["specifier"]["worktree-path"])
        (spec / "mine.txt").write_text("work\n", encoding="utf-8")
        git(spec, "add", "mine.txt")
        git(spec, "commit", "-q", "-m", "local work")
        head = git(spec, "rev-parse", "HEAD")
        git(self.root, "commit", "-q", "--allow-empty", "-m", "base moves")
        git(self.root, "push", "-q", "origin", "master")
        code, _, err = self.run_cli(["start", "a"])
        self.assertEqual(code, 1)
        self.assertIn("do not descend from the base", err)
        self.assertEqual(git(spec, "rev-parse", "HEAD"), head)
        self.assertEqual(self.feat("a")["status"], "pending")

    def test_the_four_role_team_starts_features_with_a_handoff(self):
        ok, message = self.flow.start_feature("a", roles={**self.roles, "coder": {}})
        self.assertFalse(ok)
        self.assertIn("handoff to the coder", message)


class DuoToolTests(unittest.TestCase):
    def test_the_duo_reviewer_reads_the_web_like_the_architect(self):
        row = SimpleNamespace(agent="claude", extra_args="", role="reviewer")
        self.assertIn("WebSearch", web_access_args(row, team.DUO))
        self.assertEqual(web_access_args(row, team.QUAD), "")

    def test_each_general_can_launch_its_subagents(self):
        agents = {role: {name for name, _, _ in bank.role_entries(DUO_BANK_VIEW, role, "agent")}
                  for role in ("specifier", "reviewer")}
        self.assertEqual(agents["specifier"], {"repo-explorer", "coder", "breaker"})
        self.assertEqual(agents["reviewer"], {"coder", "feature-reviewer", "breaker", "architect"})

    def test_every_duo_assignment_points_at_a_file_of_the_bank(self):
        for role in ("specifier", "reviewer"):
            for kind in ("skill", "agent"):
                for name, source, when in bank.role_entries(DUO_BANK_VIEW, role, kind):
                    self.assertTrue(source.is_file(), name)
                    self.assertTrue(when, name)

    def test_the_subagents_render_for_every_native_cli(self):
        for name in ("coder", "feature-reviewer", "breaker", "architect"):
            source = TEMPLATE_BANK / "agents" / f"{name}.md"
            for agent in bank.NATIVE_AGENT_DIRS:
                rendered = bank.render_agent(agent, name, source)
                self.assertIn("fresh context", rendered, (agent, name))
                self.assertIn(bank.MARKER, rendered, (agent, name))


DUO_BANK_VIEW = None


def setUpModule():
    """The bank as a duo install sees it: the template's files, the duo's assignments."""
    global DUO_BANK_VIEW, _BANK_TMP
    _BANK_TMP = tempfile.TemporaryDirectory()
    DUO_BANK_VIEW = Path(_BANK_TMP.name) / "bank"
    shutil.copytree(TEMPLATE_BANK, DUO_BANK_VIEW)
    shutil.copy(DUO_BANK / "assignments.tsv", DUO_BANK_VIEW / "assignments.tsv")


def tearDownModule():
    _BANK_TMP.cleanup()


if __name__ == "__main__":
    unittest.main()
