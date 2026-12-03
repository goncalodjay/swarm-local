import json
import os
import re
import shlex
import shutil
from pathlib import Path

from .config import AGENT_WINDOW, RoleRow
from .env import UTF8_ENV, shell_quote
from .sessions import RESUME_PROMPT, SessionPlan


PROMPT_POINTER = (
    "Your full operating instructions are in the file {path}. "
    "Read that whole file now and follow it exactly before doing anything else."
)


def is_cmd_shim(path: str) -> bool:
    """True for Windows batch shims, which cmd.exe executes with its 8191-char
    command-line limit (unlike native executables)."""
    return Path(path).suffix.lower() in (".cmd", ".bat")


def _extra_args_prefix(row: RoleRow) -> str:
    return f"{row.extra_args} " if row.extra_args else ""


HELPER_NAMES = ("ready_for_next", "done_with_current", "swarm_handoff")


def to_msys_path(path) -> str:
    """Turn a Windows drive path into `/c/dev/x`, the form Git Bash accepts anywhere
    in a command, including inside a `:`-separated PATH where `C:` would be split."""
    text = str(path).replace("\\", "/")
    if len(text) >= 2 and text[1] == ":" and text[0].isalpha():
        return f"/{text[0].lower()}{text[2:]}"
    return text


def _write_wrapper(wrapper: Path, body: str) -> None:
    """Idempotent and atomic: a relaunch must not truncate a wrapper another
    pane is executing, so write a temp file and swap it in only on change."""
    try:
        if wrapper.read_bytes() == body.encode("utf-8"):
            wrapper.chmod(0o755)
            return
    except OSError:
        pass
    tmp = wrapper.with_name(f".{wrapper.name}.{os.getpid()}.tmp")
    tmp.write_text(body, encoding="utf-8", newline="\n")
    tmp.chmod(0o755)
    os.replace(tmp, wrapper)


def write_posix_helper_wrappers(bin_dir: Path, script_dir: Path, run_with_bash: bool = False) -> None:
    """Bare-name entry points (`ready_for_next`) for bash. PowerShell/cmd get
    them as `.cmd` shims next to the scripts, but Git Bash never resolves a
    `.cmd` for a bare name, so the wrappers are generated here (untracked) on
    every OS. With `run_with_bash` (Windows) the wrapper runs the script through
    `bash` instead of relying on its exec bit or shebang."""
    bin_dir.mkdir(parents=True, exist_ok=True)
    for name in HELPER_NAMES:
        wrapper = bin_dir / name
        if run_with_bash:
            target = shell_quote(to_msys_path(script_dir / (name + ".sh")))
            body = f'#!/usr/bin/env bash\nexec "${{BASH:-bash}}" {target} "$@"\n'
        else:
            body = (
                "#!/usr/bin/env bash\nexec "
                f'{shell_quote(str(script_dir / (name + ".sh")))} "$@"\n'
            )
        _write_wrapper(wrapper, body)


# opencode's interactive TUI (2.x) dropped `--model` and `--agent`: only
# `opencode run` still takes them, and the TUI exits on "Unrecognized flag".
# Both still work as config, and OPENCODE_CONFIG_CONTENT is inline config that
# every opencode version reads, so they travel there instead of as flags.
_OPENCODE_CONFIG_FLAGS = {"--model": "model", "-m": "model", "--agent": "default_agent"}


def _opencode_args(row: RoleRow) -> tuple[str, str]:
    """Split a role's extra args into (env prefix, remaining TUI flags)."""
    if not row.extra_args:
        return "", ""
    tokens = shlex.split(row.extra_args)
    config: dict[str, str] = {}
    rest: list[str] = []
    i = 0
    while i < len(tokens):
        tok = tokens[i]
        name, eq, value = tok.partition("=")
        key = _OPENCODE_CONFIG_FLAGS.get(name)
        if key and eq:
            config[key] = value
        elif key and i + 1 < len(tokens):
            config[key] = tokens[i + 1]
            i += 1
        else:
            rest.append(tok)
        i += 1
    env = (
        f"OPENCODE_CONFIG_CONTENT={shell_quote(json.dumps(config, separators=(',', ':')))} "
        if config else ""
    )
    flags = "".join(f"{shell_quote(t)} " for t in rest)
    return env, flags


