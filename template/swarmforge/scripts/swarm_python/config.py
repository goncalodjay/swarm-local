import re
import sys
from dataclasses import dataclass
from pathlib import Path

from .ansi import RED, RESET
from . import team

VALID_AGENTS = {"claude", "codex", "copilot", "grok", "hermes", "kiro-cli", "opencode", "pi"}
VALID_RECEIVE_MODES = {"task", "batch"}
MASTER_WORKTREES = {"none", "master"}

SESSION_PREFIX = "swarmforge"
AGENT_WINDOW = "swarm"


@dataclass
class RoleRow:
    role: str
    agent: str
    session: str
    display_name: str
    worktree_name: str
    worktree_path: Path
    receive_mode: str
    extra_args: str
    workspace_id: str = ""
    pane_id: str = ""


def fail(message):
    print(f"{RED}Error:{RESET} {message}", file=sys.stderr)
    sys.exit(1)


def _display_name(role: str) -> str:
    parts = re.split(r"[-_\s]+", role)
    parts = [p for p in parts if p]
    out = []
    for p in parts:
        if p:
            out.append(p[0].upper() + p[1:])
        else:
            out.append(p)
    return " ".join(out)


def _session_name(role: str) -> str:
    return f"{SESSION_PREFIX}-{role}"


CLAUDE_CONFIG_DIRECTIVE = "claude_config_dir"


def claude_config_dir(config_file: Path) -> Path | None:
    """The Claude account of this project: the `claude_config_dir <dir>` line of
    swarmforge.conf, with `~` expanded. Every claude agent of the swarm starts
    and resumes with CLAUDE_CONFIG_DIR set to it, whatever the shell that ran
    ./swarm had. None when the line is absent (claude's own default applies)."""
    try:
        text = Path(config_file).read_text(encoding="utf-8")
    except OSError:
        return None
    found = None
    for raw in text.splitlines():
        fields = raw.strip().split(None, 1)
        if len(fields) == 2 and fields[0] == CLAUDE_CONFIG_DIRECTIVE:
            found = fields[1].strip()
    if not found:
        return None
    return Path(found).expanduser()


SUBAGENT_MODEL_DIRECTIVE = "subagent_model"
# What a CLI's subagents run on when swarmforge.conf says nothing; the CLIs not
# listed inherit the role's model.
DEFAULT_SUBAGENT_MODELS = {"claude": "sonnet"}


def subagent_model(config_file: Path, agent: str) -> str:
    """The model of `agent`'s native subagents: its `subagent_model <agent>
    <model>` line of swarmforge.conf. "" (also for `inherit`) is the role's."""
    found = DEFAULT_SUBAGENT_MODELS.get(agent, "")
    try:
        text = Path(config_file).read_text(encoding="utf-8")
    except OSError:
        text = ""
    for raw in text.splitlines():
        fields = raw.split()
        if len(fields) >= 3 and fields[0] == SUBAGENT_MODEL_DIRECTIVE and fields[1].lower() == agent:
            found = fields[2]
    return "" if found == "inherit" else found


