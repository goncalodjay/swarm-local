"""What the roles are told: every bank assignment resolves, nothing points at a
removed subagent and the duo carries no Gherkin rules.

Run from the repo root:  python3 -m unittest discover -s tests/swarm_python
"""

import shutil
import sys
import tempfile
import unittest
from pathlib import Path

TEMPLATE = Path(__file__).resolve().parents[2] / "template"
sys.path.insert(0, str(TEMPLATE / "swarmforge" / "scripts"))

from swarm_python.launch import _write_agent_instruction  # noqa: E402

DUO = TEMPLATE / "teams" / "duo" / "swarmforge"
SOURCES = {"skill": "skills/{}/SKILL.md", "agent": "agents/{}.md"}


class PromptTests(unittest.TestCase):
    def test_every_assignment_of_both_teams_resolves_to_a_file(self):
        bank_dir = TEMPLATE / "swarmforge" / "bank"
        for tsv in (bank_dir / "assignments.tsv", DUO / "bank" / "assignments.tsv"):
            for line in tsv.read_text(encoding="utf-8").splitlines():
                if not line.strip() or line.startswith("#"):
                    continue
                _role, kind, name, when = line.split("\t")
                self.assertTrue((bank_dir / SOURCES[kind].format(name)).is_file(), (tsv, line))
                self.assertTrue(when.strip(), (tsv, line))

    def test_nothing_names_the_removed_comment_critic(self):
        for path in TEMPLATE.rglob("*"):
            if path.suffix in (".prompt", ".md", ".tsv"):
                self.assertNotIn("comment-critic", path.read_text(encoding="utf-8"), path)

    def test_the_duo_prompts_carry_no_gherkin_rules(self):
        with tempfile.TemporaryDirectory() as tmp:
            worktree = Path(tmp) / "wt"
            ignore = shutil.ignore_patterns("__pycache__", "toolchain", "bin")
            shutil.copytree(TEMPLATE / "swarmforge", worktree / "swarmforge", ignore=ignore)
            shutil.copytree(DUO, worktree / "swarmforge", ignore=ignore, dirs_exist_ok=True)
            for role in ("specifier", "reviewer"):
                prompt = Path(tmp) / f"{role}.md"
                _write_agent_instruction(role, worktree, prompt, "claude")
                text = prompt.read_text(encoding="utf-8").replace(str(worktree), "")
                self.assertNotIn("gherkin", text.lower(), role)


if __name__ == "__main__":
    unittest.main()