def _grok_wants_auto_approve(row: RoleRow) -> bool:
    args = row.extra_args
    if not args:
        return False
    if "--always-approve" in args:
        return True
    if "--yolo" in args:
        return True
    if re.search(r"--permission-mode\s+bypassPermissions", args):
        return True
    return False


def _grok_permission_prefix(row: RoleRow) -> str:
    if _grok_wants_auto_approve(row):
        return "--permission-mode bypassPermissions "
    return "--permission-mode acceptEdits "


def _write_agent_instruction(role: str, role_worktree: Path, prompt_file: Path):
    # Inline the constitution, its articles, and the role prompt instead of
    # telling the agent to go read them: every role otherwise burns its first
    # turn on the same fixed set of file reads before it can do anything.
    swarmforge_dir = role_worktree / "swarmforge"
    sections = []

    constitution_file = swarmforge_dir / "constitution.prompt"
    if constitution_file.exists():
        sections.append(constitution_file.read_text(encoding="utf-8"))

    articles_dir = swarmforge_dir / "constitution" / "articles"
    if articles_dir.is_dir():
        for path in sorted(articles_dir.glob("*.prompt")):
            sections.append(path.read_text(encoding="utf-8"))

    shared_dir = swarmforge_dir / "scripts" / "shared-articles"
    if shared_dir.is_dir():
        for path in sorted(shared_dir.glob("*.prompt")):
            sections.append(path.read_text(encoding="utf-8"))

    role_file = swarmforge_dir / "roles" / f"{role}.prompt"
    if role_file.exists():
        sections.append(role_file.read_text(encoding="utf-8"))

    sections.append(
        "The constitution, its articles, and your role above were loaded for "
        "you at startup; you do not need to re-read those files now."
    )
    prompt_file.write_text("\n\n---\n\n".join(sections) + "\n", encoding="utf-8")


