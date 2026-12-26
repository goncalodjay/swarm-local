#!/usr/bin/env python3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

import os
import signal
import threading
import time
import traceback
from dataclasses import replace

from swarm_python import agent_state, history
from swarm_python import plan as planlib
from swarm_python.acceptance_sync import sync_acceptance
from swarm_python.config import claude_config_dir, parse_config
from swarm_python.handoff.timefmt import now_iso
from swarm_python.herdr_ops import pane_run
from swarm_python.launch import start_role
from swarm_python.paths import build_context
from swarm_python.plan_flow import DAEMON_TIMEOUTS, PlanFlow
from swarm_python.scheduler import WAKE_MESSAGE, HerdrPanes, Scheduler
from swarm_python.sessions import claude_session_saved

SCRIPTS_DIR = Path(__file__).resolve().parent.parent.parent

POLL_MS = 1000
# A sender moves its feature to `review` just before its handoff reaches the
# outbox: a group is released only once no member has been coding this long.
GROUP_SETTLE_S = 2
_quiet_since = {}  # (state_dir, group) -> when no member was first seen coding

_stopping = threading.Event()


def log(log_file, daemon_dir, *parts):
    daemon_dir.mkdir(parents=True, exist_ok=True)
    line = f"{now_iso()} {' '.join(str(p) for p in parts)}\n"
    with log_file.open("a", encoding="utf-8") as f:
        f.write(line)


# A persistent error repeats every poll (1s). Log the first occurrence with its
# traceback, then only every REPEAT_LOG_EVERY-th consecutive repeat, with a count.
REPEAT_LOG_EVERY = 60


class ErrorThrottle:
    """Rate-limits identical consecutive errors per label."""

    def __init__(self, every=REPEAT_LOG_EVERY):
        self.every = every
        self._seen = {}  # label -> [signature, consecutive count]

    @staticmethod
    def _signature(exc):
        """Exception type plus where it was raised, so a message that varies
        (ids, paths, counters) still coalesces. Without a traceback: type and message."""
        tb = exc.__traceback__
        if tb is None:
            return f"{type(exc).__name__}:{exc}"
        while tb.tb_next is not None:
            tb = tb.tb_next
        return f"{type(exc).__name__}@{tb.tb_frame.f_code.co_filename}:{tb.tb_lineno}"

    def register(self, label, exc):
        """Count one occurrence; returns (should_log, count)."""
        signature = self._signature(exc)
        entry = self._seen.get(label)
        if entry is None or entry[0] != signature:
            self._seen[label] = [signature, 1]
            return True, 1
        entry[1] += 1
        return entry[1] % self.every == 0, entry[1]

    def clear(self, label):
        self._seen.pop(label, None)


ERRORS = ErrorThrottle()


def log_error(log_file, daemon_dir, label, exc):
    """Log an exception (with traceback) unless it is a throttled repeat."""
    should_log, count = ERRORS.register(label, exc)
    if not should_log:
        return
    if count == 1:
        trace = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))
        log(log_file, daemon_dir, label, repr(exc), "\n" + trace.rstrip())
    else:
        log(log_file, daemon_dir, label, repr(exc), f"(repeated {count} times)")


def load_roles(roles_file):
    if not roles_file.exists():
        return {}
    out = {}
    for line in roles_file.read_text(encoding="utf-8").splitlines():
        if not line:
            continue
        fields = line.split("\t")
        if not fields or not fields[0]:
            continue
        receive_mode = fields[6] if len(fields) > 6 and fields[6] else "task"
        out[fields[0]] = {
            "role": fields[0],
            "worktree-name": fields[1] if len(fields) > 1 else "",
            "worktree-path": fields[2] if len(fields) > 2 else "",
            "session": fields[3] if len(fields) > 3 else "",
            "display": fields[4] if len(fields) > 4 else "",
            "agent": fields[5] if len(fields) > 5 else "",
            "receive-mode": receive_mode,
            "pane-id": fields[7] if len(fields) > 7 else "",
        }
    return out


