import hashlib
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / "template" / "swarmforge" / "scripts"
ENTRYPOINT = SCRIPTS / "swarm_python" / "entrypoints" / "swarm_audit.py"
sys.path.insert(0, str(SCRIPTS))

from swarm_python.audit import events, store  # noqa: E402


def make_event(**overrides):
    event = {
        "event": "turn.completed",
        "version": 1,
        "role": "coder",
        "agent": "opencode",
        "provider": "anthropic",
        "model": "claude-sonnet-5-5",
        "sessionId": "ses_1",
        "turnId": "msg_1",
        "status": "success",
        "startedAt": "2026-12-15T22:00:00.000Z",
        "finishedAt": "2026-12-15T22:00:05.250Z",
        "durationMs": 5250,
        "cwd": "/work",
        "systemPrompt": "system",
        "userInput": "hello",
        "output": "done",
        "usage": {
            "input": 100,
            "cacheRead": 30,
            "cacheWrite": 0,
            "thinking": 20,
            "output": 50,
        },
        "tools": [],
        "subAgents": [],
    }
    event.update(overrides)
    return event


def open_db(state_dir):
    conn = sqlite3.connect(Path(state_dir) / "audit" / "audit.db")
    conn.row_factory = sqlite3.Row
    return conn


class EventsTests(unittest.TestCase):
    def test_normalizes_defaults_and_timestamps(self):
        event = events.normalize_event(make_event(
            role=None,
            status=None,
            startedAt="2026-12-15T22:00:00-03:00",
            finishedAt="2026-12-15T22:00:00.5Z",
            durationMs=None,
            tools=None,
            subAgents=None,
        ))
        self.assertEqual(event["role"], "unknown")
        self.assertEqual(event["status"], "success")
        self.assertEqual(event["started_at"], "2026-12-16T01:00:00.000Z")
        self.assertEqual(event["finished_at"], "2026-12-15T22:00:00.500Z")
        self.assertEqual(event["duration_ms"], 0)
        self.assertEqual(event["tools"], [])
        self.assertEqual(event["sub_agents"], [])

    def test_empty_strings_are_kept_and_missing_texts_are_none(self):
        event = events.normalize_event(make_event(systemPrompt="", userInput=None, output=""))
        raw = make_event()
        del raw["systemPrompt"]
        del raw["userInput"]
        del raw["output"]
        missing = events.normalize_event(raw)
        self.assertEqual(event["system_prompt"], "")
        self.assertIsNone(event["user_input"])
        self.assertEqual(event["output"], "")
        self.assertIsNone(missing["system_prompt"])
        self.assertIsNone(missing["user_input"])
        self.assertIsNone(missing["output"])

    def test_rejects_invalid_events(self):
        invalid = [
            make_event(event="other"),
            make_event(version=2),
            make_event(agent=""),
            make_event(provider=""),
            make_event(model=""),
            make_event(sessionId=""),
            make_event(turnId=""),
            make_event(sessionId=None),
            make_event(startedAt="not-a-date"),
            make_event(finishedAt=""),
            make_event(durationMs=-1),
            make_event(durationMs="5"),
            make_event(durationMs=True),
            make_event(usage={"input": -1}),
            make_event(usage={"input": "10"}),
            make_event(usage={"input": True}),
            make_event(usage="nope"),
            make_event(status="weird"),
            make_event(tools="nope"),
            make_event(tools=[{"name": "bash", "state": "bad"}]),
            make_event(subAgents=[{"name": "a", "status": "bad"}]),
        ]
        for raw in invalid:
            with self.assertRaises(events.EventError, msg=repr(raw)):
                events.normalize_event(raw)

    def test_reported_cost_requires_finite_number(self):
        self.assertEqual(events.normalize_event(make_event(costSource="reported", cost=0))["reported_cost"], 0.0)
        self.assertEqual(events.normalize_event(make_event(costSource="reported", cost=1.25))["reported_cost"], 1.25)
        for cost in (None, "1", True, float("nan"), float("inf")):
            event = events.normalize_event(make_event(costSource="reported", cost=cost))
            self.assertIsNone(event["reported_cost"], cost)
        self.assertIsNone(events.normalize_event(make_event(costSource="estimated", cost=2))["reported_cost"])


class StoreTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.state = Path(self._tmp.name) / ".swarmforge"

    def test_record_event_stores_turn_tools_subagents_and_blobs(self):
        event = make_event(
            tools=[{
                "callId": "call_1",
                "name": "bash",
                "state": "completed",
                "input": "{\"cmd\":\"ls\"}",
                "output": "a.txt",
                "durationMs": 12,
            }],
            subAgents=[{
                "callId": "sub_1",
                "name": "explore",
                "description": "find",
                "provider": "anthropic",
                "model": "claude-haiku-4-5",
                "status": "completed",
                "prompt": "look",
                "response": "found",
                "usage": {"input": 10, "output": 5},
                "cost": 0.5,
                "costSource": "reported",
                "durationMs": 100,
            }],
        )
        turn_id = store.record_event(self.state, event)
        self.assertRegex(turn_id, r"^[0-9a-f]{8}$")
        conn = open_db(self.state)
        try:
            turn = conn.execute("SELECT * FROM turns").fetchone()
            self.assertEqual(turn["id"], turn_id)
            self.assertEqual(turn["role"], "coder")
            self.assertEqual(turn["agent"], "opencode")
            self.assertEqual(turn["model"], "claude-sonnet-5-5")
            self.assertEqual(turn["started_at"], "2026-12-15T22:00:00.000Z")
            self.assertEqual(turn["finished_at"], "2026-12-15T22:00:05.250Z")
            self.assertEqual(turn["duration_ms"], 5250)
            self.assertEqual(turn["input_tokens"], 100)
            self.assertEqual(turn["cache_read_tokens"], 30)
            self.assertEqual(turn["cache_write_tokens"], 0)
            self.assertEqual(turn["thinking_tokens"], 20)
            self.assertEqual(turn["output_tokens"], 50)
            self.assertEqual(turn["cost_source"], "estimated")
            self.assertAlmostEqual(turn["cost_usd"], 0.000903)

            tools = conn.execute("SELECT * FROM tools").fetchall()
            self.assertEqual(len(tools), 1)
            self.assertEqual(tools[0]["call_id"], "call_1")
            self.assertEqual(tools[0]["name"], "bash")
            self.assertEqual(tools[0]["state"], "completed")
            self.assertEqual(tools[0]["duration_ms"], 12)

            subs = conn.execute("SELECT * FROM subagents").fetchall()
            self.assertEqual(len(subs), 1)
            self.assertEqual(subs[0]["name"], "explore")
            self.assertEqual(subs[0]["cost_source"], "reported")
            self.assertEqual(subs[0]["cost_usd"], 0.5)
            self.assertEqual(subs[0]["input_tokens"], 10)
            self.assertEqual(subs[0]["output_tokens"], 5)

            contents = {row["content"] for row in conn.execute("SELECT content FROM blobs")}
            self.assertTrue({"system", "hello", "done", "{\"cmd\":\"ls\"}", "a.txt",
                             "look", "found"} <= contents)
            expected_sha = hashlib.sha256(b"system").hexdigest()
            self.assertEqual(turn["system_prompt_sha"], expected_sha)
            self.assertEqual(
                conn.execute("SELECT content FROM blobs WHERE sha256=?", (expected_sha,)).fetchone()["content"],
                "system",
            )
            versions = conn.execute("PRAGMA user_version").fetchone()[0]
            self.assertEqual(versions, 1)
            mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
            self.assertEqual(mode.lower(), "wal")
        finally:
            conn.close()

    def test_blobs_are_deduplicated_and_empty_string_is_a_blob(self):
        first = make_event(systemPrompt="same", output="", userInput=None)
        store.record_event(self.state, first)
        second = make_event(sessionId="ses_2", turnId="msg_2", systemPrompt="same", output="", userInput=None)
        store.record_event(self.state, second)
        conn = open_db(self.state)
        try:
            rows = conn.execute("SELECT sha256, content FROM blobs").fetchall()
            self.assertEqual(len(rows), 2)
            contents = {row["content"]: row["sha256"] for row in rows}
            self.assertEqual(contents[""], hashlib.sha256(b"").hexdigest())
            self.assertEqual(contents["same"], hashlib.sha256(b"same").hexdigest())
            empty_sha = hashlib.sha256(b"").hexdigest()
            turns = conn.execute("SELECT system_prompt_sha, user_input_sha, output_sha FROM turns").fetchall()
            for turn in turns:
                self.assertEqual(turn["system_prompt_sha"], hashlib.sha256(b"same").hexdigest())
                self.assertIsNone(turn["user_input_sha"])
                self.assertEqual(turn["output_sha"], empty_sha)
        finally:
            conn.close()

    def test_id_is_deterministic_and_timestamps_normalize_to_utc_ms(self):
        cases = [
            ("opencode", "ses_1", "msg_1", "2026-12-15T22:00:00-03:00", "bc9d9165",
             "2026-12-16T01:00:00.000Z"),
            ("claude-code", "ses_2", "msg_2", "2026-12-15T22:00:00.5Z", "fc948149",
             "2026-12-15T22:00:00.500Z"),
        ]
        for agent, session, turn, started, expected_id, stored in cases:
            state = Path(self._tmp.name) / session
            turn_id = store.record_event(state, make_event(
                agent=agent, sessionId=session, turnId=turn, startedAt=started,
                finishedAt=started, durationMs=None,
            ))
            self.assertEqual(turn_id, expected_id)
            conn = open_db(state)
            try:
                row = conn.execute("SELECT id, started_at FROM turns").fetchone()
                self.assertEqual(row["id"], expected_id)
                self.assertEqual(row["started_at"], stored)
            finally:
                conn.close()

    def test_duplicate_event_is_idempotent_and_does_not_add_rows_or_blobs(self):
        event = make_event(tools=[{
            "callId": "call_1", "name": "bash", "state": "completed",
            "input": "in", "output": "out", "durationMs": 1,
        }])
        first_id = store.record_event(self.state, event)
        conn = open_db(self.state)
        try:
            before_blobs = conn.execute("SELECT COUNT(*) FROM blobs").fetchone()[0]
        finally:
            conn.close()
        changed = dict(event, output="changed", systemPrompt="changed", tools=[{
            "callId": "call_2", "name": "edit", "state": "completed",
            "input": "x", "output": "y", "durationMs": 2,
        }])
        second_id = store.record_event(self.state, changed)
        self.assertEqual(first_id, second_id)
        conn = open_db(self.state)
        try:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM turns").fetchone()[0], 1)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM tools").fetchone()[0], 1)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM blobs").fetchone()[0], before_blobs)
            self.assertEqual(conn.execute("SELECT content FROM blobs WHERE sha256=?",
                                          (hashlib.sha256(b"done").hexdigest(),)).fetchone()[0], "done")
        finally:
            conn.close()

    def test_id_collision_extends_to_twelve_hex(self):
        dedupe_key = "opencode:ses_1:msg_1"
        digest = hashlib.sha256(dedupe_key.encode("utf-8")).hexdigest()
        state = Path(self._tmp.name) / "seed"
        store.record_event(state, make_event(sessionId="seed", turnId="seed"))
        conn = open_db(state)
        try:
            conn.execute(
                "INSERT INTO turns (id, dedupe_key, role, agent, provider, model, session_id, turn_id, "
                "status, started_at, finished_at, duration_ms, cwd, cost_source) "
                "VALUES (?, ?, 'x', 'x', 'x', 'x', 'x', 'x', 'success', 's', 'f', 0, '', 'unknown')",
                (digest[:8], "opencode:other:turn"),
            )
            conn.commit()
        finally:
            conn.close()
        turn_id = store.record_event(state, make_event())
        self.assertEqual(turn_id, digest[:12])

    def test_spool_pending_and_drain_handles_valid_corrupt_and_duplicates(self):
        pending = self.state / "audit" / "pending"
        valid = make_event(sessionId="ses_p", turnId="msg_p")
        duplicate = make_event()
        store.record_event(self.state, duplicate)
        (pending).mkdir(parents=True)
        file_valid = pending / "20261215T220000001Z-1-aaaa.json"
        file_valid.write_text(json.dumps(valid), encoding="utf-8")
        file_bad = pending / "20261215T220000002Z-1-bbbb.json"
        file_bad.write_text("{not json", encoding="utf-8")
        file_dup = pending / "20261215T220000003Z-1-cccc.json"
        file_dup.write_text(json.dumps(duplicate), encoding="utf-8")

        drained = store.drain_pending(self.state)
        self.assertEqual(drained, 2)
        self.assertFalse(file_valid.exists())
        self.assertFalse(file_dup.exists())
        self.assertFalse(file_bad.exists())
        self.assertTrue((pending / (file_bad.name + ".bad")).exists())
        conn = open_db(self.state)
        try:
            ids = {row["dedupe_key"] for row in conn.execute("SELECT dedupe_key FROM turns")}
            self.assertIn("opencode:ses_p:msg_p", ids)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM turns").fetchone()[0], 2)
        finally:
            conn.close()
        log = (self.state / "audit" / "audit.log").read_text(encoding="utf-8")
        self.assertTrue(log.strip())

    def test_spool_pending_uses_atomic_name_pattern(self):
        path = store.spool_pending(self.state, '{"x":1}')
        self.assertTrue(path.exists())
        self.assertRegex(
            path.name,
            r"^\d{8}T\d{9}Z-\d+-[0-9a-f]+\.json$",
        )
        self.assertEqual(path.read_text(encoding="utf-8"), '{"x":1}')
        self.assertEqual(len(list(path.parent.glob("*.tmp"))), 0)

    def test_drain_stops_on_storage_error_and_keeps_file(self):
        pending = self.state / "audit" / "pending"
        path = store.spool_pending(self.state, json.dumps(make_event()))
        audit_dir = self.state / "audit"
        db = audit_dir / "audit.db"
        audit_dir.mkdir(parents=True, exist_ok=True)
        db.write_text("not a database", encoding="utf-8")
        drained = store.drain_pending(self.state)
        self.assertEqual(drained, 0)
        self.assertTrue(path.exists())


class EntrypointTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.state = Path(self._tmp.name) / ".swarmforge"

    def run_cli(self, *args, stdin="", env=None):
        environment = dict(os.environ)
        environment.pop("SWARMFORGE_STATE_DIR", None)
        environment.pop("SWARMFORGE_PRICING_URL", None)
        if env:
            environment.update(env)
        return subprocess.run(
            [sys.executable, str(ENTRYPOINT), *args],
            input=stdin, capture_output=True, text=True, env=environment, timeout=20,
        )

    def test_record_reads_stdin_and_writes_db_without_output(self):
        result = self.run_cli("record", stdin=json.dumps(make_event()),
                              env={"SWARMFORGE_STATE_DIR": str(self.state)})
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "")
        self.assertEqual(result.stderr, "")
        conn = open_db(self.state)
        try:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM turns").fetchone()[0], 1)
        finally:
            conn.close()

    def test_state_dir_argument_wins_over_environment(self):
        other = Path(self._tmp.name) / "other"
        result = self.run_cli("record", "--state-dir", str(self.state), stdin=json.dumps(make_event()),
                              env={"SWARMFORGE_STATE_DIR": str(other)})
        self.assertEqual(result.returncode, 0)
        self.assertTrue((self.state / "audit" / "audit.db").exists())
        self.assertFalse((other / "audit" / "audit.db").exists())

    def test_state_dir_defaults_to_cwd(self):
        workdir = Path(self._tmp.name) / "cwd"
        workdir.mkdir()
        environment = dict(os.environ)
        environment.pop("SWARMFORGE_STATE_DIR", None)
        result = subprocess.run(
            [sys.executable, str(ENTRYPOINT), "record"],
            input=json.dumps(make_event()), capture_output=True, text=True,
            cwd=str(workdir), env=environment, timeout=20,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue((workdir / ".swarmforge" / "audit" / "audit.db").exists())

    def test_invalid_json_is_logged_discarded_and_exits_zero(self):
        for raw in ("", "{bad", "[]", "null"):
            state = Path(self._tmp.name) / f"bad{abs(hash(raw))}"
            result = self.run_cli("record", stdin=raw, env={"SWARMFORGE_STATE_DIR": str(state)})
            self.assertEqual(result.returncode, 0, raw)
            self.assertEqual(result.stdout, "")
            self.assertFalse((state / "audit" / "audit.db").exists())
            pending = state / "audit" / "pending"
            self.assertFalse(pending.exists() and list(pending.iterdir()))
            self.assertTrue((state / "audit" / "audit.log").read_text(encoding="utf-8").strip())

    def test_invalid_event_is_logged_discarded_and_exits_zero(self):
        raw = json.dumps(make_event(sessionId=""))
        result = self.run_cli("record", stdin=raw, env={"SWARMFORGE_STATE_DIR": str(self.state)})
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stdout, "")
        pending = self.state / "audit" / "pending"
        self.assertFalse(pending.exists() and list(pending.iterdir()))
        self.assertTrue((self.state / "audit" / "audit.log").read_text(encoding="utf-8").strip())

    def test_storage_failure_spools_raw_event_then_drain_inserts_it(self):
        audit_dir = self.state / "audit"
        db_path = audit_dir / "audit.db"
        db_path.mkdir(parents=True)
        raw = json.dumps(make_event())
        result = self.run_cli("record", stdin=raw, env={"SWARMFORGE_STATE_DIR": str(self.state)})
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "")
        pending_files = list((audit_dir / "pending").glob("*.json"))
        self.assertEqual(len(pending_files), 1)
        self.assertEqual(pending_files[0].read_text(encoding="utf-8"), raw)
        db_path.rmdir()
        drained = self.run_cli("drain", env={"SWARMFORGE_STATE_DIR": str(self.state)})
        self.assertEqual(drained.returncode, 0)
        self.assertEqual(list((audit_dir / "pending").glob("*.json")), [])
        conn = open_db(self.state)
        try:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM turns").fetchone()[0], 1)
        finally:
            conn.close()


