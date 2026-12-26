import os
import subprocess
import sys
from pathlib import Path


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
    parts = cwd.parts
    for i, part in enumerate(parts[:-1]):
        if part != ".worktrees" or not parts[i + 1].startswith("wave-"):
            continue
        try:
            rows = (Path(*parts[:i]) / ".swarmforge" / "roles.tsv").read_text(encoding="utf-8")
        except OSError:
            break
        for line in rows.splitlines():
            fields = line.split("\t")
            if len(fields) > 2 and fields[0] == os.environ.get("SWARMFORGE_ROLE"):
                return Path(fields[2])
    return cwd


def state_dir() -> Path:
    return _role_dir() / ".swarmforge" / "handoffs"


def inbox_dir() -> Path:
    return state_dir() / "inbox"


def roles_file() -> Path:
    return project_root() / ".swarmforge" / "roles.tsv"