def parse_message(path):
    content = path.read_text(encoding="utf-8")
    parts = content.split("\n\n", 1)
    header_text = parts[0]
    body = parts[1] if len(parts) == 2 else ""
    headers = {}
    for line in header_text.splitlines():
        if ": " in line:
            k, v = line.split(": ", 1)
            if k:
                headers[k] = v
    return {"headers": headers, "body": body, "content": content}


def render_message(headers, body):
    preferred = [
        "id", "from", "to", "recipient", "priority", "type", "role", "commit",
        "message", "created_at", "enqueued_at", "dequeued_at", "completed_at",
    ]
    remaining = sorted(k for k in headers if k not in preferred)
    ordered_keys = [k for k in preferred if headers.get(k)] + remaining
    lines = [f"{k}: {headers[k]}" for k in ordered_keys if headers.get(k)]
    return "\n".join(lines) + "\n\n" + body


def target_path(role_info, filename):
    return (
        Path(role_info["worktree-path"])
        / ".swarmforge" / "handoffs" / "inbox" / "new" / filename
    )


def notify(herdr_session, pane_id):
    if not pane_id:
        raise RuntimeError("recipient has no pane-id recorded in roles.tsv")
    pane_run(herdr_session, pane_id, WAKE_MESSAGE)


def move_with_collision(source, target_dir):
    target_dir.mkdir(parents=True, exist_ok=True)
    base = source.name
    target = target_dir / base
    if target.exists():
        target = target_dir / f"{now_iso()}_{base}"
    source.rename(target)


def fail_(path, reason, log_file, daemon_dir):
    failed_dir = path.parent.parent / "failed"
    log(log_file, daemon_dir, "failed", str(path), reason)
    error_path = path.parent / (path.name + ".error")
    error_path.write_text(reason + "\n", encoding="utf-8")
    move_with_collision(path, failed_dir)


def group_gate(state_dir, sender_role, headers):
    """("deliver" | "hold" | "drop", group) for an outbox handoff. The duo's
    specifier -> reviewer work of a feature group waits until no feature of the
    group is still being coded."""
    if (sender_role != "specifier" or headers.get("type") != "git_handoff"
            or headers.get("to") != "reviewer"):
        return "deliver", ""
    plan_dir = state_dir / "plan"
    try:
        plan = planlib.load(plan_dir)
    except (planlib.PlanError, OSError):
        return "deliver", ""
    feature = planlib.feature_by_id(plan, headers.get("task", ""))
    if feature is None:
        return "deliver", ""
    members = planlib.group_members(plan, feature)
    if len(members) < 2:
        return "deliver", ""
    group = planlib.group_of(feature)
    if feature.get("status") == "pending":
        return "drop", group
    if any(m.get("status") == "coding" for m in members):
        _quiet_since.pop((state_dir, group), None)
        return "hold", group
    now = time.monotonic()
    if now - _quiet_since.setdefault((state_dir, group), now) < GROUP_SETTLE_S:
        return "hold", group
    return "deliver", group


def releasable(state_dir, sender_role, paths):
    """[(path, gate action, group)] of a role's outbox, held ones left out."""
    out = []
    for path in paths:
        try:
            action, group = group_gate(state_dir, sender_role, parse_message(path)["headers"])
        except (OSError, ValueError):
            action, group = "deliver", ""
        if action != "hold":
            out.append((path, action, group))
    # The next round of the same group waits again.
    for _path, _action, group in out:
        _quiet_since.pop((state_dir, group), None)
    return out


