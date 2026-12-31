"""How each backend starts a named session and resumes it later.

A session belongs to one role working on one feature. The scheduler resumes
it while the feature bounces between roles (coder <-> reviewer loops) and
starts a new one when a different feature arrives.

Backends whose resume path is known pick the session identity up front, so
nothing has to be scraped from their output afterwards:
  claude   --session-id <uuid> to create, --resume <uuid> to continue
  pi       --session-id <id> creates it if missing and continues it after
  hermes   owns the session identity: a fresh launch creates it with the
           run's route and a resume continues the worktree's own session
           (`--in` scopes hermes' lookup to that worktree)
  kiro-cli owns the session identity too (it rejects a caller-chosen id).
           The scheduler records the id kiro created for a fresh launch
           (find_kiro_session, by worktree and launch time) in the role state;
           only that stored id is ever resumed, with `chat --resume-id`,
           re-applying the configured extra args (kiro does not persist model
           or trust in the session). With no stored id the launch is fresh.
  opencode owns the session identity as well: the scheduler records the id
           opencode created for a fresh launch (find_opencode_session, by
           worktree and launch time) and a later launch for the same feature
           continues it with `--session <id>`, so the constitution and role
           prompt are not read (and paid for) again.
  codex    owns the session identity too: the scheduler records the id of
           the session file codex wrote for a fresh launch
           (find_codex_session, by worktree and launch time) and a later
           launch continues it with `codex resume <id>`.

Every other backend is launched fresh each time, as before.
"""

import json
import os
import shutil
import subprocess
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

RESUMABLE_AGENTS = {"claude", "codex", "pi", "hermes", "kiro-cli", "opencode"}
# Backends that name their own session: the id is looked up after a fresh launch.
SELF_NAMED_AGENTS = {"codex", "kiro-cli", "opencode"}

RESUME_PROMPT = (
    "You have new handoff mail. Run ready_for_next and follow its output."
)


@dataclass(frozen=True)
class SessionPlan:
    session_id: str
    resume: bool
    plan_id: str = ""
    task: str = ""


def supports_resume(agent: str) -> bool:
    return agent in RESUMABLE_AGENTS


def new_session_id(agent: str, role: str, task: str) -> str:
    if agent in SELF_NAMED_AGENTS:
        return ""  # the agent names its own session; the scheduler records it later
    if agent == "hermes":
        # Hermes picks the session itself (the worktree's latest), so this id
        # is only a marker in the swarm state: it tells a fresh launch from a
        # resume of the same feature. Keep it readable for the state file.
        slug = task or "start"
        return f"swarmforge-{role}-{slug}-{uuid.uuid4().hex[:8]}"
    return str(uuid.uuid4())


def backend_fingerprint(agent: str, extra_args: str | None) -> str:
    """Identity of the backend a session was created with (agent + its CLI
    arguments: model, provider, effort...). A session is only resumed with the
    same backend: after `swarm-kura change` swaps the agent or model of a
    role, the old id belongs to another CLI (or, for hermes, to a frozen
    route), so the next launch must start fresh with the full prompt."""
    return " ".join([agent, *(extra_args or "").split()])


def lane_backend_fingerprint(backend: str, plan_id: str) -> str:
    """Scope persisted backend identity to the plan without changing the displayed task."""
    return json.dumps([backend, plan_id], separators=(",", ":"))


def claude_session_saved(session_id: str, config_dir: Path | None = None) -> bool:
    """Whether claude kept a conversation under this id. Claude only writes
    `<config>/projects/<cwd slug>/<id>.jsonl` once the conversation starts, so
    an agent closed at its trust dialog or before its first message leaves an
    id that `--resume` rejects ("No conversation found") with exit code 1.
    True when it cannot tell, so an unknown layout never drops a session."""
    base = config_dir or Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")
    projects = base / "projects"
    try:
        if not projects.is_dir():
            return True
        return any(projects.glob(f"*/{session_id}.jsonl"))
    except (OSError, ValueError):
        return True


def plan_session(agent: str, role: str, task: str, role_state: dict,
                 backend: str | None = None) -> SessionPlan | None:
    """Decide whether the next launch of a role resumes its session for this
    feature or starts a new one. Returns None for backends without resume
    support, which always start fresh."""
    if not supports_resume(agent):
        return None
    recorded = role_state.get("backend") or ""
    if backend is not None and recorded and recorded != backend:
        return SessionPlan(new_session_id(agent, role, task), resume=False)
    # For codex, kiro-cli and opencode session_id is only ever a real, recorded id
    # (or ""), so the check below never resumes anything it did not create.
    if role_state.get("session_id") and role_state.get("task") == task:
        return SessionPlan(role_state["session_id"], resume=True)
    return SessionPlan(new_session_id(agent, role, task), resume=False)


KIRO_LIST_TIMEOUT_S = 5
# kiro stamps a session a moment before the scheduler's launch clock is read
# on some hosts; tolerate that much skew when matching against launch time.
KIRO_CLOCK_SKEW_S = 2