def build_launch_command(ctx, index: int, row: RoleRow, session: SessionPlan | None = None) -> str:
    """Shell command that starts a role's agent in its pane.

    `session` names the backend session (see sessions.py). A fresh session
    gets the full constitution and role prompt as its first message; a
    resumed one already has it and only gets the short mail wake-up."""
    role = row.role
    agent = row.agent
    display = row.display_name
    role_worktree = row.worktree_path
    role_tool_bin = role_worktree / ".swarmforge" / "toolchain" / "bin"
    if str(role_worktree) == str(ctx.working_dir):
        role_script_dir = ctx.script_dir
    else:
        role_script_dir = role_worktree / "swarmforge" / "scripts"
    prompt_file = ctx.prompts_dir / f"{role}.md"

    _write_agent_instruction(role, role_worktree, prompt_file)

    # Resolve the agent binary at launch time so the herdr pane does not
    # depend on the shell's PATH inheriting the caller's env.
    resolved_bin = shutil.which(agent) or agent
    agent_bin = shell_quote(resolved_bin)

    # How the role prompt reaches the agent as a command-line argument. A
    # .cmd/.bat shim (npm installs on Windows) runs through cmd.exe, which
    # rejects command lines over 8191 chars; the prompt is far larger, so such
    # agents get a short instruction pointing at the prompt file instead.
    if is_cmd_shim(resolved_bin):
        inline_prompt = shell_quote(PROMPT_POINTER.format(path=prompt_file))
    else:
        inline_prompt = f'"$(<{shell_quote(str(prompt_file))})"'

    resuming = session is not None and session.resume
    if agent == "kiro-cli" and not (session is not None and session.session_id):
        resuming = False  # nothing recorded to continue: start fresh with the full prompt

    on_windows = os.name == "nt"
    bin_dir = ctx.state_dir / "bin" / role
    write_posix_helper_wrappers(bin_dir, role_script_dir, run_with_bash=on_windows)
    if on_windows:
        # Git Bash splits a raw drive-letter PATH entry at the colon, so every entry
        # goes in as `/c/...`. Script dir (with its `.cmd` shims, found by
        # PowerShell/cmd through PATHEXT) comes before the extensionless
        # wrappers, which only Git Bash falls through to.
        def pq(path):
            return shell_quote(to_msys_path(path))
        helper_path = f"{pq(role_script_dir)}:{pq(bin_dir)}:{pq(role_tool_bin)}:"
        project_path = pq(ctx.working_dir)
    else:
        helper_path = (f"{shell_quote(str(bin_dir))}:{shell_quote(str(role_script_dir))}:"
                       f"{shell_quote(str(role_tool_bin))}:")
        project_path = shell_quote(str(ctx.working_dir))

    base = (
        f"export SWARMFORGE_ROLE={shell_quote(role)} && "
        f"export ENGRAM_PROJECT={shell_quote(ctx.working_dir.name)} && "
        + "".join(f"export {k}={shell_quote(v)} && " for k, v in UTF8_ENV.items())
        + f"export PATH={helper_path}"
        "$PATH:"
        # The project root holds the `swarm` entry point (plan, stop...). It goes
        # LAST so nothing in the project can shadow a system command.
        f"{project_path} && "
        f"cd {shell_quote(str(role_worktree))} && "
    )
    if not resuming:
        # Fail loudly rather than start the agent with an empty prompt. Uses
        # only shell builtins so it works when the pane's PATH lacks coreutils.
        pf = shell_quote(str(prompt_file))
        base += (
            f"if [ ! -s {pf} ]; then "
            f"echo \"swarmforge: prompt file missing or empty: \"{pf} >&2; exit 1; fi && "
        )

    first_message = (
        shell_quote(RESUME_PROMPT) if resuming
        else inline_prompt
    )

    if agent == "claude":
        if session is None:
            session_args = ""
        elif session.resume:
            session_args = f"--resume {shell_quote(session.session_id)} "
        else:
            session_args = f"--session-id {shell_quote(session.session_id)} "
        agent_cmd = (
            f"{agent_bin} {session_args}"
            f"--append-system-prompt-file {shell_quote(str(prompt_file))} "
            f"--permission-mode acceptEdits -n {shell_quote(f'SwarmForge {display}')} "
            f"{_extra_args_prefix(row)}"
            f"{first_message}"
        )
    elif agent == "codex":
        agent_cmd = (
            f"{agent_bin} exec -C {shell_quote(str(role_worktree))} "
            f"{_extra_args_prefix(row)}"
            f'{inline_prompt}'
        )
    elif agent == "copilot":
        agent_cmd = (
            f"{agent_bin} -C {shell_quote(str(role_worktree))} "
            f"--name {shell_quote(f'SwarmForge {display}')} "
            f"{_extra_args_prefix(row)}"
            f'-i {inline_prompt}'
        )
    elif agent == "grok":
        agent_cmd = (
            f"{agent_bin} --cwd {shell_quote(str(role_worktree))} "
            f"{_grok_permission_prefix(row)}"
            f"{_extra_args_prefix(row)}"
            f'--rules {inline_prompt} '
            f'--verbatim {inline_prompt}'
        )
    elif agent == "opencode":
        config_env, flags = _opencode_args(row)
        agent_cmd = (
            f"{config_env}{agent_bin} {flags}"
            f'--prompt {inline_prompt}'
        )
    elif agent == "hermes":
        # Hermes freezes a session's route (model, provider, reasoning) when the
        # session is created and refuses to change it on a resume: `-c <name>
        # --create-if-missing` creates the session with the profile defaults and
        # then rejects the flags this run asked for ("Resume retains gateway
        # session policy; creation overrides are unsupported on resume").
        # So a fresh launch creates the session WITH this run's route, and a
        # resume continues the worktree's own session (`--in` scopes the lookup
        # to that worktree) leaving the frozen route alone.
        if resuming:
            agent_cmd = (
                f"{agent_bin} chat --in {shell_quote(str(role_worktree))} "
                f"--resume latest -q {first_message}"
            )
        else:
            agent_cmd = (
                f"{agent_bin} chat --in {shell_quote(str(role_worktree))} "
                f"{_extra_args_prefix(row)}"
                f"--query-file {shell_quote(str(prompt_file))}"
            )
    elif agent == "kiro-cli":
        # `kiro-cli chat [INPUT]` starts an interactive session with INPUT as
        # the first message. --model comes from the swarmforge.conf extra args
        # (verified in `kiro-cli chat --help`). kiro keeps neither the model
        # nor --trust-all-tools in a session, so a resume re-applies the
        # configured extra args or it would ask permission for every command.
        if resuming:
            agent_cmd = (
                f"{agent_bin} chat --resume-id {shell_quote(session.session_id)} "
                f"{_extra_args_prefix(row)}{first_message}"
            )
        else:
            agent_cmd = (
                f"{agent_bin} chat {_extra_args_prefix(row)}"
                f'{inline_prompt}'
            )
    elif agent == "pi":
        session_args = (
            f"--session-id {shell_quote(session.session_id)} "
            if session is not None else ""
        )
        agent_cmd = (
            f"{agent_bin} --name {shell_quote(f'SwarmForge {display}')} "
            f"{session_args}--no-context-files {_extra_args_prefix(row)}"
            f"{first_message}"
        )
    else:
        agent_cmd = ""

    command = base + agent_cmd

    # Record how and when the agent ended: the daemon only sees "the pane is
    # back at its shell", so without this a crash leaves no reason behind.
    # exit_code keeps the agent's status, and the script always ends with it
    # so the pane sees the agent's real exit status. The timestamp uses the
    # printf builtin (bash >= 4.2) and falls back to `date` on bash 3.2, the
    # /bin/bash macOS ships, where `%(...)T` is an invalid format.
    log_dir = ctx.state_dir / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    agent_log = shell_quote(str(log_dir / f"{role}-agent.log"))
    command += (
        "; exit_code=$?; "
        "printf -v swarm_ts '%(%Y-%m-%dT%H:%M:%S%z)T' -1 2>/dev/null "
        "|| swarm_ts=$(date '+%Y-%m-%dT%H:%M:%S%z' 2>/dev/null); "
        f"printf '%s agent-exit role={role} exit_code=%s\\n' \"$swarm_ts\" \"$exit_code\" "
        f">> {agent_log} 2>/dev/null"
    )

    if index == 0:
        cleanup_parts = [
            ";",
            "{",
            "nohup",
            shell_quote(str(ctx.script_dir / "swarm-cleanup.sh")),
            shell_quote(ctx.herdr_session),
            shell_quote(str(ctx.working_dir)),
        ]
        cleanup_parts.extend(shell_quote(r.workspace_id) for r in ctx.roles)
        # `&!` is zsh-only (background + disown) and a bare `& ;` is invalid
        # too: in bash both are syntax errors that kept the whole first-role
        # launch script from running. A `{ ... & }` group is valid in every
        # bash; nohup shields the cleanup from the pane's SIGHUP.
        cleanup_parts.extend([">/dev/null", "2>&1", "&", "}"])
        command += " " + " ".join(cleanup_parts)

    command += "; exit $exit_code"
    return command