def deliver(roles, herdr_session, sender_role, path, log_file, daemon_dir,
            is_running=lambda role: True, on_sent=lambda sender, task: None,
            after_deliver=lambda sender, headers, recipients, body: None,
            record=lambda sender, headers, recipients, body: None, group=""):
    """Move one outbox handoff into each recipient's inbox. Running
    recipients get a wake-up in their pane; parked ones are launched by the
    scheduler on its next tick, which finds the mail waiting."""
    filename = path.name
    message = parse_message(path)
    headers = message["headers"]
    to_str = headers.get("to")
    if not to_str:
        fail_(path, "missing to header", log_file, daemon_dir)
        return
    recipients = [r for r in to_str.split(",") if r]
    sender_info = roles.get(sender_role)
    for recipient in recipients:
        role_info = roles.get(recipient)
        if role_info is None:
            raise RuntimeError(f"unknown recipient {recipient}")
        # The local acceptance suite travels with the work, before the mail
        # lands, so the recipient never reads a handoff without it.
        if sender_info:
            try:
                sync_acceptance(sender_info["worktree-path"], role_info["worktree-path"])
            except OSError as e:
                log(log_file, daemon_dir, "acceptance-sync-error", recipient, repr(e))
        target = target_path(role_info, filename)
        target.parent.mkdir(parents=True, exist_ok=True)
        if not target.exists():
            delivered_headers = dict(headers)
            delivered_headers["recipient"] = recipient
            delivered_headers["enqueued_at"] = now_iso()
            if group:
                delivered_headers["group"] = group
            target.write_text(
                render_message(delivered_headers, message["body"]),
                encoding="utf-8",
            )
        if is_running(recipient):
            notify(herdr_session, role_info["pane-id"])
    on_sent(sender_role, headers.get("task", ""))
    if sender_info:
        sent_dir = (
            Path(sender_info["worktree-path"])
            / ".swarmforge" / "handoffs" / "sent"
        )
        move_with_collision(path, sent_dir)
    log(log_file, daemon_dir, "delivered", str(path))
    # The human-readable record must never undo a delivery either.
    try:
        record(sender_role, headers, recipients, message["body"])
    except Exception as e:
        log(log_file, daemon_dir, "history-error", str(path), repr(e))
    # Plan delivery (publish a finished feature as a PR) must never break or
    # undo a delivery that already succeeded.
    try:
        after_deliver(sender_role, headers, recipients, message["body"])
    except Exception as e:
        log(log_file, daemon_dir, "after-deliver-error", str(path), repr(e))


def outbox_files(role_info):
    outbox = (
        Path(role_info["worktree-path"])
        / ".swarmforge" / "handoffs" / "outbox"
    )
    if not outbox.exists():
        return []
    files = []
    for entry in sorted(outbox.iterdir(), key=lambda p: p.name):
        if entry.is_file() and entry.name.endswith(".handoff"):
            files.append(entry)
    return files


def should_stop(stop_file):
    return _stopping.is_set() or stop_file.exists()


def sleep_poll(ms, stop_file):
    remaining = ms
    while remaining > 0 and not should_stop(stop_file):
        step = min(remaining, 100)
        time.sleep(step / 1000)
        remaining -= step


def build_scheduler(project_root, log_file, daemon_dir):
    """Scheduler over the swarm's roles, with the pane ids ./swarm recorded
    in roles.tsv when it created each role's herdr workspace."""
    ctx = build_context(project_root, SCRIPTS_DIR)
    rows = parse_config(ctx)
    recorded = {}
    for line in ctx.roles_file.read_text(encoding="utf-8").splitlines():
        fields = line.split("\t")
        if len(fields) > 8:
            recorded[fields[0]] = (fields[7], fields[8])
    for row in rows:
        row.pane_id, row.workspace_id = recorded.get(row.role, ("", ""))
    ctx = replace(ctx, roles=tuple(rows))
    account_dir = claude_config_dir(ctx.config_file)
    return Scheduler(
        rows,
        HerdrPanes(ctx.herdr_session),
        launcher=lambda index, row, plan: start_role(ctx, index, row, plan),
        log=lambda *parts: log(log_file, daemon_dir, *parts),
        wake_dir=ctx.state_dir / "wake",
        last_dir=history.history_dir(ctx.state_dir) / "last",
        attached_file=ctx.state_dir / "attached",
        fresh_dir=ctx.state_dir / "fresh",
        log_dir=ctx.state_dir / "logs",
        claude_saved=lambda session_id: claude_session_saved(session_id, account_dir),
    )