def _parse_time(value) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def find_kiro_session(cwd: Path, since_epoch: float, binary: str | None = None) -> tuple[str | None, str]:
    """The kiro-cli session a fresh launch created in `cwd`: the newest one
    saved there that was updated at or after `since_epoch` (the launch time).
    Returns (session_id, "") or (None, reason). Timestamps are compared as
    datetimes, never as strings; a session older than the launch belongs to an
    earlier run (maybe another feature) and is never returned."""
    binary = binary or shutil.which("kiro-cli") or "kiro-cli"
    try:
        out = subprocess.run(
            [binary, "chat", "--list-sessions", "--format", "json"],
            cwd=str(cwd), capture_output=True, text=True, encoding="utf-8",
            errors="replace", timeout=KIRO_LIST_TIMEOUT_S, check=True,
        ).stdout
        envelopes = json.loads(out)
    except (OSError, subprocess.SubprocessError, ValueError) as e:
        return None, f"lookup failed: {type(e).__name__}: {e}"
    floor = datetime.fromtimestamp(since_epoch, tz=timezone.utc) - timedelta(seconds=KIRO_CLOCK_SKEW_S)
    candidates = []
    for env in envelopes if isinstance(envelopes, list) else []:
        for s in env.get("sessions", []) if isinstance(env, dict) else []:
            if not isinstance(s, dict) or not s.get("sessionId"):
                continue
            stamp = _parse_time(s.get("updatedAt"))
            if stamp is not None and stamp >= floor:
                candidates.append((stamp, s["sessionId"]))
    if not candidates:
        return None, "no session saved at or after the launch time"
    return max(candidates)[1], ""


OPENCODE_LIST_TIMEOUT_S = 8
OPENCODE_LIST_COUNT = 30


def find_opencode_session(cwd: Path, since_epoch: float, binary: str | None = None) -> tuple[str | None, str]:
    """The opencode session a fresh launch created in `cwd`: the newest one
    whose directory is `cwd` and that was created at or after `since_epoch`
    (the launch time). Returns (session_id, "") or (None, reason). A session
    from before the launch belongs to an earlier run and is never returned."""
    binary = binary or shutil.which("opencode") or "opencode"
    try:
        out = subprocess.run(
            [binary, "session", "list", "--format", "json", "-n", str(OPENCODE_LIST_COUNT)],
            cwd=str(cwd), capture_output=True, text=True, encoding="utf-8",
            errors="replace", timeout=OPENCODE_LIST_TIMEOUT_S, check=True,
        ).stdout
        sessions = json.loads(out)
    except (OSError, subprocess.SubprocessError, ValueError) as e:
        return None, f"lookup failed: {type(e).__name__}: {e}"
    try:
        want = Path(cwd).resolve()
    except OSError:
        want = Path(cwd)
    floor_ms = (since_epoch - KIRO_CLOCK_SKEW_S) * 1000
    candidates = []
    for s in sessions if isinstance(sessions, list) else []:
        if not isinstance(s, dict) or not s.get("id") or not s.get("directory"):
            continue
        created = s.get("created")
        if not isinstance(created, (int, float)) or created < floor_ms:
            continue
        try:
            same = Path(s["directory"]).resolve() == want
        except OSError:
            same = False
        if same:
            candidates.append((created, s["id"]))
    if not candidates:
        return None, "no session created in this worktree at or after the launch time"
    return max(candidates)[1], ""


def find_codex_session(cwd: Path, since_epoch: float, home: Path | None = None) -> tuple[str | None, str]:
    """The codex session a fresh launch created in `cwd`: the first one started
    there at or after `since_epoch` (the launch time). Returns (session_id, "")
    or (None, reason). Codex has no command that lists sessions, so this reads
    the first line (`session_meta`) of its session files. Subagents write their
    own files in the same worktree and are never returned."""
    home = home or Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")
    try:
        want = Path(cwd).resolve()
    except OSError:
        want = Path(cwd)
    floor_epoch = since_epoch - KIRO_CLOCK_SKEW_S
    floor = datetime.fromtimestamp(floor_epoch, tz=timezone.utc)
    candidates = []
    try:
        for path in (home / "sessions").glob("*/*/*/rollout-*.jsonl"):
            try:
                if path.stat().st_mtime < floor_epoch:
                    continue
                with path.open(encoding="utf-8", errors="replace") as handle:
                    meta = json.loads(handle.readline()).get("payload")
                if not isinstance(meta, dict) or not meta.get("id") or not meta.get("cwd"):
                    continue
                if isinstance(meta.get("source"), dict) or meta.get("thread_source") == "subagent":
                    continue
                started = _parse_time(meta.get("timestamp"))
                if started is not None and started >= floor and Path(meta["cwd"]).resolve() == want:
                    candidates.append((started, meta["id"]))
            except (OSError, ValueError, AttributeError, TypeError):
                continue
    except OSError as e:
        return None, f"lookup failed: {type(e).__name__}: {e}"
    if not candidates:
        return None, "no session started in this worktree at or after the launch time"
    return min(candidates)[1], ""
