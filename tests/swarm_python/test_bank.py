"""The skill bank reaches the assigned role, in its prompt and in its CLI.

Run from the repo root:  python3 -m unittest discover -s tests/swarm_python
"""

import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

TEMPLATE = Path(__file__).resolve().parents[2] / "template" / "swarmforge"
sys.path.insert(0, str(TEMPLATE / "scripts"))

from swarm_python import bank, git_guard  # noqa: E402
from swarm_python.launch import _write_agent_instruction, web_access_args  # noqa: E402


class BankTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.worktree = Path(self._tmp.name) / "reviewer"
        shutil.copytree(TEMPLATE, self.worktree / "swarmforge",
                        ignore=shutil.ignore_patterns("__pycache__"))
        self.prompt = Path(self._tmp.name) / "prompt.md"

    def build(self, role, agent):
        _write_agent_instruction(role, self.worktree, self.prompt, agent)
        return self.prompt.read_text(encoding="utf-8")

    def test_reviewer_gets_blast_radius_in_every_native_folder(self):
        for agent, folder in bank.NATIVE_SKILL_DIRS.items():
            with self.subTest(agent=agent):
                self.assertIn("`blast-radius`", self.build("reviewer", agent))
                copy = self.worktree / folder / "swarm-blast-radius" / "SKILL.md"
                self.assertIn("name: swarm-blast-radius", copy.read_text(encoding="utf-8"))

    def test_cli_without_native_skills_is_pointed_at_the_bank(self):
        text = self.build("reviewer", "pi")
        self.assertIn(str(self.worktree / "swarmforge/bank/skills/blast-radius/SKILL.md"), text)

    def test_other_roles_get_nothing(self):
        for role in ("specifier", "coder", "architect"):
            self.assertNotIn("`blast-radius`", self.build(role, "claude"))
        self.assertFalse((self.worktree / ".claude/skills/swarm-blast-radius").exists())

    def test_numbered_lane_roles_inherit_only_their_role_type_assignments(self):
        coder = self.build("coder-2", "claude")
        self.assertIn("`no-comments`", coder)
        self.assertNotIn("`blast-radius`", coder)
        reviewer = self.build("reviewer-3", "claude")
        self.assertIn("`blast-radius`", reviewer)
        self.assertNotIn("`no-comments`", reviewer)
        self.assertTrue((self.worktree / ".claude/skills/swarm-blast-radius/SKILL.md").is_file())

    def test_unassigned_copy_is_removed_but_project_skills_stay(self):
        own = self.worktree / ".claude/skills/swarm-mine"
        own.mkdir(parents=True)
        self.build("reviewer", "claude")
        (self.worktree / "swarmforge/bank/assignments.tsv").write_text("", encoding="utf-8")
        self.build("reviewer", "claude")
        self.assertFalse((self.worktree / ".claude/skills/swarm-blast-radius").exists())
        self.assertTrue(own.is_dir())

    def test_copies_are_invisible_to_git(self):
        repo = Path(self._tmp.name) / "repo"
        repo.mkdir()
        subprocess.run(["git", "init", "-q", str(repo)], check=True)
        git_guard.protect(repo)
        for agent in bank.NATIVE_SKILL_DIRS:
            for role in ("reviewer", "specifier"):
                bank.load_role(TEMPLATE / "bank", repo, role, agent)
        status = subprocess.run(["git", "-C", str(repo), "status", "--porcelain"],
                                capture_output=True, text=True, check=True)
        self.assertEqual(status.stdout, "")
        changed = [".claude/skills/swarm-how/SKILL.md", ".codex/agents/swarm-repo-explorer.toml",
                   ".claude/skills/mine/SKILL.md", ".claude/agents/mine.md"]
        self.assertEqual(git_guard.swarm_paths_in(changed, repo), changed[:2])

    def test_specifier_gets_how_and_a_read_only_explorer(self):
        read_only = {"claude": "tools: Read, Grep, Glob", "kiro-cli": '"allowedTools"',
                     "opencode": "effect: deny", "codex": "developer_instructions"}
        for agent, expected in read_only.items():
            with self.subTest(agent=agent):
                text = self.build("specifier", agent)
                self.assertIn("`how`", text)
                self.assertIn("`swarm-repo-explorer`", text)
                folder, suffix = bank.NATIVE_AGENT_DIRS[agent]
                copy = self.worktree / folder / f"swarm-repo-explorer{suffix}"
                self.assertIn(expected, copy.read_text(encoding="utf-8"))

    def test_coder_gets_no_comments_and_no_subagent(self):
        text = self.build("coder", "opencode")
        self.assertIn("`no-comments`", text)
        self.assertNotIn("# Your Subagents", text)
        self.assertFalse(list((self.worktree / ".opencode").glob("agents/swarm-*.md")))

    def test_architect_gets_the_security_audit_with_its_companions(self):
        text = self.build("architect", "opencode")
        self.assertIn("`security-audit`", text)
        copy = self.worktree / ".opencode/skills/swarm-security-audit"
        self.assertIn("name: swarm-security-audit", (copy / "SKILL.md").read_text(encoding="utf-8"))
        for companion in ("HUNTING.md", "ATTACK-CLASSES.md", "LICENSE"):
            self.assertTrue((copy / companion).is_file(), companion)

    def test_each_role_gets_exactly_its_skills(self):
        expected = {
            "specifier": ["how", "latest-practices", "modern-web-guidance",
                          "principle-exhaust-the-design-space"],
            "coder": ["behavior-tests", "no-comments", "principle-make-operations-idempotent"],
            "reviewer": ["blast-radius", "principle-fix-root-causes"],
            "architect": ["latest-practices", "modern-web-guidance", "security-audit"],
        }
        for role, names in expected.items():
            assigned = bank.role_entries(TEMPLATE / "bank", role, "skill")
            self.assertEqual(sorted(name for name, _, _ in assigned), names, role)
        # Cada skill del banco la usa el equipo de cuatro o el de carriles.
        lanes_tsv = TEMPLATE.parent / "teams" / "lanes" / "swarmforge" / "bank" / "assignments.tsv"
        lanes = {fields[2] for fields in (line.split("\t") for line in lanes_tsv.read_text(encoding="utf-8").splitlines())
                 if len(fields) == 4 and fields[1] == "skill"}
        in_bank = sorted(p.name for p in (TEMPLATE / "bank" / "skills").iterdir())
        self.assertEqual(in_bank, sorted(set(sum(expected.values(), [])) | lanes))

    def test_every_bank_skill_can_be_used_by_the_agent_on_its_own(self):
        for skill in (TEMPLATE / "bank" / "skills").glob("*/SKILL.md"):
            header = skill.read_text(encoding="utf-8").split("---\n")[1]
            self.assertIn(f"name: {skill.parent.name}\n", header)
            self.assertNotIn("disable-model-invocation", header)

    def test_web_access_is_read_only_and_respects_a_configured_trust(self):
        def args(agent, extra="", role="specifier"):
            return web_access_args(SimpleNamespace(agent=agent, extra_args=extra, role=role))
        for agent in ("claude", "codex", "kiro-cli"):
            self.assertNotEqual(args(agent, role="architect"), "")
            self.assertEqual(args(agent, role="coder"), "")
            self.assertEqual(args(agent, role="reviewer"), "")
        self.assertIn("WebSearch,WebFetch", args("claude"))
        self.assertNotIn("Edit", args("claude"))
        self.assertIn('web_search="live"', args("codex"))
        self.assertNotIn("network_access", args("codex"))
        self.assertIn("web_fetch", args("kiro-cli"))
        self.assertEqual(args("kiro-cli", "--trust-all-tools"), "")
        self.assertEqual(args("opencode"), "")

    def test_modern_web_commands_never_send_telemetry(self):
        text = (TEMPLATE / "bank/skills/modern-web-guidance/SKILL.md").read_text(encoding="utf-8")
        commands = [ln for ln in text.splitlines() if ln.startswith("npx ")]
        self.assertTrue(commands)
        self.assertTrue(all("--telemetry=false" in ln for ln in commands), commands)

    def test_stale_subagent_is_removed_but_project_agents_stay(self):
        own = self.worktree / ".claude/agents/swarm-mine.md"
        own.parent.mkdir(parents=True)
        own.write_text("mine", encoding="utf-8")
        self.build("specifier", "claude")
        (self.worktree / "swarmforge/bank/assignments.tsv").write_text("", encoding="utf-8")
        self.build("specifier", "claude")
        self.assertEqual([p.name for p in own.parent.iterdir()], ["swarm-mine.md"])


if __name__ == "__main__":
    unittest.main()
