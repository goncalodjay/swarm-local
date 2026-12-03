"""herdr reports an agent's state reliably only through its integration
(hooks); without it the state is guessed from the screen. The swarm installs
the integration for every configured agent herdr supports.

Run from the repo root:  python3 -m unittest discover -s tests/swarm_python
"""

import subprocess
import sys
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[2] / "template" / "swarmforge" / "scripts"
sys.path.insert(0, str(SCRIPTS))

from swarm_python.herdr_ops import ensure_herdr_integrations, parse_integration_status  # noqa: E402

STATUS = """pi: not installed (/home/u/.pi/agent/extensions/herdr-agent-state.ts)
claude: current (v11) (/home/u/.claude/hooks/herdr-agent-state.sh)
opencode: not installed (/home/u/.config/opencode/plugins/herdr-agent-state.js)
codex: outdated (v3) (/home/u/.codex/herdr-agent-state.sh)
letta (experimental): not installed (/home/u/.letta/hooks/herdr-agent-session.sh)
"""


class FakeRun:
    def __init__(self, install_rc=0):
        self.calls = []
        self.install_rc = install_rc

    def __call__(self, args, **_kw):
        self.calls.append(args)
        if args[1:3] == ["integration", "status"]:
            return subprocess.CompletedProcess(args, 0, STATUS, "")
        return subprocess.CompletedProcess(args, self.install_rc, "", "boom" if self.install_rc else "")


class IntegrationTests(unittest.TestCase):
    def test_status_lines_are_parsed(self):
        status = parse_integration_status(STATUS)
        self.assertEqual(status["claude"], "current")
        self.assertEqual(status["opencode"], "not installed")
        self.assertEqual(status["codex"], "outdated")
        self.assertEqual(status["letta"], "not installed")

    def test_only_missing_or_outdated_integrations_of_configured_agents_are_installed(self):
        run = FakeRun()
        done = ensure_herdr_integrations({"claude", "opencode", "codex", "kiro-cli"}, run=run)
        self.assertEqual(done, [("codex", "installed"), ("opencode", "installed")])
        installs = [c for c in run.calls if c[1:3] == ["integration", "install"]]
        self.assertEqual(installs, [["herdr", "integration", "install", "codex"],
                                    ["herdr", "integration", "install", "opencode"]])

    def test_agents_without_an_integration_cost_nothing(self):
        run = FakeRun()
        self.assertEqual(ensure_herdr_integrations({"kiro-cli"}, run=run), [])
        self.assertEqual(run.calls, [])

    def test_a_failed_install_is_reported_not_raised(self):
        done = ensure_herdr_integrations({"opencode"}, run=FakeRun(install_rc=1))
        self.assertEqual(done, [("opencode", "failed: boom")])

    def test_herdr_missing_is_not_fatal(self):
        def missing(*_a, **_k):
            raise FileNotFoundError("herdr")
        self.assertEqual(ensure_herdr_integrations({"opencode"}, run=missing), [])


if __name__ == "__main__":
    unittest.main()
