#!/usr/bin/env python3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

import dataclasses
import os
import subprocess
from dataclasses import replace

from swarm_python import agent_state, mcp
from swarm_python.ansi import BOLD, CYAN, GREEN, RED, RESET, YELLOW
from swarm_python.config import AGENT_WINDOW, RoleRow, claude_config_dir, parse_config
from swarm_python.deps import (
    binary_os,
    check_backends,
    check_toolchain,
    command_exists,
    host_platform,
    require,
    toolchain_report,
    toolchain_summary,
)
from swarm_python.env import utf8_environ
from swarm_python.git_ops import (
    init_repo_if_missing,
    prepare_handoff_dirs,
    prepare_worktrees,
    WorktreeError,
    sync_worktree_scripts,
    ensure_runtime_git_excludes,
)
from swarm_python.herdr_ops import (
    ensure_herdr_integrations,
    ensure_session_server,
    is_session_running,
    workspace_close,
    workspace_create,
    workspace_list,
)
from swarm_python.launch import build_launch_command
from swarm_python.paths import build_context
from swarm_python.scheduler import HerdrPanes
from swarm_python.sleep_inhibit import prefix as sleep_inhibit_prefix
from swarm_python.tsv import read_tsv, write_tsv

HANDOFFD = Path(__file__).resolve().parent / "handoffd.py"
STOP_DAEMON = Path(__file__).resolve().parent / "stop_handoff_daemon.py"

REQUIRED_SH_HELPERS = [
    "swarmforge.sh",
    "swarm_handoff.sh",
    "ready_for_next.sh",
    "done_with_current.sh",
    "stop_handoff_daemon.sh",
    "swarm-cleanup.sh",
]

REQUIRED_PY_HELPERS = [
    "swarm_cli.py",
    "swarm_handoff.py",
    "ready_for_next.py",
    "done_with_current.py",
    "handoffd.py",
    "stop_handoff_daemon.py",
]


def fail(message):
    print(f"{RED}Error:{RESET} {message}", file=sys.stderr)
    sys.exit(1)


def check_helpers(ctx):
    for helper in REQUIRED_SH_HELPERS:
        path = ctx.script_dir / helper
        if not (path.exists() and os.access(path, os.X_OK)):
            fail(f"Required helper script not found or not executable: {path}")
    entrypoints_dir = ctx.script_dir / "swarm_python" / "entrypoints"
    for helper in REQUIRED_PY_HELPERS:
        path = entrypoints_dir / helper
        if not (path.exists() and os.access(path, os.X_OK)):
            fail(f"Required Python helper not found or not executable: {path}")


def write_sessions_tsv(ctx, roles):
    rows = [
        [str(i + 1), r.role, r.session, r.display_name, r.agent]
        for i, r in enumerate(roles)
    ]
    write_tsv(ctx.sessions_file, rows)


def write_roles_tsv(ctx, roles):
    rows = [
        [
            r.role,
            r.worktree_name,
            str(r.worktree_path),
            r.session,
            r.display_name,
            r.agent,
            r.receive_mode,
            r.pane_id,
            r.workspace_id,
        ]
        for r in roles
    ]
    write_tsv(ctx.roles_file, rows)


def prepare_workspace(ctx, roles):
    for d in (
        ctx.state_dir,
        ctx.notify_dir,
        ctx.prompts_dir,
        ctx.worktrees_dir,
        ctx.daemon_dir,
    ):
        d.mkdir(parents=True, exist_ok=True)
    ctx.herdr_session_file.write_text(ctx.herdr_session + "\n", encoding="utf-8")
    check_helpers(ctx)
    write_sessions_tsv(ctx, roles)
    write_roles_tsv(ctx, roles)


def check_claude_account(config_file, roles, environ=None):
    """The Claude account of the project (`claude_config_dir` in swarmforge.conf).
    Returns an error when it names a folder that does not exist, else None, and
    prints a warning when the shell that ran ./swarm points elsewhere: the
    swarm uses the project's account, not the shell's."""
    if not any(r.agent == "claude" for r in roles):
        return None
    environ = os.environ if environ is None else environ
    account = claude_config_dir(config_file)
    shell = environ.get("CLAUDE_CONFIG_DIR", "")
    if account is None:
        if shell:
            print(f"{YELLOW}Aviso: tu terminal tiene CLAUDE_CONFIG_DIR={shell}, pero este proyecto no fija "
                  f"una cuenta de Claude. Para que los agentes la usen siempre, agrega a "
                  f"swarmforge/swarmforge.conf la línea: claude_config_dir {shell}{RESET}")
        return None
    if not account.is_dir():
        return (f"la cuenta de Claude del proyecto no existe: {account} "
                f"(línea claude_config_dir de swarmforge/swarmforge.conf).")
    if shell and Path(shell).expanduser().resolve() != account.resolve():
        print(f"{YELLOW}Aviso: tu terminal tiene CLAUDE_CONFIG_DIR={shell}; los agentes Claude usan la "
              f"cuenta del proyecto, {account}.{RESET}")
    return None


