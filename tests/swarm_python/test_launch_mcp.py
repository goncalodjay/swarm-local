"""What a launch lets through: only the MCP servers of swarmforge/mcp.json, and
the subagent model of swarmforge.conf."""
import contextlib
import io
import json
import os
import shlex
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
TEMPLATE = ROOT / "template" / "swarmforge"
SCRIPTS = TEMPLATE / "scripts"
sys.path.insert(0, str(SCRIPTS))

from swarm_python import mcp  # noqa: E402
from swarm_python.config import RoleRow, parse_config  # noqa: E402
from swarm_python.entrypoints import swarm_cli  # noqa: E402
from swarm_python.launch import build_launch_command  # noqa: E402
from swarm_python.paths import build_context  # noqa: E402


class LaunchMcpTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.home = self.root / "home"
        env = mock.patch.dict(os.environ, {"HOME": str(self.home), "USERPROFILE": str(self.home)})
        env.start()
        self.addCleanup(env.stop)
        for name in ("XDG_CONFIG_HOME", "CODEX_HOME", "PI_CODING_AGENT_DIR", "HERMES_HOME", "COPILOT_HOME"):
            os.environ.pop(name, None)
        which = mock.patch("swarm_python.launch.shutil.which", side_effect=lambda a: f"/usr/bin/{a}")
        which.start()
        self.addCleanup(which.stop)
        (self.root / ".swarmforge" / "prompts").mkdir(parents=True)
        self.ctx = build_context(self.root, SCRIPTS)

    def write(self, path, text):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def command(self, agent):
        row = RoleRow(role="coder", agent=agent, session="s", display_name="Coder", worktree_name="master",
                      worktree_path=self.root, receive_mode="task", extra_args="")
        return build_launch_command(self.ctx, 1, row)

    def allow(self, *names):
        self.write(self.root / "swarmforge" / "mcp.json",
                   json.dumps({"mcpServers": {n: {"command": n} for n in names}}))

    def test_claude_only_gets_mcp_json_and_the_prompt_stays_positional(self):
        bare = self.command("claude")
        self.assertIn("--strict-mcp-config ", bare)
        self.assertNotIn("--mcp-config=", bare)
        self.assertIn("export ENABLE_CLAUDEAI_MCP_SERVERS=false", bare)
        self.allow("docs")
        self.assertIn(f"--strict-mcp-config --mcp-config={shlex.quote(str(self.root / 'swarmforge' / 'mcp.json'))} ",
                      self.command("claude"))

    def test_codex_disables_the_servers_not_allowed_with_and_without_tomllib(self):
        self.allow("docs")
        self.write(self.home / ".codex" / "config.toml",
                   '[mcp_servers.docs]\ncommand = "d"\n[mcp_servers.jira]\ncommand = "j"\n'
                   '[mcp_servers.jira.env]\nA = "1"\n')
        self.write(self.root / ".codex" / "config.toml", '[mcp_servers."local-db"]\ncommand = "l"\n')
        for parser in (mcp.tomllib, None):
            with mock.patch.object(mcp, "tomllib", parser):
                command = self.command("codex")
            self.assertIn("-c mcp_servers.jira.enabled=false -c mcp_servers.local-db.enabled=false ", command)
            self.assertNotIn("mcp_servers.docs", command)

    def test_only_numbered_roles_get_access_to_their_own_wave(self):
        self.assertNotIn("--add-dir=", self.command("claude"))
        self.write(self.ctx.config_file, "lanes 2\nwindow specifier claude master\n"
                   "window coder claude coder\nwindow reviewer codex reviewer\n")
        commands = {}
        for i, row in enumerate(parse_config(self._with_prompts())):
            commands[row.role] = build_launch_command(self.ctx, i, row)
        self.assertNotIn("--add-dir=", commands["specifier"])
        for lane in (1, 2):
            wave = self.root / ".worktrees" / f"wave-{lane}"
            for kind in ("coder", "reviewer"):
                role = f"{kind}-{lane}"
                command = commands[role]
                self.assertEqual(command.count("--add-dir="), 1)
                self.assertIn(f"--add-dir={shlex.quote(str(wave))} ", command)
                self.assertIn(f"export SWARMFORGE_LANE={lane} &&", command)
                self.assertIn(f"export SWARMFORGE_PORT_BASE={4000 + 100 * lane} &&", command)
                self.assertIn(f"cd {shlex.quote(str(self.root / '.worktrees' / role))} &&", command)

    def _with_prompts(self):
        self.write(self.ctx.constitution_file, "constitution")
        for kind in ("specifier", "coder", "reviewer"):
            self.write(self.ctx.roles_dir / f"{kind}.prompt", kind)
        return self.ctx

    def test_codex_disables_names_a_dotted_path_cannot_hold(self):
        self.write(self.home / ".codex" / "config.toml",
                   '[mcp_servers."a.b"]\ncommand = "a"\n[mcp_servers.jira]\ncommand = "j"\n')
        self.assertIn("""-c 'mcp_servers={"a.b"={enabled=false}}' -c mcp_servers.jira.enabled=false """,
                      self.command("codex"))

    def test_claude_gets_strict_json_when_mcp_json_has_comments(self):
        self.write(self.root / "swarmforge" / "mcp.json",
                   '{\n // mine\n "mcpServers": {"docs": {"command": "d"},},\n}\n')
        copy = self.root / ".swarmforge" / "mcp.json"
        self.assertIn(f"--mcp-config={shlex.quote(str(copy))} ", self.command("claude"))
        self.assertEqual(json.loads(copy.read_text(encoding="utf-8")), {"mcpServers": {"docs": {"command": "d"}}})

    def test_the_kiro_role_file_goes_when_the_role_changes_cli(self):
        self.write(self.root / "swarmforge" / "constitution.prompt", "c")
        role_file = self.root / ".kiro" / "agents" / "swarm-role-coder.json"
        self.command("kiro-cli")
        self.assertTrue(role_file.is_file())
        self.command("claude")
        self.assertFalse(role_file.exists())

    def test_opencode_reads_jsonc_and_disables_the_servers_not_allowed(self):
        self.allow("docs")
        self.write(self.home / ".config" / "opencode" / "opencode.jsonc",
                   '{\n // mine\n "mcp": {"docs": {}, "web": {"url": "https://x.dev/mcp"}, /* old */ },\n}\n')
        self.write(self.root / "opencode.json", "{broken")
        self.write(self.home / ".opencode" / "opencode.json", '{"mcp": {"dotdir": {}}}')
        self.assertIn('OPENCODE_CONFIG_CONTENT=\'{"mcp":{"web":{"enabled":false},"dotdir":{"enabled":false}}}\' ',
                      self.command("opencode"))

    def test_pi_drops_extensions_only_when_a_server_must_be_blocked(self):
        self.allow("docs")
        agent_dir = self.home / ".pi" / "agent"
        self.write(agent_dir / "extensions" / "herdr-agent-state.ts", "")
        self.write(agent_dir / "mcp.json", '{"mcpServers": {"docs": {"command": "d"}}}')
        self.assertNotIn("--no-extensions", self.command("pi"))
        self.write(self.root / ".pi" / "mcp.json", '{"mcpServers": {"web": {"url": "https://x.dev"}}}')
        command = self.command("pi")
        self.assertIn("--no-extensions -e builtin:llama.cpp", command)
        self.assertNotIn("builtin:mcp", command)
        self.assertIn(shlex.quote(str(agent_dir / "extensions" / "herdr-agent-state.ts")), command)

    def test_the_start_warns_about_servers_that_cannot_be_blocked(self):
        self.allow("docs")
        self.write(self.home / ".hermes" / "config.yaml",
                   "mcp_servers:\n  docs:\n    command: d\n# web:\n  jira:\n    env:\n      A: 1\nmodel: x\n")
        self.write(self.home / ".copilot" / "mcp-config.json", "not json")
        roles = [RoleRow("coder", a, "s", "Coder", "master", self.root, "task", "") for a in ("hermes", "copilot")]
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            swarm_cli.warn_unblockable_mcp(self.ctx, roles)
        self.assertEqual(len(out.getvalue().splitlines()), 1)
        self.assertIn("hermes", out.getvalue())
        self.assertIn("tendrán: jira.", out.getvalue())

    def test_the_subagent_model_of_the_conf_reaches_the_native_files(self):
        forge = self.root / "swarmforge"
        self.write(forge / "bank" / "assignments.tsv", "coder\tagent\thelper\talways\n")
        self.write(forge / "bank" / "agents" / "helper.md", "---\ndescription: helps\n---\nHelp.\n")
        self.write(forge / "constitution.prompt", "c")
        self.write(forge / "roles" / "coder.prompt", "r")
        conf = "window coder claude master\n"
        cases = [("", "claude", ".claude/agents/swarm-helper.md", "model: sonnet\n"),
                 ("subagent_model claude haiku\n", "claude", ".claude/agents/swarm-helper.md", "model: haiku\n"),
                 ("subagent_model codex gpt-mini\n", "codex", ".codex/agents/swarm-helper.toml",
                  'model = "gpt-mini"\n'),
                 ("subagent_model opencode a/b\n", "opencode", ".opencode/agents/swarm-helper.md", "model: a/b\n"),
                 ("subagent_model kiro-cli k1\n", "kiro-cli", ".kiro/agents/swarm-helper.json", '"model": "k1"')]
        for line, agent, path, expected in cases:
            self.write(forge / "swarmforge.conf", conf + line)
            self.assertEqual([r.role for r in parse_config(self.ctx)], ["coder"])
            self.command(agent)
            self.assertIn(expected, (self.root / path).read_text(encoding="utf-8"), agent)
        self.write(forge / "swarmforge.conf", conf + "subagent_model claude inherit\n")
        self.command("claude")
        self.assertNotIn("model:", (self.root / ".claude/agents/swarm-helper.md").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
