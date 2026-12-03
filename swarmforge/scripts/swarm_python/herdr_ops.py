import json
import subprocess
import time
import zlib
from pathlib import Path


def session_name(working_dir: Path) -> str:
    crc = zlib.crc32(str(working_dir).encode("utf-8"))
    return f"swarmforge-{crc:08x}"


def _run(session, *args):
    return subprocess.run(
        ["herdr", "--session", session, *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )


def _run_json(session, *args):
    result = _run(session, *args)
    # stdout is None when the reader thread died; treat it as no output.
    stdout = result.stdout or ""
    if not stdout.strip():
        return None, result
    try:
        return json.loads(stdout), result
    except json.JSONDecodeError:
        return None, result


def is_session_running(session) -> bool:
    return _run(session, "workspace", "list").returncode == 0


def ensure_session_server(session, timeout_s=10):
    """Start the headless server for a named herdr session if it is not
    already running, then wait for it to answer. herdr's named sessions do
    not lazily start on first command (unlike tmux -S <socket>); the server
    must be launched explicitly before any workspace/pane call will work.
    """
    if is_session_running(session):
        return
    subprocess.Popen(
        ["herdr", "--session", session, "server"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if is_session_running(session):
            return
        time.sleep(0.2)
    raise RuntimeError(f"herdr session '{session}' did not become ready in time")


def workspace_create(session, cwd, label):
    payload, result = _run_json(
        session, "workspace", "create", "--cwd", str(cwd), "--label", label, "--no-focus",
    )
    if not payload or "result" not in payload:
        raise RuntimeError(
            f"herdr workspace create failed for '{label}': "
            f"{result.stdout.strip()} {result.stderr.strip()}"
        )
    r = payload["result"]
    return r["workspace"]["workspace_id"], r["root_pane"]["pane_id"]


def workspace_list(session):
    payload, _ = _run_json(session, "workspace", "list")
    if not payload or "result" not in payload:
        return []
    return payload["result"].get("workspaces", [])


def workspace_exists(session, workspace_id) -> bool:
    return _run(session, "workspace", "get", workspace_id).returncode == 0


def workspace_close(session, workspace_id):
    _run(session, "workspace", "close", workspace_id)


def pane_run(session, pane_id, command):
    _run(session, "pane", "run", pane_id, command)


def pane_statuses(session) -> dict:
    """Map pane_id -> herdr's detected agent_status (idle, working, blocked,
    done, unknown) for every pane in the session."""
    payload, _ = _run_json(session, "pane", "list")
    if not payload or "result" not in payload:
        return {}
    return {
        p["pane_id"]: p.get("agent_status", "unknown")
        for p in payload["result"].get("panes", [])
    }


def pane_foreground(session, pane_id):
    """Return (foreground_process_group_id, shell_pid) for a pane, or
    (None, None) when herdr cannot report it. The two are equal when the
    pane is back at its own shell prompt, i.e. nothing is running in it."""
    payload, _ = _run_json(session, "pane", "process-info", "--pane", pane_id)
    try:
        info = payload["result"]["process_info"]
        return info["foreground_process_group_id"], info["shell_pid"]
    except (TypeError, KeyError):
        return None, None


def pane_read(session, pane_id, lines=200):
    """The pane's recent output as plain text ('' when herdr cannot say)."""
    result = _run(session, "pane", "read", pane_id, "--source", "recent-unwrapped",
                  "--lines", str(lines), "--format", "text")
    return result.stdout if result.returncode == 0 else ""


def pane_send_keys(session, pane_id, *keys):
    _run(session, "pane", "send-keys", pane_id, *keys)


# --- agent integrations ---------------------------------------------------------
#
# Without its integration herdr guesses an agent's state from the screen, and
# guesses wrong often enough that a role waiting for a permission never shows
# as blocked (no icon, no sound) or never shows as idle (never parked). The
# integration makes the agent report its state through hooks, so the swarm
# installs it for every configured agent herdr supports. kiro-cli has none:
# its state stays screen-detected.
HERDR_INTEGRATIONS = {
    "claude": "claude", "codex": "codex", "copilot": "copilot", "grok": "grok",
    "hermes": "hermes", "opencode": "opencode", "pi": "pi",
}


def parse_integration_status(text):
    """{target: status} from `herdr integration status` lines such as
    `opencode: not installed (/path)` or `claude: current (v11) (/path)`."""
    status = {}
    for line in text.splitlines():
        name, sep, rest = line.partition(":")
        if not sep:
            continue
        name = name.split(" (")[0].strip()
        status[name] = rest.strip().split(" (")[0].strip()
    return status


def ensure_herdr_integrations(agents, run=subprocess.run):
    """Install (or update) herdr's integration for each configured agent that
    has one. Returns [(agent, outcome)] for the ones it acted on; never
    raises, since a missing integration only degrades status detection."""
    targets = sorted({HERDR_INTEGRATIONS[a] for a in agents if a in HERDR_INTEGRATIONS})
    if not targets:
        return []
    try:
        listed = run(["herdr", "integration", "status"], capture_output=True, text=True,
                     encoding="utf-8", errors="replace", timeout=15)
    except (OSError, subprocess.SubprocessError):
        return []
    status = parse_integration_status(listed.stdout or "")
    done = []
    for target in targets:
        if status.get(target, "").startswith("current"):
            continue
        try:
            result = run(["herdr", "integration", "install", target], capture_output=True, text=True,
                         encoding="utf-8", errors="replace", timeout=30)
            done.append((target, "installed" if result.returncode == 0
                         else f"failed: {(result.stderr or result.stdout).strip()[:200]}"))
        except (OSError, subprocess.SubprocessError) as e:
            done.append((target, f"failed: {e}"))
    return done