def warn_unblockable_mcp(ctx, roles):
    """Say which MCP servers will reach the agents of a CLI that cannot block them."""
    allowed = mcp.allowed_servers(ctx.config_file.parent)
    for agent in sorted({r.agent for r in roles} & set(mcp.UNBLOCKABLE_AGENTS)):
        servers = mcp.unblockable_servers(agent, ctx.working_dir, allowed)
        if servers:
            print(f"{YELLOW}Aviso: {agent} no permite bloquear servidores MCP al arrancar; sus agentes "
                  f"tendrán: {', '.join(servers)}. Quítalos de su configuración si no los quieres.{RESET}")


def report_toolchain(ctx):
    """Execute-check the bundled Gherkin tools, warn about unusable ones and leave
    the result in `.swarmforge/toolchain-check.txt` for the specifier to read.
    Never fatal: projects without Gherkin do not need the tools."""
    statuses = check_toolchain(ctx.state_dir / "toolchain" / "bin")
    problems = toolchain_report(statuses)
    check_file = ctx.state_dir / "toolchain-check.txt"
    try:
        if problems:
            head = "Gherkin toolchain: UNUSABLE tools (do not generate .feature files)"
        else:
            head = "Gherkin toolchain: ok"
        check_file.write_text(head + "\n" + toolchain_summary(statuses) + "\n", encoding="utf-8")
    except OSError:
        pass
    if problems:
        print(f"{YELLOW}Warning: the Gherkin toolchain is not usable on this machine:{RESET}")
        for line in problems.splitlines():
            print(f"{YELLOW}  - {line}{RESET}")


def stop_handoff_daemon(ctx):
    subprocess.run(
        [sys.executable, str(STOP_DAEMON), str(ctx.working_dir)],
        capture_output=True,
    )


def start_handoff_daemon(ctx):
    (ctx.daemon_dir / "stop").unlink(missing_ok=True)
    inhibit_prefix = sleep_inhibit_prefix()
    command = list(inhibit_prefix) + [sys.executable, str(HANDOFFD), str(ctx.working_dir)]
    log = open(ctx.handoff_daemon_log, "ab")
    try:
        subprocess.Popen(
            command, stdout=log, stderr=subprocess.STDOUT, env=utf8_environ(),
        )
    finally:
        log.close()
    extra = " with OS sleep prevention" if inhibit_prefix else ""
    print(f"{GREEN}Started handoff daemon{extra}.{RESET}")


def create_role_workspaces(ctx, roles):
    # cwd is ctx.working_dir, not the role's worktree: worktrees are created
    # by prepare_worktrees() right after this, and the launch command's own
    # `cd` moves each pane into its worktree once it exists.
    for r in roles:
        workspace_id, pane_id = workspace_create(ctx.herdr_session, ctx.working_dir, r.session)
        r.workspace_id = workspace_id
        r.pane_id = pane_id


def kill_existing_workspaces(ctx, roles):
    labels = {r.session for r in roles}
    for w in workspace_list(ctx.herdr_session):
        if w.get("label") in labels:
            print(
                f"{YELLOW}Existing SwarmForge workspace found: {w['label']}. "
                f"Closing it...{RESET}"
            )
            workspace_close(ctx.herdr_session, w["workspace_id"])