def poll_once(state_dir, daemon_dir, stop_file, log_file, scheduler=None, plan_flow=None):
    if should_stop(stop_file):
        return
    roles_file = state_dir / "roles.tsv"
    session_file = state_dir / "herdr-session"
    roles = load_roles(roles_file)
    herdr_session = session_file.read_text(encoding="utf-8").strip()
    state = None
    delivery_hooks = {
        "record": lambda sender, headers, recipients, body:
            history.record(state_dir, sender, headers, recipients, body),
    }
    if scheduler is not None:
        state = agent_state.load(state_dir, [row.role for row in scheduler.rows])
        delivery_hooks.update({
            "is_running": lambda role: scheduler.is_running(state, role) and not scheduler.wants_fresh(role),
            "on_sent": lambda sender, task: scheduler.on_sent(state, sender, task),
        })
    if plan_flow is not None:
        delivery_hooks["after_deliver"] = (
            lambda sender, headers, recipients, body:
            plan_flow.on_delivered(roles, sender, headers, recipients, body)
        )
    for role, role_info in roles.items():
        if should_stop(stop_file):
            break
        ready = releasable(state_dir, role, outbox_files(role_info))
        for index, (path, action, group) in enumerate(ready):
            if should_stop(stop_file):
                break
            hooks = dict(delivery_hooks, group=group)
            # A group is woken for once, when its last handoff is in the inbox.
            if group and any(later[2] == group for later in ready[index + 1:]):
                hooks["is_running"] = lambda role: False
            try:
                if action == "drop":
                    fail_(path, "the feature was reopened before its group was delivered",
                          log_file, daemon_dir)
                    continue
                deliver(roles, herdr_session, role, path, log_file, daemon_dir, **hooks)
            except Exception as e:
                log(log_file, daemon_dir, "error", str(path), str(e))
                try:
                    fail_(path, str(e), log_file, daemon_dir)
                except Exception as nested:
                    log(
                        log_file,
                        daemon_dir,
                        "failed-to-archive",
                        str(path),
                        str(nested),
                    )
    if plan_flow is not None and not should_stop(stop_file):
        # Only queues a poll for the flow's worker (rate-limited, with backoff):
        # merge detection, worktree sync and next-feature dispatch happen there.
        # Failures are logged and never stop the daemon loop.
        try:
            plan_flow.poll_merges(roles)
            ERRORS.clear("plan-poll-error")
        except Exception as e:
            log_error(log_file, daemon_dir, "plan-poll-error", e)
    if scheduler is None or should_stop(stop_file):
        return
    try:
        scheduler.tick(state)
        ERRORS.clear("scheduler-error")
    except Exception as e:
        log_error(log_file, daemon_dir, "scheduler-error", e)
    agent_state.save(state_dir, state)


def main():
    args = sys.argv[1:]
    if not args:
        print("Usage: handoffd.py <project-root>", file=sys.stderr)
        sys.exit(1)
    project_root = Path(args[0]).resolve()
    state_dir = project_root / ".swarmforge"
    daemon_dir = state_dir / "daemon"
    pid_file = daemon_dir / "handoffd.pid"
    stop_file = daemon_dir / "stop"
    log_file = daemon_dir / "handoffd.log"

    signal.signal(signal.SIGTERM, lambda *_: _stopping.set())
    signal.signal(signal.SIGINT, lambda *_: _stopping.set())

    daemon_dir.mkdir(parents=True, exist_ok=True)
    stop_file.unlink(missing_ok=True)
    pid_file.write_text(f"{os.getpid()}\n", encoding="utf-8")

    log(log_file, daemon_dir, "started")
    scheduler = build_scheduler(project_root, log_file, daemon_dir)
    # Plan delivery runs on the flow's own worker thread with short git/gh
    # timeouts, so it can never stall handoff delivery or the scheduler tick.
    flow = PlanFlow(project_root, log=lambda *parts: log(log_file, daemon_dir, *parts),
                    synchronous=False, **DAEMON_TIMEOUTS)
    try:
        while not should_stop(stop_file):
            try:
                poll_once(state_dir, daemon_dir, stop_file, log_file, scheduler, flow)
                ERRORS.clear("poll-error")
            except Exception as e:  # the loop must outlive any single bad poll
                try:
                    log_error(log_file, daemon_dir, "poll-error", e)
                except Exception:
                    pass
            sleep_poll(POLL_MS, stop_file)
    finally:
        flow.close()
        pid_file.unlink(missing_ok=True)
        log(log_file, daemon_dir, "stopped")


if __name__ == "__main__":
    main()
