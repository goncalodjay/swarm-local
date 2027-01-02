"""Role assets and usage documentation for the shipped team templates."""

import shutil
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
TEMPLATE = REPO / "template"
sys.path.insert(0, str(TEMPLATE / "swarmforge" / "scripts"))

from swarm_python.launch import _write_agent_instruction  # noqa: E402

LANES = TEMPLATE / "teams" / "lanes" / "swarmforge"
SOURCES = {"skill": "skills/{}/SKILL.md", "agent": "agents/{}.md"}


class PromptTests(unittest.TestCase):
    def test_every_assignment_of_both_teams_resolves_to_a_file(self):
        bank_dir = TEMPLATE / "swarmforge" / "bank"
        for tsv in (bank_dir / "assignments.tsv", LANES / "bank" / "assignments.tsv"):
            for line in tsv.read_text(encoding="utf-8").splitlines():
                if not line.strip() or line.startswith("#"):
                    continue
                role, kind, name, when = line.split("\t")
                self.assertIn(role, {"specifier", "coder", "reviewer", "architect"})
                self.assertTrue((bank_dir / SOURCES[kind].format(name)).is_file(), (tsv, line))
                self.assertTrue(when.strip(), (tsv, line))

    def test_nothing_names_the_removed_comment_critic(self):
        for path in TEMPLATE.rglob("*"):
            if path.suffix in (".prompt", ".md", ".tsv"):
                self.assertNotIn("comment-critic", path.read_text(encoding="utf-8"), path)

    def test_lane_prompts_install_with_the_constitution_and_bank(self):
        with tempfile.TemporaryDirectory() as tmp:
            worktree = Path(tmp) / "wt"
            ignore = shutil.ignore_patterns("__pycache__", "toolchain", "bin")
            shutil.copytree(TEMPLATE / "swarmforge", worktree / "swarmforge", ignore=ignore)
            shutil.copytree(LANES, worktree / "swarmforge", ignore=ignore, dirs_exist_ok=True)
            for path in (worktree / "swarmforge").rglob("*.prompt"):
                path.write_text(path.read_text(encoding="utf-8").replace("{{LANGUAGES}}", "Python"), encoding="utf-8")
            for role in ("specifier", "coder", "reviewer"):
                prompt = Path(tmp) / f"{role}.md"
                _write_agent_instruction(role, worktree, prompt, "claude")
                text = prompt.read_text(encoding="utf-8")
                self.assertIn("coder-N", text, role)
                self.assertIn("Project languages: Python.", text)
                self.assertNotIn("{{LANGUAGES}}", text)

    def test_specifier_owns_parallel_slices_contracts_and_plan_dependencies(self):
        text = (LANES / "roles/specifier.prompt").read_text(encoding="utf-8")
        for expected in (
            '"depends_on_plan": "previous-plan-slug"',
            '"lane": 1',
            "feature/<plan>",
            "swarm/<plan>/<slice>",
            "feature/<previous-plan-slug>",
            "general.md",
            "depends_on",
            "allowed_paths",
            "merge commit",
            "advisory",
            "contracts",
        ):
            self.assertIn(expected, text)
        self.assertNotIn('"group"', text)
        self.assertNotRegex(text, r"\barchitect\b")

    def test_coder_and_reviewer_prompts_keep_context_and_routes_within_their_lane(self):
        for role in ("coder", "reviewer"):
            text = (LANES / f"roles/{role}.prompt").read_text(encoding="utf-8")
            for expected in (
                "coder-N",
                "reviewer-N",
                "work_in",
                "SWARMFORGE_LANE",
                "SWARMFORGE_PORT_BASE",
                "fresh session",
                "resume",
                "ready_for_next",
                "done_with_current",
                "swarm_handoff",
            ):
                self.assertIn(expected, text, role)
            self.assertNotRegex(text, r"\barchitect\b")
        reviewer = (LANES / "roles/reviewer.prompt").read_text(encoding="utf-8")
        self.assertIn("to: specifier", reviewer)
        self.assertIn("to: coder-N", reviewer)
        self.assertIn("verdict: pass", reviewer)
        self.assertIn("verdict: fail", reviewer)

    def test_shared_workflow_names_the_shared_lane_folder_not_shared_sessions(self):
        text = (TEMPLATE / "swarmforge/scripts/shared-articles/workflow.prompt").read_text(encoding="utf-8")
        self.assertIn("coder-N", text)
        self.assertIn("reviewer-N", text)
        self.assertIn("separate", text)
        self.assertIn("work_in", text)


class LaneUsageDocumentationTests(unittest.TestCase):
    def test_usage_covers_install_configuration_parallelism_and_safe_duo_migration(self):
        path = REPO / "docs/lane-setup.md"
        text = path.read_text(encoding="utf-8")
        for expected in (
            "swarm-kura init --team lanes --lanes 3",
            "lanes 3",
            "window coder",
            "window reviewer",
            "1..3",
            "depends_on_plan",
            "SWARMFORGE_PORT_BASE",
            "swarm-kura update",
            "two-agent",
            "not converted",
            "fresh",
            "400",
        ):
            self.assertIn(expected, text)


if __name__ == "__main__":
    unittest.main()
