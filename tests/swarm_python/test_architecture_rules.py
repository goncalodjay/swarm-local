"""Every role gets the shared Project Architecture article (src/ + mirrored
tests/, ARCHITECTURE.md) and, when the project has one, its local rules in
swarmforge/architecture.local.md, which win over the article.

Run from the repo root:  python3 -m unittest discover -s tests/swarm_python
"""

import shutil
import sys
import tempfile
import unittest
from pathlib import Path

TEMPLATE = Path(__file__).resolve().parents[2] / "template" / "swarmforge"
sys.path.insert(0, str(TEMPLATE / "scripts"))

from swarm_python.git_ops import _sync_role_documents  # noqa: E402
from swarm_python.launch import _write_agent_instruction  # noqa: E402


class ArchitectureRulesTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.worktree = Path(self._tmp.name) / "coder"
        shutil.copytree(TEMPLATE, self.worktree / "swarmforge",
                        ignore=shutil.ignore_patterns("__pycache__", "toolchain", "bin"))
        self.prompt = Path(self._tmp.name) / "coder.md"

    def build(self):
        _write_agent_instruction("coder", self.worktree, self.prompt)
        return self.prompt.read_text(encoding="utf-8")

    def test_every_role_gets_the_architecture_article(self):
        text = self.build()
        self.assertIn("# Project Architecture", text)
        self.assertIn("mirrors `src/`", text)
        self.assertIn("ARCHITECTURE.md", text)

    def test_local_rules_come_after_the_article(self):
        (self.worktree / "swarmforge" / "architecture.local.md").write_text(
            "- Tests stay in spec/, as RSpec expects.\n", encoding="utf-8")
        text = self.build()
        self.assertIn("Tests stay in spec/", text)
        self.assertGreater(text.index("Tests stay in spec/"), text.index("# Project Architecture\n"))
        self.assertLess(text.index("Tests stay in spec/"), text.index("You are the coder."))

    def test_no_local_rules_no_local_section(self):
        self.assertNotIn("Local Rules", self.build())

    def test_local_rules_reach_every_role_worktree(self):
        source = Path(self._tmp.name) / "project" / "swarmforge"
        (source / "roles").mkdir(parents=True)
        (source / "architecture.local.md").write_text("local\n", encoding="utf-8")
        target = Path(self._tmp.name) / "reviewer" / "swarmforge"
        target.mkdir(parents=True)
        _sync_role_documents(source, target)
        self.assertEqual((target / "architecture.local.md").read_text(encoding="utf-8"), "local\n")


if __name__ == "__main__":
    unittest.main()