def _expand_lane_windows(lines):
    """Expand the base coder/reviewer rows into numbered lane pairs."""
    lane_count = None
    for line_no, raw_line in enumerate(lines, start=1):
        fields = raw_line.strip().split()
        if not fields or fields[0] != "lanes":
            continue
        if lane_count is not None:
            fail(f"Duplicate lanes directive on line {line_no}")
        if len(fields) != 2 or not fields[1].isdigit():
            fail(f"Invalid lanes directive on line {line_no}: expected lanes <1..{team.MAX_LANES}>")
        lane_count = int(fields[1])
        if not 1 <= lane_count <= team.MAX_LANES:
            fail(f"Invalid lanes count on line {line_no}: expected 1..{team.MAX_LANES}")
    if lane_count is None:
        return lines

    windows = {}
    for line_no, raw_line in enumerate(lines, start=1):
        fields = raw_line.strip().split()
        if not fields or fields[0] != "window":
            continue
        if len(fields) < 4:
            fail(f"Invalid config line {line_no}: {raw_line.strip()}")
        if fields[1] in windows:
            fail(f"Duplicate role '{fields[1]}' in lane configuration")
        windows[fields[1]] = fields
    for role in ("specifier", "coder", "reviewer"):
        if role not in windows:
            fail(f"The lanes team requires a window row for '{role}'")

    expanded = []
    inserted = False
    for raw_line in lines:
        fields = raw_line.strip().split()
        if fields and fields[0] == "lanes":
            continue
        if len(fields) >= 2 and fields[0] == "window" and fields[1] in ("coder", "reviewer"):
            if not inserted:
                for lane in range(1, lane_count + 1):
                    for role in ("coder", "reviewer"):
                        row = list(windows[role])
                        row[1] = f"{role}-{lane}"
                        row[3] = f"{role}-{lane}"
                        expanded.append(" ".join(row))
                inserted = True
            continue
        expanded.append(raw_line)
    return expanded


def parse_config(ctx) -> list[RoleRow]:
    if not ctx.config_file.exists():
        fail(f"Config not found at {ctx.config_file}")
    if not ctx.constitution_file.exists():
        fail(f"Constitution prompt not found at {ctx.constitution_file}")

    rows: list[RoleRow] = []
    seen_roles: set[str] = set()
    seen_worktrees: set[str] = set()

    config_lines = _expand_lane_windows(
        ctx.config_file.read_text(encoding="utf-8").splitlines()
    )
    for line_no, raw_line in enumerate(config_lines, start=1):
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.split(None, 1)[0] in (CLAUDE_CONFIG_DIRECTIVE, SUBAGENT_MODEL_DIRECTIVE):
            continue
        fields = line.split()
        if len(fields) < 4:
            fail(f"Invalid config line {line_no}: {line}")

        keyword, role, agent, worktree, *trailing = fields
        agent = agent.lower()

        receive_mode = (
            trailing[0] if trailing and trailing[0] in VALID_RECEIVE_MODES else "task"
        )
        extra_tokens = (
            trailing[1:] if trailing and trailing[0] in VALID_RECEIVE_MODES else trailing
        )
        extra_args = " ".join(extra_tokens) if extra_tokens else None

        if keyword != "window":
            fail(f"Unknown config directive on line {line_no}: {keyword}")
        if "_" in role:
            fail(
                f"Invalid role '{role}' on line {line_no}: "
                "role names may not contain underscores"
            )
        if role in seen_roles:
            fail(f"Duplicate role '{role}' in {ctx.config_file}")
        if worktree not in MASTER_WORKTREES and worktree in seen_worktrees:
            fail(f"Duplicate worktree '{worktree}' in {ctx.config_file}")
        if "/" in worktree or worktree in (".", ".."):
            fail(f"Invalid worktree '{worktree}' for role '{role}'")
        if agent not in VALID_AGENTS:
            fail(f"Unsupported agent '{agent}' for role '{role}'")
        if receive_mode not in VALID_RECEIVE_MODES:
            fail(
                f"Invalid receive mode '{receive_mode}' for role '{role}' on line "
                f"{line_no}: expected task or batch"
            )

        prompt_file = ctx.roles_dir / f"{team.role_type(role)}.prompt"
        if not prompt_file.exists():
            fail(f"Missing role prompt {prompt_file}")

        if worktree in MASTER_WORKTREES:
            worktree_path = ctx.working_dir
        else:
            worktree_path = ctx.worktrees_dir / worktree

        rows.append(
            RoleRow(
                role=role,
                agent=agent,
                session=_session_name(role),
                display_name=_display_name(role),
                worktree_name=worktree,
                worktree_path=worktree_path,
                receive_mode=receive_mode,
                extra_args=extra_args,
            )
        )
        seen_roles.add(role)
        if worktree not in MASTER_WORKTREES:
            seen_worktrees.add(worktree)

    if not rows:
        fail(f"No windows defined in {ctx.config_file}")

    return rows
