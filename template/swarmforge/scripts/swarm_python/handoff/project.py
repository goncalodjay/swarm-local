import os
import subprocess
import sys
from pathlib import Path

from .format import header_field
from .. import team


def _git_root_or_common() -> Path | None:
    r = subprocess.run(
        ["git", "rev-parse", "--show-toplevel"],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    if r.returncode == 0:
        root = Path(r.stdout.strip())
        if (root / ".swarmforge" / "roles.tsv").exists():
            return root
    r = subprocess.run(
        ["git", "rev-parse", "--git-common-dir"],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    if r.returncode == 0:
        common = Path(r.stdout.strip())
        if not common.is_absolute():
            common = (Path.cwd() / common).resolve()
        candidate = common.parent
        if (candidate / ".swarmforge" / "roles.tsv").exists():
            return candidate
    return None


def project_root() -> Path:
    cwd = Path.cwd()
    if (cwd / ".swarmforge" / "roles.tsv").exists():
        return cwd
    found = _git_root_or_common()
    if found is None:
        print("Cannot find SwarmForge project root", file=sys.stderr)
        sys.exit(1)
    return found


def _role_dir() -> Path:
    """The folder that holds the role's mailbox: the current one, except inside
    a wave worktree, where the role only visits to work on a feature."""
    cwd = Path.cwd()
    role = os.environ.get("SWARMFORGE_ROLE")
    lane = team.lane_of(role)
    parts = cwd.parts
    wave_root = next((Path(*parts[:i]) for i, part in enumerate(parts[:-1])
                      if part == ".worktrees" and parts[i + 1].startswith("wave-")), None)
    wave_roles = wave_root / ".swarmforge" / "roles.tsv" if wave_root is not None else None
    if lane is not None:
        try:
            mailbox = _registered_role_dir(wave_roles or roles_file(), role)
        except OSError:
            mailbox = None
        if mailbox is None:
            print(f"Cannot find the mailbox for role '{role}'.", file=sys.stderr)
            sys.exit(2)
        mailbox = mailbox.resolve()
        wave = mailbox.with_name(f"wave-{lane}")
        if cwd.is_relative_to(mailbox) or cwd.is_relative_to(wave):
            return mailbox
        if wave_roles is not None:
            print(f"Role '{role}' may only use worktree wave-{lane}.", file=sys.stderr)
        else:
            print(f"Role '{role}' must use its own mailbox or worktree wave-{lane}.", file=sys.stderr)
        sys.exit(2)

    if wave_roles is not None:
        try:
            return _registered_role_dir(wave_roles, role) or cwd
        except OSError:
            pass
    return cwd


def _registered_role_dir(path: Path, role: str | None) -> Path | None:
    for line in path.read_text(encoding="utf-8").splitlines():
        fields = line.split("\t")
        if len(fields) > 2 and fields[0] == role:
            return Path(fields[2])
    return None


def lane_mail_identity(path: Path, role: str) -> tuple[str, str]:
    """Plan and slice of the lane mail, or empty for unbound or misaddressed mail."""
    lane = team.lane_of(role)
    recipient = header_field(path, "recipient")
    if recipient and recipient != role:
        return ("", "")
    addressed = header_field(path, "to")
    if not recipient and addressed and role not in [r.strip() for r in addressed.split(",")]:
        return ("", "")
    plan_id = header_field(path, "plan_id")
    lane_task = header_field(path, f"lane-{lane}-task")
    task = ((lane_task or header_field(path, "task"))
            if header_field(path, "type") == "note"
            else (header_field(path, "task") or lane_task))
    return (plan_id, task) if plan_id and task else ("", "")


def state_dir() -> Path:
    return _role_dir() / ".swarmforge" / "handoffs"


def inbox_dir() -> Path:
    return state_dir() / "inbox"


def roles_file() -> Path:
    return project_root() / ".swarmforge" / "roles.tsv"
