"""End-user install, update and migration contracts for lane teams."""

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
SWARM_INIT = REPO / "swarm-init"
BASH = shutil.which("bash")


@unittest.skipUnless(BASH, "needs bash")
class LaneOptionTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.project = Path(self._tmp.name) / "project"
        self.project.mkdir()

    def run_init(self, *args):
        env = dict(os.environ)
        env.pop("SWARMFORGE_ASSUME_TTY", None)
        return subprocess.run(
            [BASH, str(SWARM_INIT), *args, str(self.project)],
            capture_output=True,
            text=True,
            env=env,
            timeout=30,
        )

    def test_legacy_duo_option_is_rejected_with_a_safe_migration_action(self):
        result = self.run_init("--team", "2", "--help")
        self.assertEqual(result.returncode, 2)
        self.assertIn("equipo de 2 agentes", result.stderr)
        self.assertIn("swarm-kura init --team lanes --lanes 3", result.stderr)
        self.assertIn("no se convierte", result.stderr)
        self.assertEqual(list(self.project.iterdir()), [])

    def test_lane_count_must_be_between_one_and_three(self):
        for value in ("0", "4", "many"):
            with self.subTest(value=value):
                result = self.run_init("--team", "lanes", "--lanes", value, "--help")
                self.assertEqual(result.returncode, 2)
                self.assertIn("--lanes needs an integer from 1 to 3", result.stderr)
                self.assertEqual(list(self.project.iterdir()), [])

    def test_help_offers_only_quad_and_lanes(self):
        result = self.run_init("--help")
        self.assertEqual(result.returncode, 0)
        self.assertIn("--team 4|lanes", result.stdout)
        self.assertIn("--lanes 1..3", result.stdout)
        self.assertNotIn("--team 4|2", result.stdout)


@unittest.skipUnless(BASH, "needs bash")
class LaneFreshInstallTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.project = self.root / "project"
        self.project.mkdir()
        self.home = self.root / "home"
        self.home.mkdir()
        self.bin = self.root / "bin"
        self.bin.mkdir()
        self.source = self.root / "source"
        self.source.mkdir()
        for name in ("template", "swarm", "swarm.cmd"):
            (self.source / name).symlink_to(REPO / name)
        self.source_init = self.source / "swarm-init"
        shutil.copy2(SWARM_INIT, self.source_init)
        bundle = self.source / "tui" / "dist" / "swarm-tui"
        bundle.parent.mkdir(parents=True)
        bundle.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        bundle.chmod(0o755)
        pi = self.bin / "pi"
        pi.write_text(
            "#!/usr/bin/env bash\n"
            "if [ \"${1:-}\" = --list-models ]; then printf 'test-provider test-model\\n'; fi\n",
            encoding="utf-8",
        )
        pi.chmod(0o755)

    def install(self, *team_args, wizard=False):
        # La cuarta respuesta mantiene acotada la prueba RED con el equipo anterior.
        answers = ("2\n1\n" if wizard else "") + "n\n" + "8\n1\n1\n\n" * 4
        env = {
            **os.environ,
            "HOME": str(self.home),
            "PATH": os.pathsep.join((str(self.bin), os.environ.get("PATH", ""))),
            "SWARMFORGE_PYTHON": sys.executable,
        }
        env.pop("SWARMFORGE_ASSUME_TTY", None)
        return subprocess.run(
            [
                BASH,
                str(self.source_init),
                "--languages",
                "Python",
                *([] if wizard else ["--team", "lanes"]),
                *team_args,
                str(self.project),
            ],
            input=answers,
            capture_output=True,
            text=True,
            env=env,
            timeout=120,
        )

    def assert_lane_install(self, result, count):
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        conf = (self.project / "swarmforge/swarmforge.conf").read_text(encoding="utf-8")
        self.assertIn(f"\nlanes {count}\n", "\n" + conf)
        rows = [line.split() for line in conf.splitlines() if line.startswith("window ")]
        self.assertEqual([row[1] for row in rows], ["specifier", "coder", "reviewer"])
        self.assertEqual([row[3] for row in rows], ["specifier", "coder", "reviewer"])
        self.assertTrue(all(row[2] == "pi" for row in rows))
        roles = self.project / "swarmforge/roles"
        self.assertEqual(
            sorted(path.name for path in roles.glob("*.prompt")),
            ["coder.prompt", "reviewer.prompt", "specifier.prompt"],
        )
        self.assertNotIn("{{LANGUAGES}}", (roles / "specifier.prompt").read_text(encoding="utf-8"))
        project_rules = (self.project / "swarmforge/constitution/articles/project.prompt").read_text(encoding="utf-8")
        self.assertIn("Project languages: Python.", project_rules)
        self.assertIn("coder-N", project_rules)
        self.assertTrue((self.project / "swarmforge/bank/assignments.tsv").is_file())

    def test_install_emits_unnumbered_role_rows_and_ready_assets(self):
        result = self.install("--lanes", "2")
        self.assert_lane_install(result, 2)

    def test_lane_count_defaults_to_three(self):
        result = self.install()
        self.assert_lane_install(result, 3)

    def test_wizard_selects_lanes_and_asks_for_the_lane_count(self):
        result = self.install(wizard=True)
        self.assert_lane_install(result, 1)
        self.assertIn("carriles", result.stderr)
        self.assertNotIn("2 agentes", result.stderr)


if __name__ == "__main__":
    unittest.main()
