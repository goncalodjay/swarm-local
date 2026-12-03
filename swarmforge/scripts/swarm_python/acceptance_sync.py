"""Carry a role's local acceptance suite along with its handoffs.

The Gherkin features and the acceptance pipeline (step handlers, runtime,
generated tests) belong to the swarm, not to the project, so they live in
`<worktree>/.swarmforge/acceptance/`, which git never sees. Being untracked,
they do not travel with merges: when a role hands work to another, the
swarm copies the sender's suite over the recipient's so both test the same
thing. Paths inside the suite stay relative to the worktree
(`../../src/...`), so each copy runs against its own worktree's code.
"""
import os
import shutil
import uuid
from pathlib import Path

ACCEPTANCE_DIR = Path(".swarmforge") / "acceptance"


def acceptance_dir(worktree) -> Path:
    return Path(worktree) / ACCEPTANCE_DIR


def sync_acceptance(src_worktree, dst_worktree) -> bool:
    """Replace the recipient's suite with the sender's. Returns True when
    something was copied. The copy is staged next to the target and swapped
    in, so a reader never sees half a suite."""
    src, dst = acceptance_dir(src_worktree), acceptance_dir(dst_worktree)
    if not src.is_dir():
        return False
    if os.path.normcase(os.path.realpath(src)) == os.path.normcase(os.path.realpath(dst)):
        return False
    dst.parent.mkdir(parents=True, exist_ok=True)
    staged = dst.with_name(f".acceptance-{uuid.uuid4().hex[:8]}")
    shutil.copytree(src, staged, symlinks=True,
                    ignore=shutil.ignore_patterns("node_modules", "__pycache__", ".venv"))
    old = None
    if dst.exists():
        old = dst.with_name(f".acceptance-old-{uuid.uuid4().hex[:8]}")
        dst.rename(old)
    staged.rename(dst)
    if old is not None:
        shutil.rmtree(old, ignore_errors=True)
    return True
