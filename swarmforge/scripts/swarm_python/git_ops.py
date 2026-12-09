import shutil
from pathlib import Path

from .proc import sh, sh_ok, sh_out

from . import git_guard


def ensure_runtime_git_excludes(working_dir: Path):
    """Keep the swarm's own paths out of git: info/exclude for every
    worktree, plus the local pre-commit guard (see git_guard). A dirty
    worktree would also block the post-merge sync, so this runs on every
    start."""
    return git_guard.protect(working_dir)


def init_repo_if_missing(working_dir: Path):
    if (working_dir / ".git").exists():
        return
    sh(["git", "init", str(working_dir)])
    sh(["git", "-C", str(working_dir), "branch", "-M", "master"])
    # Exclude before the first `git add .`, so the swarm's files never enter
    # the history; nothing is written into a .gitignore.
    git_guard.protect(working_dir)
    sh(["git", "-C", str(working_dir), "add", "."])
    sh(["git", "-C", str(working_dir), "commit", "-m", "Initial commit"])


class WorktreeError(RuntimeError):
    pass


def _restore_aside(aside: Path, target: Path):
    """Put back what sat in a role folder before its worktree existed (its
    handoff inbox, its copy of the scripts). A checked-out file wins over a
    leftover one; a leftover that cannot go back stays in `aside`."""
    for entry in list(aside.iterdir()):
        dest = target / entry.name
        if not dest.exists():
            entry.rename(dest)
        elif entry.is_dir() and dest.is_dir():
            shutil.copytree(entry, dest, dirs_exist_ok=True)
            shutil.rmtree(entry)
    try:
        aside.rmdir()
    except OSError:
        pass


def _adopt_copied_worktrees(working_dir: Path, roles):
    """Relink the role worktrees of a project that was copied or moved
    (/Users/... -> /home/..., or a second copy on the same machine).

    A copied worktree's .git file and this repository's record of it still
    name the original paths. Both links are rewritten here, not with
    `git worktree repair`: that command follows them, and when the original
    project still exists it relinks the original's worktrees to the copy
    (and on git 2.34 leaves the copy pointing at the original)."""
    common = sh_out(["git", "-C", str(working_dir), "rev-parse", "--git-common-dir"])
    if not common:
        return
    records = (Path(working_dir) / common).resolve() / "worktrees"
    for r in roles:
        if r.worktree_name in ("none", "master"):
            continue
        worktree = Path(r.worktree_path).resolve()
        dotgit = worktree / ".git"
        try:
            text = dotgit.read_text(encoding="utf-8").strip() if dotgit.is_file() else ""
        except OSError:
            continue
        if not text.startswith("gitdir:"):
            continue
        record = records / Path(text[len("gitdir:"):].strip()).name
        if not (record / "HEAD").is_file():
            continue  # not a worktree of this repository: the recovery below handles it
        try:
            dotgit.write_text(f"gitdir: {record}\n", encoding="utf-8")
            (record / "gitdir").write_text(f"{dotgit}\n", encoding="utf-8")
        except OSError:
            continue


def prepare_worktrees(working_dir: Path, roles):
    # Before prune: a copied project's worktrees would look missing.
    _adopt_copied_worktrees(working_dir, roles)
    # A registered worktree whose folder vanished blocks re-adding it.
    sh(["git", "-C", str(working_dir), "worktree", "prune"])
    for r in roles:
        if r.worktree_name in ("none", "master"):
            continue
        path = Path(r.worktree_path)
        if (path / ".git").exists():
            continue
        branch = f"swarmforge-{r.worktree_name}"
        # git refuses a folder that is not empty ("already exists"), and the
        # swarm writes the role's inbox and scripts there, so a folder left
        # without its worktree would never get one back: move it aside first.
        aside = None
        if path.is_dir() and any(path.iterdir()):
            aside = path.with_name(f".{path.name}.pre-worktree")
            if aside.exists():
                shutil.rmtree(aside)
            path.rename(aside)
        # An existing branch may hold the role's commits: check it out as it
        # is instead of resetting it to HEAD.
        exists = sh_ok(
            ["git", "-C", str(working_dir), "rev-parse", "--verify", "--quiet", f"refs/heads/{branch}"]
        )
        if exists:
            args = ["--force", str(path), branch]
        else:
            args = ["--force", "-b", branch, str(path), "HEAD"]
        result = sh(["git", "-C", str(working_dir), "worktree", "add", *args])
        if result.returncode != 0:
            if aside is not None and not path.exists():
                aside.rename(path)
            raise WorktreeError(
                f"could not create the {r.role} worktree at {path}: "
                f"{(result.stderr or result.stdout).strip()}"
            )
        if aside is not None:
            _restore_aside(aside, path)


def prepare_handoff_dirs(roles):
    for r in roles:
        for sub in (
            "outbox/tmp",
            "sent",
            "failed",
            "inbox/new",
            "inbox/in_process",
            "inbox/completed",
        ):
            (r.worktree_path / ".swarmforge" / "handoffs" / sub).mkdir(
                parents=True, exist_ok=True
            )


def _sync_role_documents(source: Path, target: Path):
    """The role prompts and the constitution are read from the role's own
    worktree when its launch prompt is assembled. swarmforge/ is excluded from
    git, so a worktree never receives them by checkout: copy them here."""
    # Replaced whole, so a skill removed from the bank leaves the worktree too.
    if (target / "bank").exists():
        shutil.rmtree(target / "bank")
    for name in ("roles", "constitution", "bank"):
        if (source / name).is_dir():
            shutil.copytree(source / name, target / name, dirs_exist_ok=True)
    for name in ("constitution.prompt", "architecture.local.md"):
        if (source / name).is_file():
            shutil.copy2(source / name, target / name)


def sync_worktree_scripts(script_dir: Path, state_dir: Path, roles, sessions_file, roles_file, herdr_session_file):
    for r in roles:
        if str(r.worktree_path) == str(state_dir.parent):
            continue
        role_scripts_dir = r.worktree_path / "swarmforge" / "scripts"
        role_state_dir = r.worktree_path / ".swarmforge"
        role_scripts_dir.mkdir(parents=True, exist_ok=True)
        for entry in script_dir.iterdir():
            target = role_scripts_dir / entry.name
            if entry.is_dir():
                shutil.copytree(entry, target, dirs_exist_ok=True)
            else:
                shutil.copy2(entry, target)
        _sync_role_documents(script_dir.parent, r.worktree_path / "swarmforge")
        (role_state_dir / "notify").mkdir(parents=True, exist_ok=True)
        toolchain_src = state_dir / "toolchain"
        if toolchain_src.exists():
            shutil.copytree(
                toolchain_src,
                role_state_dir / "toolchain",
                dirs_exist_ok=True,
            )
        shutil.copy2(sessions_file, role_state_dir / "sessions.tsv")
        shutil.copy2(roles_file, role_state_dir / "roles.tsv")
        shutil.copy2(herdr_session_file, role_state_dir / "herdr-session")
