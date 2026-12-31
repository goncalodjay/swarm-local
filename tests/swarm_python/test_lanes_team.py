"""Lane roles, configuration expansion, routes, and reviewer verdicts."""

import contextlib
import io
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

SCRIPTS = Path(__file__).resolve().parents[2] / "template" / "swarmforge" / "scripts"
sys.path.insert(0, str(SCRIPTS))

from swarm_python import plan as planlib  # noqa: E402
from swarm_python import plan_cli  # noqa: E402
from swarm_python import team  # noqa: E402
from swarm_python.config import parse_config  # noqa: E402
from swarm_python.handoff.project import inbox_dir  # noqa: E402
from swarm_python.handoff.validate import validate, validate_route  # noqa: E402
from test_lanes_plan import LanePlanCase, slice_  # noqa: E402


class TeamContractTests(unittest.TestCase):
    def test_numbered_roles_identify_the_lane_team(self):
        self.assertEqual(
            team.team_of(["specifier", "coder-1", "reviewer-1"]), team.LANES
        )
        self.assertEqual(team.team_of(["specifier", "reviewer"]), team.QUAD)
        self.assertEqual(
            team.team_of(["specifier", "coder", "reviewer", "architect"]),
            team.QUAD,
        )

    def test_role_type_and_lane_only_accept_canonical_numbered_roles(self):
        for role, kind, lane in (
            ("specifier", "specifier", None),
            ("coder", "coder", None),
            ("coder-1", "coder", 1),
            ("reviewer-3", "reviewer", 3),
            ("custom", "custom", None),
        ):
            with self.subTest(role=role):
                self.assertEqual(team.role_type(role), kind)
                self.assertEqual(team.lane_of(role), lane)
        for role in ("coder-0", "coder-4", "reviewer-01", "coder-1-extra", "coder-"):
            with self.subTest(role=role):
                self.assertEqual(team.role_type(role), role)
                self.assertIsNone(team.lane_of(role))

    def test_conf_roles_expands_the_base_windows(self):
        with tempfile.TemporaryDirectory() as tmp:
            conf = Path(tmp) / "swarmforge.conf"
            conf.write_text(
                "lanes 2\n"
                "window specifier claude specifier\n"
                "window coder pi coder\n"
                "window reviewer claude reviewer\n",
                encoding="utf-8",
            )
            self.assertEqual(
                team.conf_roles(conf),
                ["specifier", "coder-1", "reviewer-1", "coder-2", "reviewer-2"],
            )
            self.assertEqual(team.team_of_conf(conf), team.LANES)
            self.assertEqual(team.team_of_conf(Path(tmp) / "missing"), team.QUAD)


class ConfigTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        root = Path(self._tmp.name)
        self.roles = root / "roles"
        self.roles.mkdir()
        for role in ("specifier", "coder", "reviewer", "architect"):
            (self.roles / f"{role}.prompt").write_text(role, encoding="utf-8")
        self.conf = root / "swarmforge.conf"
        constitution = root / "constitution.prompt"
        constitution.write_text("constitution", encoding="utf-8")
        self.ctx = SimpleNamespace(
            config_file=self.conf,
            constitution_file=constitution,
            roles_dir=self.roles,
            working_dir=root,
            worktrees_dir=root / ".worktrees",
        )

    def parse(self, text):
        self.conf.write_text(text, encoding="utf-8")
        return parse_config(self.ctx)

    def test_lanes_expand_coder_and_reviewer_into_their_own_worktrees(self):
        rows = self.parse(
            "lanes 3\n"
            "window specifier claude master\n"
            "window coder pi coder batch --model lane-coder\n"
            "window reviewer claude reviewer --model lane-reviewer\n"
        )
        self.assertEqual(
            [row.role for row in rows],
            [
                "specifier",
                "coder-1",
                "reviewer-1",
                "coder-2",
                "reviewer-2",
                "coder-3",
                "reviewer-3",
            ],
        )
        coder = rows[1]
        reviewer = rows[2]
        self.assertEqual(coder.worktree_name, "coder-1")
        self.assertEqual(reviewer.worktree_name, "reviewer-1")
        self.assertNotEqual(coder.worktree_path, reviewer.worktree_path)
        self.assertEqual(coder.worktree_path, self.ctx.worktrees_dir / "coder-1")
        self.assertEqual(reviewer.worktree_path, self.ctx.worktrees_dir / "reviewer-1")
        self.assertEqual(
            {team.role_type(row.role) for row in rows},
            {"specifier", "coder", "reviewer"},
        )
        self.assertEqual(coder.receive_mode, "batch")
        self.assertEqual(coder.extra_args, "--model lane-coder")
        self.assertEqual(reviewer.extra_args, "--model lane-reviewer")
        self.assertEqual(coder.session, "swarmforge-coder-1")
        self.assertEqual(coder.display_name, "Coder 1")

    def test_wave_work_keeps_mailboxes_in_each_roles_own_worktree(self):
        rows = self.parse(
            "lanes 1\nwindow specifier claude master\n"
            "window coder pi coder\nwindow reviewer claude reviewer\n"
        )
        root = self.ctx.working_dir
        roles_tsv = root / ".swarmforge" / "roles.tsv"
        roles_tsv.parent.mkdir(parents=True, exist_ok=True)
        roles_tsv.write_text(
            "".join(f"{row.role}\t{row.agent}\t{row.worktree_path}\n" for row in rows),
            encoding="utf-8",
        )
        wave = self.ctx.worktrees_dir / "wave-1"
        wave.mkdir(parents=True)
        previous = os.getcwd()
        os.chdir(wave)
        self.addCleanup(os.chdir, previous)
        for role in ("coder-1", "reviewer-1"):
            with self.subTest(role=role), mock.patch.dict(os.environ, {"SWARMFORGE_ROLE": role}):
                self.assertEqual(
                    inbox_dir(),
                    self.ctx.worktrees_dir / role / ".swarmforge" / "handoffs" / "inbox",
                )

    def test_duplicate_worktrees_are_rejected_even_for_numbered_roles(self):
        with contextlib.redirect_stderr(io.StringIO()) as err:
            with self.assertRaises(SystemExit):
                self.parse(
                    "window coder-1 pi shared\nwindow reviewer-1 claude shared\n"
                )
        self.assertIn("Duplicate worktree", err.getvalue())

    def test_one_lane_is_supported(self):
        rows = self.parse(
            "lanes 1\n"
            "window specifier claude master\n"
            "window coder pi coder\n"
            "window reviewer claude reviewer\n"
        )
        self.assertEqual(
            [row.role for row in rows], ["specifier", "coder-1", "reviewer-1"]
        )

    def test_quad_configuration_is_unchanged(self):
        rows = self.parse(
            "window specifier claude master\n"
            "window coder pi coder\n"
            "window reviewer claude reviewer\n"
            "window architect pi architect\n"
        )
        self.assertEqual(
            [row.role for row in rows], ["specifier", "coder", "reviewer", "architect"]
        )
        self.assertEqual([row.worktree_name for row in rows], ["master", "coder", "reviewer", "architect"])

    def test_invalid_lane_counts_and_missing_base_roles_are_rejected(self):
        cases = (
            "lanes 0\n",
            "lanes 4\n",
            "lanes many\n",
            "lanes 2 extra\n",
            "lanes 2\nlanes 3\n",
        )
        suffix = (
            "window specifier claude master\n"
            "window coder pi coder\n"
            "window reviewer claude reviewer\n"
        )
        for directive in cases:
            with self.subTest(directive=directive):
                with contextlib.redirect_stderr(io.StringIO()) as err:
                    with self.assertRaises(SystemExit) as raised:
                        self.parse(directive + suffix)
                self.assertEqual(raised.exception.code, 1)
                self.assertIn("lanes", err.getvalue())
        with contextlib.redirect_stderr(io.StringIO()) as err:
            with self.assertRaises(SystemExit):
                self.parse("lanes 2\nwindow specifier claude master\nwindow coder pi coder\n")
        self.assertIn("reviewer", err.getvalue())

    def test_lane_expansion_preserves_window_validation(self):
        malformed = (
            "lanes 1\nwindow specifier claude master\n"
            "window coder\nwindow reviewer claude reviewer\n"
        )
        duplicate = (
            "lanes 1\nwindow specifier claude master\nwindow coder pi coder\n"
            "window coder claude other\nwindow reviewer claude reviewer\n"
        )
        for text, expected in ((malformed, "Invalid config line"), (duplicate, "Duplicate role")):
            with self.subTest(expected=expected):
                with contextlib.redirect_stderr(io.StringIO()) as err:
                    with self.assertRaises(SystemExit) as raised:
                        self.parse(text)
                self.assertEqual(raised.exception.code, 1)
                self.assertIn(expected, err.getvalue())


