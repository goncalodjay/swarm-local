"""Keep everything that belongs to the swarm out of the project's history.

The swarm puts its own files in a project: runtime state, role worktrees,
its scripts, the launcher, and the local acceptance suite (Gherkin features
and their pipeline). None of it may ever be committed or pushed.

Three local layers, none of which is ever published:
- `.git/info/exclude` hides the paths from `git status` and `git add`.
  `.gitignore` is NOT used: it is a tracked file, so its lines would be
  pushed and would announce the swarm in the project.
- a `pre-commit` hook in the repository's own hooks folder refuses a commit
  that stages one of the paths (exclude does not stop a path that is
  already tracked, or a `git add -f`).
- the swarm refuses to open a PR whose commit touches them (plan_flow).

A path the project tracks on purpose (a vendored `swarmforge/`, or the
swarm's own repository) is left out of all three.

Run as `python -m swarm_python.git_guard <project>` from swarm-init.
"""
import re
import sys
from pathlib import Path

from .bank import NATIVE_AGENT_DIRS, NATIVE_SKILL_DIRS
from .proc import sh, sh_out

# (exclude pattern, pathspec of the same path, regex over a staged path)
SWARM_PATHS = (
    (".swarmforge/", ".swarmforge", r"(.*/)?\.swarmforge/"),
    (".worktrees/", ".worktrees", r"(.*/)?\.worktrees/"),
    ("swarmforge/", "swarmforge", r"swarmforge/"),
    ("/features/", "features", r"features/"),
    ("/acceptance/", "acceptance", r"acceptance/"),
    ("/swarm", "swarm", r"swarm$"),
    ("/swarm.cmd", "swarm.cmd", r"swarm\.cmd$"),
    # The bank's copies in each agent CLI's folders (see bank.py).
    *((f"/{folder}/swarm-*/", f"{folder}/swarm-*", re.escape(folder) + r"/swarm-[^/]*/")
      for folder in NATIVE_SKILL_DIRS.values()),
    *((f"/{folder}/swarm-*", f"{folder}/swarm-*", re.escape(folder) + r"/swarm-[^/]*$")
      for folder, _ in NATIVE_AGENT_DIRS.values()),
)

# Lines older swarm versions wrote into the project's .gitignore.
LEGACY_GITIGNORE_LINES = (".swarmforge/", ".worktrees/", "swarmforge/")

HOOK_MARKER = "# swarmforge-guard"


def _git_path(working_dir: Path, name: str) -> Path:
    """`git rev-parse --git-path` answers relative to the working dir."""
    out = sh_out(["git", "-C", str(working_dir), "rev-parse", "--git-path", name])
    path = Path(out)
    return path if path.is_absolute() else Path(working_dir) / path


def tracked(working_dir: Path, pathspec: str) -> bool:
    """True when the project tracks that path on purpose."""
    return bool(sh_out(["git", "-C", str(working_dir), "ls-files", "--", pathspec]))


def guarded_paths(working_dir: Path):
    return [p for p in SWARM_PATHS if not tracked(working_dir, p[1])]


def _append_missing(file: Path, lines):
    file.parent.mkdir(parents=True, exist_ok=True)
    current = file.read_text(encoding="utf-8").splitlines() if file.exists() else []
    missing = [line for line in lines if line not in current]
    if missing:
        text = "\n".join(current)
        if text and not text.endswith("\n"):
            text += "\n"
        file.write_text(text + "\n".join(missing) + "\n", encoding="utf-8")
    return missing


def ensure_excludes(working_dir: Path, paths=None):
    """Write the swarm's paths into info/exclude, which lives in the
    repository's common dir and so covers every worktree at once."""
    paths = guarded_paths(working_dir) if paths is None else paths
    return _append_missing(_git_path(working_dir, "info/exclude"), [p[0] for p in paths])