class IntegrationTests(unittest.TestCase):
    def test_wrappers_exist_and_bash_script_is_valid(self):
        for base in (ROOT / "template" / "swarmforge" / "scripts", ROOT / "swarmforge" / "scripts"):
            sh = base / "swarm_audit.sh"
            cmd = base / "swarm_audit.cmd"
            self.assertTrue(sh.is_file())
            self.assertTrue(os.access(sh, os.X_OK))
            self.assertTrue(cmd.is_file())
        result = subprocess.run(["bash", "-n", str(SCRIPTS / "swarm_audit.sh")],
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_template_changes_are_mirrored_byte_for_byte(self):
        paths = [
            "swarm_python/audit/__init__.py",
            "swarm_python/audit/events.py",
            "swarm_python/audit/log.py",
            "swarm_python/audit/store.py",
            "swarm_python/audit/pricing.py",
            "swarm_python/audit/pricing_defaults.json",
            "swarm_python/entrypoints/swarm_audit.py",
            "swarm_python/entrypoints/swarm_cli.py",
            "swarm_python/entrypoints/handoffd.py",
            "swarm_python/launch.py",
            "swarm_audit.sh",
            "swarm_audit.cmd",
        ]
        for rel in paths:
            src = (ROOT / "template" / "swarmforge" / "scripts" / rel).read_bytes()
            dst = (ROOT / "swarmforge" / "scripts" / rel).read_bytes()
            self.assertEqual(src, dst, rel)

    def test_launch_exports_audit_env_and_adds_helper_wrapper(self):
        import shutil
        from swarm_python.config import RoleRow
        from swarm_python.launch import HELPER_NAMES, build_launch_command
        from swarm_python.paths import build_context

        self.assertIn("swarm_audit", HELPER_NAMES)
        with tempfile.TemporaryDirectory() as d:
            root = Path(d) / "proj"
            root.mkdir()
            ctx = build_context(root, SCRIPTS)
            ctx.prompts_dir.mkdir(parents=True, exist_ok=True)
            shutil.copytree(ROOT / "template" / "swarmforge" / "roles", root / "swarmforge" / "roles")
            shutil.copytree(ROOT / "template" / "swarmforge" / "constitution" / "articles",
                            root / "swarmforge" / "constitution" / "articles")
            shutil.copy(ROOT / "template" / "swarmforge" / "constitution.prompt",
                        root / "swarmforge" / "constitution.prompt")
            row = RoleRow(
                role="coder", agent="opencode", session="swarmforge-coder",
                display_name="Coder", worktree_name="master", worktree_path=root,
                receive_mode="task", extra_args="", workspace_id="w2", pane_id="w2:p1",
            )
            command = build_launch_command(ctx, 0, row, None)
            self.assertIn(f"export SWARMFORGE_STATE_DIR={ctx.state_dir}", command)
            self.assertIn(f"export SWARMFORGE_PROMPT_FILE={ctx.prompts_dir / 'coder.md'}", command)
            wrapper = ctx.state_dir / "bin" / "coder" / "swarm_audit"
            self.assertTrue(wrapper.is_file())
            self.assertIn("swarm_audit.sh", wrapper.read_text(encoding="utf-8"))

    def test_swarm_cli_requires_audit_helpers(self):
        from swarm_python.entrypoints import swarm_cli
        self.assertIn("swarm_audit.sh", swarm_cli.REQUIRED_SH_HELPERS)
        self.assertIn("swarm_audit.py", swarm_cli.REQUIRED_PY_HELPERS)

    def test_handoffd_starts_audit_refresh_and_drain_at_startup(self):
        source = (SCRIPTS / "swarm_python" / "entrypoints" / "handoffd.py").read_text(encoding="utf-8")
        self.assertIn("start_background_refresh", source)
        self.assertIn("drain_pending", source)


if __name__ == "__main__":
    unittest.main()
