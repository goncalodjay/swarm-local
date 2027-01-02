"""The command the user has is `swarm-kura`: prompts and messages must
recommend it, and it must work inside an agent's pane even on a machine
that runs the swarm from a clone (no swarm-kura installed).

Run from the repo root:  python3 -m unittest discover -s tests/swarm_python
"""

import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

TEMPLATE = Path(__file__).resolve().parents[2] / "template" / "swarmforge"
SCRIPTS = TEMPLATE / "scripts"
sys.path.insert(0, str(SCRIPTS))

from swarm_python.launch import write_swarm_kura_fallback  # noqa: E402

OLD_COMMAND = re.compile(r"(?<![\w/-])(?:\./)?swarm (plan|stop|tui)\b")


class RecommendationTests(unittest.TestCase):
    def test_no_prompt_or_message_recommends_the_old_command(self):
        files = [p for p in TEMPLATE.rglob("*") if p.suffix in (".prompt", ".py") and "__pycache__" not in p.parts]
        offenders = []
        for path in files:
            for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
                if OLD_COMMAND.search(line):
                    offenders.append(f"{path.relative_to(TEMPLATE)}:{n}: {line.strip()}")
        self.assertEqual(offenders, [])


@unittest.skipIf(shutil.which("bash") is None or os.name == "nt", "needs a POSIX bash")
class FallbackTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        tmp = Path(self._tmp.name)
        self.project = tmp / "proj"
        self.project.mkdir()
        swarm = self.project / "swarm"
        swarm.write_text('#!/usr/bin/env bash\necho "project swarm: $*"\n')
        swarm.chmod(0o755)
        self.bin = tmp / "bin" / "coder"
        write_swarm_kura_fallback(self.bin, self.project)
        self.system = os.pathsep.join(p for p in ("/usr/bin", "/bin") if Path(p).is_dir())

    def run_kura(self, *args, extra_path=""):
        path = os.pathsep.join(x for x in (str(self.bin), extra_path, self.system) if x)
        return subprocess.run([str(self.bin / "swarm-kura"), *args], capture_output=True, text=True,
                              env={"PATH": path, "HOME": self._tmp.name})

    def test_without_an_installed_swarm_kura_it_uses_the_projects_swarm(self):
        self.assertEqual(self.run_kura("plan", "status").stdout.strip(), "project swarm: plan status")
        self.assertEqual(self.run_kura("stop").stdout.strip(), "project swarm: stop")
        self.assertEqual(self.run_kura("start").stdout.strip(), "project swarm:")

    def test_other_commands_say_what_is_missing(self):
        result = self.run_kura("update")
        self.assertEqual(result.returncode, 127)
        self.assertIn("no está instalado", result.stderr)

    def test_an_installed_swarm_kura_wins(self):
        installed = Path(self._tmp.name) / "installed"
        installed.mkdir()
        real = installed / "swarm-kura"
        real.write_text('#!/usr/bin/env bash\necho "real: $*"\n')
        real.chmod(0o755)
        result = self.run_kura("plan", "approve", extra_path=str(installed))
        self.assertEqual(result.stdout.strip(), "real: plan approve")



@unittest.skipIf(shutil.which("bash") is None or os.name == "nt", "needs a POSIX bash")
class InstallerExitTests(unittest.TestCase):
    """`swarm-kura update` treats a non-zero installer exit as a failure and
    stops before updating the project, so "already up to date" must exit 0."""

    def test_an_early_exit_before_the_work_dir_exists_succeeds(self):
        install = (Path(__file__).resolve().parents[2] / "install.sh").read_text(encoding="utf-8")
        cleanup = next(line for line in install.splitlines() if line.startswith("cleanup()"))
        script = f'set -euo pipefail\nWORK=""\n{cleanup}\ntrap cleanup EXIT\nexit 0\n'
        self.assertEqual(subprocess.run(["bash", "-c", script]).returncode, 0)

if __name__ == "__main__":
    unittest.main()


@unittest.skipIf(shutil.which("bash") is None or os.name == "nt", "needs a POSIX bash")
class ClaudeConfigForwardingTests(unittest.TestCase):
    """`swarm-kura init|update --claude-config DIR` reaches swarm-init, which
    writes the project's Claude account into swarmforge.conf."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        tmp = Path(self._tmp.name)
        # A clone-like root (no INSTALL_INFO): update only updates the project.
        self.root = tmp / "kura"
        (self.root / "bin").mkdir(parents=True)
        shutil.copy(Path(__file__).resolve().parents[2] / "bin" / "swarm-kura", self.root / "bin" / "swarm-kura")
        lib = self.root / "template" / "swarmforge" / "scripts" / "lib"
        lib.mkdir(parents=True)
        shutil.copy(SCRIPTS / "lib" / "python.sh", lib / "python.sh")
        self.calls = tmp / "calls"
        init = self.root / "swarm-init"
        init.write_text(f'#!/usr/bin/env bash\nprintf "%s\\n" "$*" >>"{self.calls}"\n')
        init.chmod(0o755)
        self.project = tmp / "proj"
        (self.project / "swarmforge").mkdir(parents=True)
        (self.project / "swarmforge" / "swarmforge.conf").write_text("window specifier claude master\n")
        self.home = tmp / "home"
        self.home.mkdir()

    def kura(self, *args):
        result = subprocess.run(["bash", str(self.root / "bin" / "swarm-kura"), *args], capture_output=True,
                                text=True, cwd=self.project, env={**os.environ, "HOME": str(self.home)})
        self.assertEqual(result.returncode, 0, result.stderr)
        return self.calls.read_text().splitlines()

    def test_update_passes_the_account_to_swarm_init(self):
        self.assertEqual(self.kura("update", "--claude-config", "/cuentas/personal"),
                         [f"--update --claude-config /cuentas/personal {self.project}"])

    def test_update_project_passes_the_account_to_swarm_init(self):
        self.assertEqual(self.kura("update-project", str(self.project), "--yes", "--claude-config", "/c/t"),
                         [f"--update --yes --claude-config /c/t {self.project}"])

    def test_init_passes_the_lane_team_count_and_account_to_swarm_init(self):
        (self.project / "swarmforge" / "swarmforge.conf").unlink()
        self.assertEqual(
            self.kura("init", "--team", "lanes", "--lanes", "2", "--claude-config", "/c/t"),
            [f"--team lanes --lanes 2 --claude-config /c/t {self.project}"],
        )

    def test_help_offers_lanes_instead_of_the_retired_duo(self):
        result = subprocess.run(
            ["bash", str(self.root / "bin/swarm-kura"), "help"],
            capture_output=True,
            text=True,
            env={**os.environ, "HOME": str(self.home)},
        )
        self.assertEqual(result.returncode, 0)
        self.assertIn("--team 4|lanes", result.stderr)
        self.assertIn("--lanes 1..3", result.stderr)
        self.assertNotIn("--team 4|2", result.stderr)