def run_main(root: str, open_tui: bool = True):
    require("herdr")
    require("git")
    require("engram")

    ctx = build_context(Path(root).resolve(), Path(__file__).resolve().parent.parent.parent)
    ensure_session_server(ctx.herdr_session)

    init_repo_if_missing(ctx.working_dir)
    ensure_runtime_git_excludes(ctx.working_dir)

    roles = parse_config(ctx)
    check_backends(roles)
    account_error = check_claude_account(ctx.config_file, roles)
    if account_error:
        fail(account_error)
    warn_unblockable_mcp(ctx, roles)
    for target, outcome in ensure_herdr_integrations({r.agent for r in roles}):
        if outcome == "installed":
            print(f"{GREEN}Integración de herdr instalada para {target}: su estado (trabajando, "
                  f"esperando, bloqueado) se detecta sin leer la pantalla.{RESET}")
        else:
            print(f"{YELLOW}No se pudo instalar la integración de herdr para {target} ({outcome}); "
                  f"su estado se detecta leyendo la pantalla.{RESET}")

    stop_handoff_daemon(ctx)
    kill_existing_workspaces(ctx, roles)

    print(CYAN + BOLD)
    print("  SwarmForge v1.0 Starting")
    print("  Disciplined agents build better software")
    print(RESET)
    print(f"{GREEN}Launching SwarmForge herdr workspaces...{RESET}")

    create_role_workspaces(ctx, roles)
    ctx = replace(ctx, roles=roles)

    prepare_workspace(ctx, roles)
    report_toolchain(ctx)
    try:
        prepare_worktrees(ctx.working_dir, roles)
    except WorktreeError as exc:
        # A role without its worktree would run git on the main checkout.
        print(f"{RED}swarm: {exc}{RESET}", file=sys.stderr)
        sys.exit(1)
    prepare_handoff_dirs(roles)
    sync_worktree_scripts(
        ctx.script_dir,
        ctx.state_dir,
        roles,
        ctx.sessions_file,
        ctx.roles_file,
        ctx.herdr_session_file,
    )
    # Only the first role (the specifier) starts now. The handoff daemon
    # launches every other role when work reaches it and parks it again
    # once it is idle, so a swarm keeps one agent in memory, not four.
    role_names = [r.role for r in roles]
    previous = agent_state.load(ctx.state_dir, role_names)
    agent_state.save(ctx.state_dir, agent_state.initial_state(role_names, previous))
    start_handoff_daemon(ctx)
    print(
        f"{GREEN}Starting {roles[0].display_name}; the other roles start "
        f"when work reaches them.{RESET}"
    )

    if open_tui:
        # The TUI holds the user until the specifier is ready, and quitting
        # it runs `swarm-kura stop`, so this one command covers the whole run.
        run_tui(str(ctx.working_dir))
        return

    print()
    print(f"{GREEN}{BOLD}SwarmForge is ready.{RESET}")
    print(f"Working directory: {ctx.working_dir}")
    print("Workspaces:")
    for r in roles:
        print(f"  {r.display_name}: {r.workspace_id} ({r.pane_id})")
    print(f"Agent states: {agent_state.state_path(ctx.state_dir)}")
    print()
    print(f"{GREEN}Tip: Write a handoff draft and run swarm_handoff while "
          f"the swarm is running.{RESET}")
    print(f"{GREEN}Tip: View or attach with 'herdr session attach "
          f"{ctx.herdr_session}' if needed.{RESET}")
    print(f"{GREEN}Tip: Stop everything with 'swarm-kura stop'.{RESET}")


def stop_swarm(root: str):
    """Tear a swarm down so nothing keeps holding memory: the scheduler
    first (so it cannot relaunch anything), then every role's agent, then
    the workspaces and the swarm's herdr server. Each role keeps its feature
    and session in agents.json, so the next `./swarm` resumes them."""
    ctx = build_context(Path(root).resolve(), Path(__file__).resolve().parent.parent.parent)
    stop_handoff_daemon(ctx)

    rows = read_tsv(ctx.roles_file)
    role_names = [row[0] for row in rows if row]
    session = ctx.herdr_session
    if ctx.herdr_session_file.exists():
        session = ctx.herdr_session_file.read_text(encoding="utf-8").strip() or session

    if is_session_running(session):
        panes = HerdrPanes(session)
        for row in rows:
            if len(row) > 7 and row[7]:
                panes.stop(row[7])
        labels = {row[3] for row in rows if len(row) > 3}
        for w in workspace_list(session):
            if w.get("label") in labels:
                workspace_close(session, w["workspace_id"])
        subprocess.run(["herdr", "--session", session, "server", "stop"], capture_output=True)

    if role_names and agent_state.state_path(ctx.state_dir).exists():
        state = agent_state.load(ctx.state_dir, role_names)
        for st in state.values():
            st["status"] = "parked"
        agent_state.save(ctx.state_dir, state)
    print(f"{GREEN}SwarmForge stopped.{RESET}")
    print()


