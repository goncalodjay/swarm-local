"""The project's Claude account: `claude_config_dir <dir>` in swarmforge.conf.

Every claude agent starts and resumes with CLAUDE_CONFIG_DIR set to it, so a
project keeps the same account whatever the terminal that ran ./swarm had."""
import io
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

SCRIPTS = Path(__file__).resolve().parents[2] / "template" / "swarmforge" / "scripts"
sys.path.insert(0, str(SCRIPTS))

from swarm_python.config import RoleRow, claude_config_dir, parse_config  # noqa: E402
from swarm_python.entrypoints.swarm_cli import check_claude_account  # noqa: E402
from swarm_python.launch import build_launch_command  # noqa: E402
from swarm_python.paths import build_context  # noqa: E402
from swarm_python.sessions import SessionPlan  # noqa: E402


class ProjectWithConf(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        sf = self.root / "swarmforge"
        (sf / "roles").mkdir(parents=True)
        (sf / "constitution.prompt").write_text("c\n", encoding="utf-8")
        (sf / "roles" / "specifier.prompt").write_text("s\n", encoding="utf-8")
        (self.root / ".swarmforge" / "prompts").mkdir(parents=True)
        self.account = self.root / "claude-trabajo"
        self.account.mkdir()
        self.conf = sf / "swarmforge.conf"
        self.ctx = build_context(self.root, SCRIPTS)

    def write_conf(self, *extra):
        self.conf.write_text("# header\nwindow specifier claude master\n" + "".join(f"{l}\n" for l in extra),
                             encoding="utf-8")

    def row(self, agent):
        return RoleRow(role="specifier", agent=agent, session="swarmforge-specifier", display_name="Specifier",
                       worktree_name="master", worktree_path=self.root, receive_mode="task", extra_args=None)


class ConfLineTest(ProjectWithConf):
    def test_without_the_line_there_is_no_project_account(self):
        self.write_conf()
        self.assertIsNone(claude_config_dir(self.conf))

    def test_the_line_names_the_account_and_expands_the_home(self):
        self.write_conf("claude_config_dir ~/.claude-trabajo")
        self.assertEqual(claude_config_dir(self.conf), Path.home() / ".claude-trabajo")

    def test_the_roles_still_parse_with_the_line(self):
        self.write_conf(f"claude_config_dir {self.account}")
        self.assertEqual([r.role for r in parse_config(self.ctx)], ["specifier"])


class LaunchTest(ProjectWithConf):
    def command(self, agent, plan):
        with mock.patch("swarm_python.launch.shutil.which", side_effect=lambda a: f"/usr/bin/{a}"):
            return build_launch_command(self.ctx, 0, self.row(agent), plan)

    def test_claude_starts_and_resumes_with_the_project_account(self):
        self.write_conf(f"claude_config_dir {self.account}")
        for plan in (SessionPlan("u-1", resume=False), SessionPlan("u-1", resume=True)):
            self.assertIn(f"export CLAUDE_CONFIG_DIR={self.account} && ", self.command("claude", plan))

    def test_other_agents_and_projects_without_the_line_are_untouched(self):
        self.write_conf(f"claude_config_dir {self.account}")
        self.assertNotIn("CLAUDE_CONFIG_DIR", self.command("codex", None))
        self.write_conf()
        self.assertNotIn("CLAUDE_CONFIG_DIR", self.command("claude", SessionPlan("u-1", resume=False)))


class StartCheckTest(ProjectWithConf):
    def check(self, environ, agent="claude"):
        out = io.StringIO()
        with redirect_stdout(out):
            error = check_claude_account(self.conf, [self.row(agent)], environ)
        return error, out.getvalue()

    def test_a_terminal_with_another_account_is_warned_and_the_project_wins(self):
        self.write_conf(f"claude_config_dir {self.account}")
        error, out = self.check({"CLAUDE_CONFIG_DIR": str(self.root / "otra")})
        self.assertIsNone(error)
        self.assertIn(f"usan la cuenta del proyecto, {self.account}", out)

    def test_the_same_account_in_the_terminal_says_nothing(self):
        self.write_conf(f"claude_config_dir {self.account}")
        self.assertEqual(self.check({"CLAUDE_CONFIG_DIR": str(self.account)}), (None, ""))

    def test_a_missing_account_folder_stops_the_start(self):
        self.write_conf(f"claude_config_dir {self.root / 'no-existe'}")
        error, _ = self.check({})
        self.assertIn("no existe", error)

    def test_a_terminal_account_without_the_line_suggests_it(self):
        self.write_conf()
        error, out = self.check({"CLAUDE_CONFIG_DIR": str(self.account)})
        self.assertIsNone(error)
        self.assertIn(f"claude_config_dir {self.account}", out)

    def test_a_swarm_without_claude_agents_is_not_checked(self):
        self.write_conf(f"claude_config_dir {self.root / 'no-existe'}")
        self.assertEqual(self.check({"CLAUDE_CONFIG_DIR": "/x"}, agent="codex"), (None, ""))


if __name__ == "__main__":
    unittest.main()