def write_launch_script(ctx, role: str, command: str) -> Path:
    # herdr panes on Windows default to PowerShell, which can't parse the
    # POSIX syntax above. Writing it to a file and invoking that file with
    # an explicit `bash` keeps the pane's own shell (PowerShell, cmd, bash,
    # whatever) out of the picture entirely.
    script_path = ctx.prompts_dir / f"{role}.sh"
    script_path.write_text(f"#!/usr/bin/env bash\n{command}\n", encoding="utf-8")
    return script_path


def send_launch_command(session: str, pane_id: str, script_path: Path):
    from .herdr_ops import pane_run
    bash_bin = shutil.which("bash") or "bash"
    invocation = f'"{bash_bin}" "{script_path}"'
    if os.name == "nt":
        # PowerShell (the pane's default shell on Windows) treats a leading
        # quoted string as an expression, not a command, without the call
        # operator. POSIX shells choke on a leading `&`, so this must match
        # the OS the pane actually runs on, not the string's own syntax.
        invocation = f"& {invocation}"
    pane_run(session, pane_id, invocation)


def start_role(ctx, index: int, row: RoleRow, session: SessionPlan | None = None):
    """Launch a role's agent in its (idle) pane."""
    command = build_launch_command(ctx, index, row, session)
    script_path = write_launch_script(ctx, row.role, command)
    send_launch_command(ctx.herdr_session, row.pane_id, script_path)
