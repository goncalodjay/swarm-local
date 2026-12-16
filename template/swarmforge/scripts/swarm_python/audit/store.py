import hashlib
import json
import os
import secrets
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from . import events

SCHEMA_STATEMENTS = (
    """
    CREATE TABLE IF NOT EXISTS blobs (
        sha256 TEXT PRIMARY KEY,
        content TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS turns (
        id TEXT PRIMARY KEY,
        dedupe_key TEXT NOT NULL UNIQUE,
        role TEXT NOT NULL,
        agent TEXT NOT NULL,
        provider TEXT NOT NULL,
        model TEXT NOT NULL,
        session_id TEXT NOT NULL,
        turn_id TEXT NOT NULL,
        status TEXT NOT NULL,
        started_at TEXT NOT NULL,
        finished_at TEXT NOT NULL,
        duration_ms INTEGER NOT NULL,
        cwd TEXT NOT NULL,
        system_prompt_sha TEXT,
        user_input_sha TEXT,
        output_sha TEXT,
        input_tokens INTEGER,
        cache_read_tokens INTEGER,
        cache_write_tokens INTEGER,
        thinking_tokens INTEGER,
        output_tokens INTEGER,
        cost_usd REAL,
        cost_source TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS tools (
        turn_id TEXT NOT NULL REFERENCES turns(id) ON DELETE CASCADE,
        seq INTEGER NOT NULL,
        call_id TEXT NOT NULL,
        name TEXT NOT NULL,
        state TEXT NOT NULL,
        input_sha TEXT,
        output_sha TEXT,
        duration_ms INTEGER,
        PRIMARY KEY (turn_id, seq)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS subagents (
        turn_id TEXT NOT NULL REFERENCES turns(id) ON DELETE CASCADE,
        seq INTEGER NOT NULL,
        call_id TEXT NOT NULL,
        name TEXT NOT NULL,
        description TEXT NOT NULL,
        provider TEXT NOT NULL,
        model TEXT NOT NULL,
        status TEXT NOT NULL,
        prompt_sha TEXT,
        response_sha TEXT,
        input_tokens INTEGER,
        cache_read_tokens INTEGER,
        cache_write_tokens INTEGER,
        thinking_tokens INTEGER,
        output_tokens INTEGER,
        cost_usd REAL,
        cost_source TEXT NOT NULL,
        duration_ms INTEGER,
        PRIMARY KEY (turn_id, seq)
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_turns_started ON turns(started_at DESC, id DESC)",
    "CREATE INDEX IF NOT EXISTS idx_turns_role_started ON turns(role, started_at DESC, id DESC)",
)


def audit_dir(state_dir):
    return Path(state_dir) / "audit"


def log_error(state_dir, message):
    try:
        directory = audit_dir(state_dir)
        directory.mkdir(parents=True, exist_ok=True)
        with (directory / "audit.log").open("a", encoding="utf-8") as handle:
            handle.write(f"{events.now_utc_ms()} {message}\n")
    except OSError:
        pass


def _connect(state_dir):
    directory = audit_dir(state_dir)
    directory.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(directory / "audit.db"), timeout=5.0, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.execute("PRAGMA busy_timeout=5000")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("BEGIN")
    try:
        for statement in SCHEMA_STATEMENTS:
            conn.execute(statement)
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        conn.close()
        raise
    conn.execute("PRAGMA user_version = 1")
    return conn


def _put_blob(conn, text):
    if text is None:
        return None
    sha = hashlib.sha256(text.encode("utf-8")).hexdigest()
    conn.execute("INSERT OR IGNORE INTO blobs(sha256, content) VALUES (?, ?)", (sha, text))
    return sha


def _unique_id(conn, digest, dedupe_key):
    for length in range(8, 65, 4):
        candidate = digest[:length]
        row = conn.execute("SELECT dedupe_key FROM turns WHERE id = ?", (candidate,)).fetchone()
        if row is None or row["dedupe_key"] == dedupe_key:
            return candidate
    return digest[:64]


def _insert_normalized(conn, state_dir, event):
    from . import pricing

    dedupe_key = f"{event['agent']}:{event['session_id']}:{event['turn_id']}"
    existing = conn.execute("SELECT id FROM turns WHERE dedupe_key = ?", (dedupe_key,)).fetchone()
    if existing is not None:
        return existing["id"]

    digest = hashlib.sha256(dedupe_key.encode("utf-8")).hexdigest()
    turn_id = _unique_id(conn, digest, dedupe_key)
    system_sha = _put_blob(conn, event["system_prompt"])
    user_sha = _put_blob(conn, event["user_input"])
    output_sha = _put_blob(conn, event["output"])
    usage = event["usage"]
    cost_usd, cost_source = pricing.resolve_cost(
        state_dir, event["model"], usage, event["reported_cost"]
    )
    conn.execute(
        "INSERT INTO turns ("
        "id, dedupe_key, role, agent, provider, model, session_id, turn_id, status, "
        "started_at, finished_at, duration_ms, cwd, system_prompt_sha, user_input_sha, "
        "output_sha, input_tokens, cache_read_tokens, cache_write_tokens, thinking_tokens, "
        "output_tokens, cost_usd, cost_source"
        ") VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            turn_id,
            dedupe_key,
            event["role"],
            event["agent"],
            event["provider"],
            event["model"],
            event["session_id"],
            event["turn_id"],
            event["status"],
            event["started_at"],
            event["finished_at"],
            event["duration_ms"],
            event["cwd"],
            system_sha,
            user_sha,
            output_sha,
            usage["input"],
            usage["cache_read"],
            usage["cache_write"],
            usage["thinking"],
            usage["output"],
            cost_usd,
            cost_source,
        ),
    )
    for seq, tool in enumerate(event["tools"]):
        conn.execute(
            "INSERT INTO tools (turn_id, seq, call_id, name, state, input_sha, output_sha, duration_ms) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                turn_id,
                seq,
                tool["call_id"],
                tool["name"],
                tool["state"],
                _put_blob(conn, tool["input"]),
                _put_blob(conn, tool["output"]),
                tool["duration_ms"],
            ),
        )
    for seq, sub in enumerate(event["sub_agents"]):
        sub_usage = sub["usage"]
        sub_cost, sub_cost_source = pricing.resolve_cost(
            state_dir, sub["model"], sub_usage, sub["reported_cost"]
        )
        conn.execute(
            "INSERT INTO subagents ("
            "turn_id, seq, call_id, name, description, provider, model, status, "
            "prompt_sha, response_sha, input_tokens, cache_read_tokens, cache_write_tokens, "
            "thinking_tokens, output_tokens, cost_usd, cost_source, duration_ms"
            ") VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                turn_id,
                seq,
                sub["call_id"],
                sub["name"],
                sub["description"],
                sub["provider"],
                sub["model"],
                sub["status"],
                _put_blob(conn, sub["prompt"]),
                _put_blob(conn, sub["response"]),
                sub_usage["input"],
                sub_usage["cache_read"],
                sub_usage["cache_write"],
                sub_usage["thinking"],
                sub_usage["output"],
                sub_cost,
                sub_cost_source,
                sub["duration_ms"],
            ),
        )
    return turn_id


def record_event(state_dir, event_dict):
    event = events.normalize_event(event_dict)
    conn = _connect(state_dir)
    try:
        conn.execute("BEGIN IMMEDIATE")
        try:
            turn_id = _insert_normalized(conn, state_dir, event)
            conn.execute("COMMIT")
            return turn_id
        except Exception:
            try:
                conn.execute("ROLLBACK")
            except Exception:
                pass
            raise
    finally:
        conn.close()


def spool_pending(state_dir, raw_text):
    directory = audit_dir(state_dir)
    pending = directory / "pending"
    pending.mkdir(parents=True, exist_ok=True)
    now = datetime.now(timezone.utc)
    stamp = f"{now:%Y%m%dT%H%M%S}{now.microsecond // 1000:03d}Z"
    name = f"{stamp}-{os.getpid()}-{secrets.token_hex(4)}.json"
    target = pending / name
    tmp = pending / f".{name}.tmp"
    try:
        tmp.write_text(raw_text, encoding="utf-8")
        os.replace(tmp, target)
    except Exception:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise
    return target


def _mark_bad(path):
    try:
        os.replace(path, path.with_name(path.name + ".bad"))
    except OSError as exc:
        log_error(path.parent.parent.parent, f"pending rename failed {path.name}: {exc}")


def drain_pending(state_dir):
    pending = audit_dir(state_dir) / "pending"
    if not pending.is_dir():
        return 0
    try:
        files = sorted(
            (p for p in pending.iterdir() if p.is_file() and p.name.endswith(".json")),
            key=lambda p: p.name,
        )
    except OSError as exc:
        log_error(state_dir, f"pending listing failed: {exc}")
        return 0
    if not files:
        return 0
    try:
        conn = _connect(state_dir)
    except Exception as exc:
        log_error(state_dir, f"drain cannot open audit db: {exc}")
        return 0
    count = 0
    try:
        for path in files:
            try:
                raw = path.read_text(encoding="utf-8")
            except UnicodeError as exc:
                log_error(state_dir, f"pending invalid {path.name}: {exc}")
                _mark_bad(path)
                continue
            except OSError as exc:
                log_error(state_dir, f"pending read failed {path.name}: {exc}")
                break
            try:
                event = events.normalize_event(json.loads(raw))
            except ValueError as exc:
                log_error(state_dir, f"pending invalid {path.name}: {exc}")
                _mark_bad(path)
                continue
            try:
                conn.execute("BEGIN IMMEDIATE")
                try:
                    _insert_normalized(conn, state_dir, event)
                    conn.execute("COMMIT")
                except Exception:
                    try:
                        conn.execute("ROLLBACK")
                    except Exception:
                        pass
                    raise
            except Exception as exc:
                log_error(state_dir, f"pending storage failed {path.name}: {exc}")
                break
            count += 1
            try:
                path.unlink()
            except OSError as exc:
                log_error(state_dir, f"pending delete failed {path.name}: {exc}")
    finally:
        conn.close()
    return count