def clean_gitignore(working_dir: Path):
    """Remove the lines older versions wrote into .gitignore. Returns the
    removed lines; the file is left untouched when there are none."""
    gitignore = Path(working_dir) / ".gitignore"
    if not gitignore.is_file():
        return []
    lines = gitignore.read_text(encoding="utf-8").splitlines()
    kept = [line for line in lines if line.strip() not in LEGACY_GITIGNORE_LINES]
    removed = [line for line in lines if line.strip() in LEGACY_GITIGNORE_LINES]
    if removed:
        gitignore.write_text("\n".join(kept) + ("\n" if kept else ""), encoding="utf-8")
    return removed


def hook_script(paths) -> str:
    regex = "|".join(p[2] for p in paths)
    return f"""#!/bin/sh
{HOOK_MARKER}: refuses commits that stage the swarm's own files.
# Installed by the swarm; it lives in .git/hooks and is never pushed.
blocked=$(git diff --cached --name-only --diff-filter=ACMR | grep -E '^({regex})')
if [ -n "$blocked" ]; then
  echo "Este commit incluye archivos del swarm, que nunca se publican:" >&2
  echo "$blocked" | sed 's/^/  /' >&2
  echo "Sacalos del commit con: git restore --staged <ruta>" >&2
  echo "(Gherkin y acceptance viven en .swarmforge/acceptance/, fuera de git.)" >&2
  exit 1
fi
exit 0
"""


def install_pre_commit_hook(working_dir: Path, paths=None) -> str:
    """Returns "installed", "current", "custom-hooks-path" (the project runs
    its hooks from elsewhere, e.g. husky) or "foreign-hook" (the project has
    its own pre-commit, which is never replaced)."""
    hooks_path = sh(["git", "-C", str(working_dir), "config", "--get", "core.hooksPath"]).stdout.strip()
    if hooks_path:
        return "custom-hooks-path"
    paths = guarded_paths(working_dir) if paths is None else paths
    hook = _git_path(working_dir, "hooks/pre-commit")
    script = hook_script(paths)
    if hook.exists():
        current = hook.read_text(encoding="utf-8", errors="replace")
        if HOOK_MARKER not in current:
            return "foreign-hook"
        if current == script:
            return "current"
    hook.parent.mkdir(parents=True, exist_ok=True)
    hook.write_text(script, encoding="utf-8")
    hook.chmod(0o755)
    return "installed"


def protect(working_dir: Path):
    """Excludes plus hook: what every swarm start does."""
    paths = guarded_paths(working_dir)
    ensure_excludes(working_dir, paths)
    return install_pre_commit_hook(working_dir, paths)


def swarm_paths_in(paths_changed, working_dir: Path):
    """The changed paths (repo-relative, as git prints them) that belong to
    the swarm; used to refuse publishing such a commit."""
    regex = re.compile("^(" + "|".join(p[2] for p in guarded_paths(working_dir)) + ")")
    return [p for p in paths_changed if regex.match(p)]


def main(argv):
    if len(argv) != 1:
        print("usage: python -m swarm_python.git_guard <project-dir>", file=sys.stderr)
        return 2
    working_dir = Path(argv[0]).resolve()
    if not sh(["git", "-C", str(working_dir), "rev-parse", "--git-dir"]).returncode == 0:
        return 0  # not a repository yet: swarm start creates and protects it
    status = protect(working_dir)
    removed = clean_gitignore(working_dir)
    if removed:
        print("Saqué del .gitignore las rutas del swarm ("
              + ", ".join(removed) + "); ahora están en .git/info/exclude, que no se publica. "
              "Commiteá ese cambio del .gitignore.")
    if status == "foreign-hook":
        print("El proyecto ya tiene un hook pre-commit propio: no lo toqué. "
              "El swarm igual se niega a abrir PRs con archivos suyos.")
    elif status == "custom-hooks-path":
        print("El proyecto usa core.hooksPath (por ejemplo husky): no instalé el hook pre-commit. "
              "El swarm igual se niega a abrir PRs con archivos suyos.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