def run_tui(root: str):
    tui_dir = Path(root) / ".swarmforge" / "tui"
    tui_bundle = tui_dir / "swarm-tui"
    if not tui_bundle.exists():
        windows_bundle = tui_dir / "swarm-tui.exe"
        if windows_bundle.exists():
            tui_bundle = windows_bundle
        else:
            fail(f"TUI bundle not found at {tui_bundle}")
    built_for = binary_os(tui_bundle)
    if built_for and built_for != host_platform()[0]:
        fail(
            f"The TUI in {tui_bundle} was built for {built_for}, not for this "
            f"{host_platform()[0]} machine (the project was copied from another "
            f"computer?). Reinstall it with: swarm-kura update --force"
        )
    print(f"{GREEN}Starting SwarmForge TUI in {RESET}{root}")
    os.chdir(str(root))
    # The TUI is a self-contained binary; it needs no interpreter on PATH.
    if os.name == "nt":
        # os.execv does not replace the process on Windows: this interpreter
        # exits at once, the calling shell gets its prompt back, and the shell
        # then competes with the TUI for console input. Wait for the TUI.
        sys.exit(subprocess.run([str(tui_bundle)]).returncode)
    os.execv(str(tui_bundle), [str(tui_bundle)])


def test_parse(root: str):
    ctx = build_context(Path(root).resolve(), Path(__file__).resolve().parent.parent.parent)
    roles = parse_config(ctx)
    prepare_workspace(ctx, roles)
    for r in roles:
        extra = f" {r.extra_args}" if r.extra_args else ""
        print(f"{r.role} {r.display_name} {r.worktree_path} {r.receive_mode}{extra}")
    sys.stdout.write(ctx.roles_file.read_text(encoding="utf-8"))
    sys.stdout.write(ctx.sessions_file.read_text(encoding="utf-8"))


def test_launch_command(root: str, agent: str, extra_args: str = ""):
    ctx = build_context(Path(root).resolve(), Path(__file__).resolve().parent.parent.parent)
    row = RoleRow(
        role="coder",
        agent=agent,
        session="swarmforge-coder",
        display_name="Coder",
        worktree_name="master",
        worktree_path=ctx.working_dir,
        receive_mode="task",
        extra_args=extra_args or None,
        workspace_id="w1",
        pane_id="w1:p1",
    )
    ctx.prompts_dir.mkdir(parents=True, exist_ok=True)
    print(build_launch_command(ctx, 1, row))


def test_sleep_inhibitor_prefix():
    print(" ".join(sleep_inhibit_prefix()))


KURA_COMMANDS = {
    "init", "install", "change", "config", "configure", "update", "upgrade",
    "update-project", "doctor", "uninstall",
}


def reject_unknown_command(cmd):
    if cmd in KURA_COMMANDS:
        print(
            f"{RED}Error:{RESET} 'swarm {cmd}' is not a swarm command. "
            f"Did you mean: swarm-kura {cmd}?",
            file=sys.stderr,
        )
    else:
        print(f"{RED}Error:{RESET} unknown command or project directory: {cmd}", file=sys.stderr)
        print("Usage: swarm [project-dir] | tui | plan | stop | --no-tui", file=sys.stderr)
    sys.exit(2)


def main():
    args = sys.argv[1:]
    cwd = str(Path.cwd())

    if not args:
        run_main(cwd)
        return

    cmd = args[0]
    if cmd == "tui":
        run_tui(args[1] if len(args) > 1 else cwd)
    elif cmd == "plan":
        from swarm_python import plan_cli
        sys.exit(plan_cli.main(args[1:]))
    elif cmd == "stop":
        stop_swarm(args[1] if len(args) > 1 else cwd)
    elif cmd == "--no-tui":
        run_main(args[1] if len(args) > 1 else cwd, open_tui=False)
    elif cmd == "--test-parse":
        test_parse(args[1] if len(args) > 1 else cwd)
    elif cmd == "--test-launch-command":
        root = args[1] if len(args) > 1 else cwd
        test_launch_command(root, args[2], args[3] if len(args) > 3 else "")
    elif cmd == "--test-sleep-inhibitor-prefix":
        test_sleep_inhibitor_prefix()
    else:
        if cmd.startswith("-") or not Path(cmd).is_dir():
            reject_unknown_command(cmd)
        run_main(cmd)


if __name__ == "__main__":
    main()