@mock.patch("swarm_python.handoff.validate.role_known", return_value=True)
class LaneRouteTests(LanePlanCase):
    def test_same_lane_routes_and_quad_routes(self, _known):
        self.assertEqual(validate_route("coder-1", ["reviewer-1"], "git_handoff", team.LANES), [])
        self.assertEqual(validate_route("reviewer-1", ["coder-1"], "git_handoff", team.LANES), [])
        self.assertEqual(validate_route("reviewer-1", ["specifier"], "note", team.LANES), [])
        self.assertTrue(validate_route("coder-1", ["reviewer-2"], "git_handoff", team.LANES))
        self.assertTrue(validate_route("reviewer-1", ["coder-2"], "git_handoff", team.LANES))
        self.assertTrue(validate_route("specifier", ["reviewer"], "git_handoff", team.QUAD))
        self.assertTrue(validate_route("reviewer", ["specifier"], "git_handoff", team.QUAD))

    def test_lane_git_handoffs_have_exactly_one_recipient(self, _known):
        self.assertTrue(validate_route(
            "coder-1", ["reviewer-1", "specifier"], "git_handoff", team.LANES
        ))
        self.assertEqual(validate_route(
            "specifier", ["coder-1", "reviewer-1"], "note", team.LANES
        ), [])

    def test_the_duo_start_command_is_not_retained(self, _known):
        self.assertFalse(hasattr(plan_cli, "cmd_start"))
        self.assertNotIn("start <id>", plan_cli.USAGE)

    def test_lane_transitions_reject_cross_lane_pairs(self, _known):
        self.assertEqual(
            planlib.planned_transition("coder-2", ["reviewer-2"]),
            ("coding", "review"),
        )
        self.assertEqual(
            planlib.planned_transition("reviewer-2", ["coder-2"], "fail"),
            ("review", "coding"),
        )
        self.assertEqual(
            planlib.planned_transition("reviewer-2", ["specifier"], "pass"),
            ("review", "awaiting_merge"),
        )
        self.assertIsNone(planlib.planned_transition("coder-2", ["reviewer-1"]))
        self.assertIsNone(planlib.planned_transition("reviewer-2", ["coder-1"], "fail"))

    def errors(self, sender, to, verdict=None, type_="git_handoff"):
        headers = {"type": type_, "to": to, "priority": "50"}
        ordered = ["type", "to", "priority"]
        if type_ == "git_handoff":
            headers.update(task="slice", commit="a" * 10)
            ordered += ["task", "commit"]
        else:
            headers["message"] = "question"
            ordered.append("message")
        if verdict:
            headers["verdict"] = verdict
            ordered.append("verdict")
        state = "review" if team.role_type(sender) == "reviewer" else "coding"
        lane = team.lane_of(sender) or team.lane_of(to)
        self.write_plan([slice_("slice", status=state, lane=lane, worktree=f"wave-{lane}")])
        with mock.patch("swarm_python.handoff.validate.canonical_commit", return_value=("a" * 10, None)), \
                mock.patch("swarm_python.team.current_team", return_value=team.LANES):
            return validate(headers, ordered, sender, plan_dir=self.plan_dir)["errors"]

    def test_coder_hands_its_slice_to_its_reviewer(self, _known):
        self.assertEqual(self.errors("coder-1", "reviewer-1"), [])

    def test_reviewer_verdicts_follow_the_same_lane(self, _known):
        self.assertEqual(self.errors("reviewer-2", "coder-2", "fail"), [])
        self.assertEqual(self.errors("reviewer-2", "specifier", "pass"), [])
        self.assertTrue(any("verdict" in e for e in self.errors("reviewer-2", "specifier")))
        self.assertTrue(self.errors("reviewer-2", "coder-2", "pass"))
        self.assertTrue(self.errors("reviewer-2", "specifier", "fail"))

    def test_cross_lane_and_spoofed_verdicts_are_rejected(self, _known):
        self.assertTrue(self.errors("coder-1", "reviewer-2"))
        self.assertTrue(self.errors("reviewer-1", "coder-2", "fail"))
        self.assertTrue(any("reviewer" in e for e in self.errors("coder-1", "reviewer-1", "pass")))

    def test_notes_can_reach_the_specifier_and_the_same_lane(self, _known):
        self.assertEqual(self.errors("coder-1", "specifier", type_="note"), [])
        self.assertEqual(self.errors("reviewer-1", "specifier", type_="note"), [])
        self.assertTrue(self.errors("coder-1", "specifier"))


if __name__ == "__main__":
    unittest.main()
