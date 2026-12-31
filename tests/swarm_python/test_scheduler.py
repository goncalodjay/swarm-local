"""Unit tests for on-demand role agents: session planning, launch commands,
the scheduler's launch/park rules, and handoff delivery hooks.

Run from the repo root:  python3 -m unittest discover -s tests/swarm_python
"""

import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import types
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

SCRIPTS = Path(__file__).resolve().parents[2] / "template" / "swarmforge" / "scripts"
sys.path.insert(0, str(SCRIPTS))

from swarm_python import agent_state, scheduler as sched  # noqa: E402
from swarm_python.config import RoleRow  # noqa: E402
from swarm_python.env import shell_quote  # noqa: E402
from swarm_python.entrypoints import handoffd  # noqa: E402
from swarm_python.launch import CODEX_TERM_TRAP, HELPER_NAMES, START_PROMPT, build_launch_command, to_msys_path  # noqa: E402
from swarm_python.paths import build_context  # noqa: E402
from swarm_python.sessions import (  # noqa: E402
    RESUME_PROMPT, SessionPlan, claude_session_saved,
    find_kiro_session, plan_session)

ROLES = ["specifier", "coder", "reviewer", "architect"]


def write_handoff(worktree: Path, box: str, name: str, task: str = "", sender: str = "specifier"):
    target = worktree / ".swarmforge" / "handoffs" / "inbox" / box
    target.mkdir(parents=True, exist_ok=True)
    headers = [f"from: {sender}", "type: git_handoff", "priority: 50"]
    if task:
        headers.append(f"task: {task}")
    (target / name).write_text("\n".join(headers) + "\n\nbody\n", encoding="utf-8")


class FakeHerdr:
    def __init__(self):
        self.status = {}      # pane_id -> herdr agent_status
        self.agent_up = {}    # pane_id -> is an agent in the foreground
        self.stopped = []
        self.woken = []
        self.messages = []
        self.answer = True
        self.stop_works = True   # False: the agent ignores the interrupt

    def pane_statuses(self):
        return dict(self.status)

    def foreground(self, pane_id):
        if not self.answer:
            return None, None
        return (200, 100) if self.agent_up.get(pane_id) else (100, 100)

    def stop(self, pane_id):
        self.stopped.append(pane_id)
        if self.stop_works:
            self.agent_up[pane_id] = False
            return "stopped"
        return "failed"  # the agent survived the stop, like a busy agent on Windows

    def wake(self, pane_id, message=None):
        self.woken.append(pane_id)
        self.messages.append(message)


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


class SchedulerTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.rows = [
            RoleRow(role=r, agent="claude", session=f"swarmforge-{r}", display_name=r,
                    worktree_name=r, worktree_path=root / r, receive_mode="task",
                    extra_args=None, workspace_id=f"w{i}", pane_id=f"w{i}:p1")
            for i, r in enumerate(ROLES, start=1)
        ]
        for row in self.rows:
            row.worktree_path.mkdir()
        self.herdr = FakeHerdr()
        self.clock = Clock()
        self.launches = []
        self.logs = []
        self.s = sched.Scheduler(self.rows, self.herdr, self._launch, lambda *parts: self.logs.append(parts), self.clock,
                                sleep=lambda seconds: None)
        self.state = agent_state.initial_state(ROLES)

    def tearDown(self):
        self.tmp.cleanup()

    def _launch(self, index, row, plan):
        self.launches.append((row.role, plan))
        self.herdr.agent_up[row.pane_id] = True
        self.herdr.status[row.pane_id] = "working"

    def row(self, role):
        return next(r for r in self.rows if r.role == role)

    def idle(self, role):
        self.herdr.status[self.row(role).pane_id] = "idle"

    def test_only_the_specifier_starts(self):
        self.s.tick(self.state)
        self.assertEqual([r for r, _ in self.launches], ["specifier"])
        self.assertEqual(self.state["specifier"]["status"], "running")
        self.assertEqual(self.state["coder"]["status"], "parked")

    def test_parked_role_with_mail_is_launched_on_that_feature(self):
        write_handoff(self.row("coder").worktree_path, "new", "a.handoff", task="login")
        self.state["specifier"]["status"] = "parked"
        self.s.tick(self.state)
        role, plan = self.launches[-1]
        self.assertEqual(role, "coder")
        self.assertFalse(plan.resume)
        self.assertEqual(self.state["coder"]["task"], "login")
        self.assertEqual(self.state["coder"]["session_id"], plan.session_id)

    def test_numbered_role_resumes_rework_but_does_not_wake_for_another_plan(self):
        row = self.row("coder")
        row.role = "coder-1"
        self.state["coder-1"] = self.state.pop("coder")
        self.state["specifier"]["status"] = "parked"
        st = self.state[row.role]
        box = row.worktree_path / ".swarmforge" / "handoffs" / "inbox" / "new"
        box.mkdir(parents=True)
        mail = box / "slice.handoff"

        def queue(plan_id):
            mail.write_text(f"type: git_handoff\nplan_id: {plan_id}\ntask: login\n\nwork_in wave-1 abc\n")

        queue("first")
        self.s.tick(self.state)
        first = self.launches[-1][1]
        self.assertFalse(first.resume)
        self.assertEqual(st["task"], "login")
        self.assertTrue(self.s.is_running(self.state, row.role))

        self.herdr.agent_up[row.pane_id] = False
        self.clock.now += 100
        self.s.tick(self.state)
        self.assertTrue(self.launches[-1][1].resume)
        self.assertEqual(self.launches[-1][1].session_id, first.session_id)

        queue("second")
        self.assertFalse(self.s.is_running(self.state, row.role))
        self.idle(row.role)
        self.clock.now += 100
        for _ in range(sched.STALE_IDLE_TICKS):
            self.s.tick(self.state)
        self.assertEqual(self.herdr.stopped, [row.pane_id])
        second = self.launches[-1][1]
        self.assertFalse(second.resume)
        self.assertNotEqual(second.session_id, first.session_id)
        self.assertEqual(self.herdr.woken, [])

    def test_lane_note_waiting_behind_in_process_work_gets_a_wake_up(self):
        row = self.row("coder")
        row.role = "coder-1"
        self.state[row.role] = self.state.pop("coder")
        self.state["specifier"]["status"] = "parked"
        work = "type: git_handoff\nplan_id: checkout\ntask: login\n\nwork_in wave-1 abc\n"
        self.write_raw(row.worktree_path, "in_process", "a.handoff", work)
        self.s.tick(self.state)
        self.idle(row.role)
        self.clock.now += 100
        self.write_raw(row.worktree_path, "new", "b.handoff",
                       "type: note\nplan_id: checkout\nlane-1-task: login\n\nClarification\n")
        self.s.tick(self.state)
        self.assertEqual(self.herdr.woken, [])
        self.clock.now += sched.WAKE_BACKOFF_S[0] + 1
        self.s.tick(self.state)
        self.assertEqual(self.herdr.woken, [row.pane_id])
        self.assertEqual(len(self.launches), 1)
        self.assertEqual(self.herdr.stopped, [])

    def test_same_feature_resumes_and_new_feature_starts_fresh(self):
        coder = self.state["coder"]
        coder.update(task="login", session_id="sess-1")
        write_handoff(self.row("coder").worktree_path, "new", "a.handoff", task="login")
        self.state["specifier"]["status"] = "parked"
        self.s.tick(self.state)
        self.assertEqual(self.launches[-1][1], SessionPlan("sess-1", resume=True))

        self.state["coder"]["status"] = "parked"
        (self.row("coder").worktree_path / ".swarmforge/handoffs/inbox/new/a.handoff").unlink()
        write_handoff(self.row("coder").worktree_path, "new", "b.handoff", task="search")
        self.s.tick(self.state)
        plan = self.launches[-1][1]
        self.assertFalse(plan.resume)
        self.assertNotEqual(plan.session_id, "sess-1")

    def test_note_without_task_keeps_the_current_feature(self):
        self.state["coder"].update(task="login", session_id="sess-1")
        write_handoff(self.row("coder").worktree_path, "new", "n.handoff")
        self.state["specifier"]["status"] = "parked"
        self.s.tick(self.state)
        self.assertEqual(self.launches[-1][1], SessionPlan("sess-1", resume=True))

    def test_idle_role_without_work_is_parked_after_the_grace(self):
        self.state["specifier"]["status"] = "parked"
        write_handoff(self.row("coder").worktree_path, "new", "a.handoff", task="login")
        self.s.tick(self.state)
        (self.row("coder").worktree_path / ".swarmforge/handoffs/inbox/new/a.handoff").unlink()
        self.clock.now += 30
        self.idle("coder")
        self.s.tick(self.state)
        self.assertEqual(self.state["coder"]["status"], "running")
        self.clock.now += sched.PARK_GRACE_S - 1
        self.s.tick(self.state)
        self.assertEqual(self.state["coder"]["status"], "running")
        self.clock.now += 2
        self.s.tick(self.state)
        self.assertEqual(self.state["coder"]["status"], "parked")
        self.assertEqual(self.herdr.stopped, [self.row("coder").pane_id])

    def test_pending_work_or_activity_prevents_parking(self):
        self.state["specifier"]["status"] = "parked"
        write_handoff(self.row("coder").worktree_path, "in_process", "a.handoff", task="login")
        self.s.tick(self.state)
        self.clock.now += 30
        self.idle("coder")
        for _ in range(3):
            self.s.tick(self.state)
            self.clock.now += sched.PARK_GRACE_S
        self.assertEqual(self.state["coder"]["status"], "running")
        self.assertEqual(self.herdr.stopped, [])

    def test_busy_resets_the_idle_timer(self):
        self.state["specifier"]["status"] = "parked"
        self.state["coder"]["status"] = "wanted"
        self.s.tick(self.state)
        self.clock.now += 30
        self.idle("coder")
        self.s.tick(self.state)
        self.clock.now += sched.PARK_GRACE_S - 1
        self.herdr.status[self.row("coder").pane_id] = "working"
        self.s.tick(self.state)
        self.idle("coder")
        self.clock.now += 2
        self.s.tick(self.state)
        self.assertEqual(self.state["coder"]["status"], "running")

    def test_the_specifier_keeps_its_long_grace_after_it_forwarded_work(self):
        # The human may be reading its answer or writing the next message.
        self.s.tick(self.state)
        self.s.on_sent(self.state, "specifier", "login")
        self.assertEqual(self.state["specifier"]["task"], "login")
        self.clock.now += 30
        self.idle("specifier")
        self.s.tick(self.state)
        self.clock.now += 60
        self.s.tick(self.state)
        self.assertEqual(self.state["specifier"]["status"], "running")
        self.clock.now += sched.SPECIFIER_IDLE_S
        self.s.tick(self.state)
        self.assertEqual(self.state["specifier"]["status"], "parked")

    def attach(self, role, age=0):
        path = Path(self.tmp.name) / "attached"
        path.write_text(role + "\n", encoding="utf-8")
        os.utime(path, (self.clock.now - age, self.clock.now - age))
        self.s.attached_file = path
        return path

    def test_the_pane_the_human_is_in_is_never_stopped(self):
        self.s.tick(self.state)
        self.clock.now += 30
        self.idle("specifier")
        for _ in range(10):
            self.attach("specifier")  # the TUI rewrites it every second
            self.s.tick(self.state)
            self.clock.now += 60
        self.assertEqual(self.state["specifier"]["status"], "running")
        self.assertEqual(self.herdr.stopped, [])
        self.assertTrue(any(p[0] == "human-attached" for p in self.logs))

    def test_the_quiet_time_counts_from_when_the_human_leaves(self):
        self.s.tick(self.state)
        self.clock.now += 30
        self.idle("specifier")
        path = self.attach("specifier")
        self.s.tick(self.state)
        path.unlink()  # detached
        self.clock.now += 1
        self.s.tick(self.state)  # starts the quiet clock
        self.clock.now += sched.SPECIFIER_IDLE_S - 2
        self.s.tick(self.state)
        self.assertEqual(self.state["specifier"]["status"], "running")
        self.clock.now += 3
        self.s.tick(self.state)
        self.assertEqual(self.state["specifier"]["status"], "parked")

    def test_mail_is_never_typed_into_the_pane_the_human_is_in(self):
        self.s.tick(self.state)
        self.clock.now += 30
        self.idle("specifier")
        write_handoff(self.row("specifier").worktree_path, "new", "a.handoff", task="login")
        for _ in range(5):
            self.attach("specifier")
            self.s.tick(self.state)
            self.clock.now += 120
        self.assertEqual(self.herdr.woken, [])
        self.attach("coder")  # the human moved to another role
        for _ in range(3):
            self.s.tick(self.state)
            self.clock.now += sched.WAKE_BACKOFF_S[0]
        self.assertEqual(self.herdr.woken[:1], [self.row("specifier").pane_id])

    def test_a_fresh_session_request_restarts_the_specifier_only_once_it_is_idle_and_alone(self):
        self.s.fresh_dir = Path(self.tmp.name) / "fresh"
        self.s.tick(self.state)
        old = self.state["specifier"]["session_id"]
        self.s.fresh_dir.mkdir()
        (self.s.fresh_dir / "specifier").touch()
        write_handoff(self.row("specifier").worktree_path, "new", "n.handoff")
        self.clock.now += 60
        for _ in range(sched.STALE_IDLE_TICKS + 1):
            self.s.tick(self.state)  # working
        self.idle("specifier")
        for _ in range(sched.STALE_IDLE_TICKS + 1):
            self.attach("specifier")
            self.s.tick(self.state)
        self.assertEqual(self.herdr.stopped, [])
        self.attach("coder")
        for _ in range(sched.STALE_IDLE_TICKS + 1):
            self.s.tick(self.state)
        self.assertEqual(self.herdr.woken, [])
        plan = self.launches[-1][1]
        self.assertEqual((len(self.launches), plan.resume), (2, False))
        self.assertNotEqual(plan.session_id, old)
        self.assertFalse((self.s.fresh_dir / "specifier").exists())

    def test_a_stale_heartbeat_from_a_dead_tui_is_ignored(self):
        self.s.tick(self.state)
        self.clock.now += 30
        self.idle("specifier")
        self.attach("specifier", age=sched.ATTACHED_FRESH_S + 5)
        self.s.tick(self.state)
        self.clock.now += sched.SPECIFIER_IDLE_S + 1
        self.attach("specifier", age=sched.ATTACHED_FRESH_S + 5)
        self.s.tick(self.state)
        self.assertEqual(self.state["specifier"]["status"], "parked")

    def test_a_quiet_specifier_is_parked_after_two_minutes(self):
        self.assertEqual(sched.SPECIFIER_IDLE_S, 120)
        self.s.tick(self.state)
        self.clock.now += 30
        self.idle("specifier")
        self.s.tick(self.state)  # starts the idle clock
        self.clock.now += sched.SPECIFIER_IDLE_S - 1
        self.s.tick(self.state)
        self.assertEqual(self.state["specifier"]["status"], "running")
        self.clock.now += 2
        self.s.tick(self.state)
        self.assertEqual(self.state["specifier"]["status"], "parked")
        self.assertEqual(self.herdr.stopped, [self.row("specifier").pane_id])

    def test_a_specifier_talking_to_the_human_is_not_parked(self):
        self.s.tick(self.state)
        self.clock.now += 30
        for _ in range(10):
            self.herdr.status[self.row("specifier").pane_id] = "working"
            self.s.tick(self.state)
            self.clock.now += 60
        self.assertEqual(self.state["specifier"]["status"], "running")

    def test_the_last_screen_is_saved_when_a_role_finishes_its_turn(self):
        last = Path(self.tmp.name) / "last"
        self.s.last_dir = last
        screens = {"w1:p1": "\n● Listo: el plan tiene 3 features.\n\n╭────╮\n│ >  │\n╰────╯\n\n"}
        self.herdr.read = lambda pane: screens[pane]
        self.s.tick(self.state)
        self.assertFalse(last.exists())  # still working
        self.clock.now += 30
        self.idle("specifier")
        self.s.tick(self.state)
        self.assertEqual((last / "specifier.txt").read_text(), "● Listo: el plan tiene 3 features.\n")

    def test_a_failing_screen_read_never_breaks_the_tick(self):
        self.s.last_dir = Path(self.tmp.name) / "last"

        def boom(pane):
            raise RuntimeError("herdr down")
        self.herdr.read = boom
        self.s.tick(self.state)
        self.clock.now += 30
        self.idle("specifier")
        self.s.tick(self.state)
        self.assertEqual(self.state["specifier"]["status"], "running")
        self.assertTrue(any(p[0] == "last-screen-error" for p in self.logs))

    def test_last_answer_keeps_the_tail_and_drops_prompt_borders(self):
        screen = "\n".join(f"line {i}" for i in range(300)) + "\n─────\n❯ \n\n"
        text = sched.last_answer(screen)
        self.assertEqual(text.splitlines()[-1], "line 299")
        self.assertEqual(len(text.splitlines()), sched.LAST_ANSWER_LINES)

    def test_a_wake_request_launches_a_parked_role_once(self):
        wake = Path(self.tmp.name) / "wake"
        wake.mkdir()
        self.s.wake_dir = wake
        self.state["specifier"]["status"] = "parked"
        (wake / "architect").write_text("")
        self.s.tick(self.state)
        self.assertEqual([r for r, _ in self.launches], ["architect"])
        self.assertEqual(self.state["architect"]["status"], "running")
        self.assertFalse((wake / "architect").exists())
        self.s.tick(self.state)
        self.assertEqual(len(self.launches), 1)

    def test_a_wake_request_retries_a_failed_role(self):
        wake = Path(self.tmp.name) / "wake"
        wake.mkdir()
        self.s.wake_dir = wake
        self.state["specifier"]["status"] = "parked"
        self.state["coder"]["status"] = "failed"
        self.state["coder"]["fast_exits"] = sched.MAX_FAST_EXITS
        (wake / "coder").write_text("")
        self.s.tick(self.state)
        self.assertEqual(self.state["coder"]["status"], "running")

    def test_a_wake_request_for_a_running_role_is_dropped(self):
        wake = Path(self.tmp.name) / "wake"
        wake.mkdir()
        self.s.wake_dir = wake
        self.s.tick(self.state)
        (wake / "specifier").write_text("")
        self.s.tick(self.state)
        self.assertEqual(len(self.launches), 1)
        self.assertFalse((wake / "specifier").exists())

    def test_agent_that_exits_on_its_own_is_parked(self):
        self.s.tick(self.state)
        self.clock.now += 120
        self.herdr.agent_up[self.row("specifier").pane_id] = False
        self.s.tick(self.state)
        self.assertEqual(self.state["specifier"]["status"], "parked")
        self.assertEqual(len(self.launches), 1)

    def test_pane_still_starting_is_not_read_as_an_exit(self):
        self.herdr.agent_up = {}
        self.s.launcher = lambda i, row, plan: self.launches.append((row.role, plan))
        self.s.tick(self.state)
        self.clock.now += sched.START_GRACE_S - 1
        self.s.tick(self.state)
        self.assertEqual(self.state["specifier"]["status"], "running")
        self.assertEqual(len(self.launches), 1)

    def test_failed_resume_retries_fresh_then_gives_up(self):
        self.state["specifier"]["status"] = "parked"
        self.state["coder"].update(task="login", session_id="gone")
        write_handoff(self.row("coder").worktree_path, "new", "a.handoff", task="login")
        for _ in range(sched.MAX_FAST_EXITS + 2):
            self.s.tick(self.state)
            self.clock.now += sched.START_GRACE_S + 1
            self.herdr.agent_up[self.row("coder").pane_id] = False
            self.s.tick(self.state)
        coder_launches = [p for r, p in self.launches if r == "coder"]
        self.assertTrue(coder_launches[0].resume)
        self.assertFalse(coder_launches[1].resume)
        self.assertEqual(len(coder_launches), sched.MAX_FAST_EXITS)
        self.assertEqual(self.state["coder"]["status"], "failed")

    def agent_ends(self, role, code):
        """What the launch script leaves behind when the role's agent ends."""
        logs = Path(self.tmp.name) / "logs"
        logs.mkdir(exist_ok=True)
        self.s.log_dir = logs
        path = logs / f"{role}-agent.log"
        with path.open("a", encoding="utf-8") as f:
            f.write(f"2026-12-20T20:59:25-0300 agent-exit role={role} exit_code={code}\n")
        os.utime(path, (self.clock.now, self.clock.now))
        self.herdr.agent_up[self.row(role).pane_id] = False

    def test_a_conversation_claude_never_saved_is_not_resumed(self):
        self.s.claude_saved = lambda session_id: session_id != "never-saved"
        self.state["specifier"].update(session_id="never-saved")
        self.s.tick(self.state)
        plan = self.launches[0][1]
        self.assertFalse(plan.resume)
        self.assertNotEqual(plan.session_id, "never-saved")
        self.assertEqual(self.state["specifier"]["session_id"], plan.session_id)
        self.assertIn("claude-resume-fallback", [l[0] for l in self.logs])

    def test_a_specifier_that_fails_to_start_is_relaunched_fresh_then_gives_up(self):
        self.state["specifier"].update(session_id="broken")
        for _ in range(sched.MAX_FAST_EXITS + 2):
            self.s.tick(self.state)
            self.clock.now += sched.START_GRACE_S + 1
            self.agent_ends("specifier", 1)
            self.s.tick(self.state)
        plans = [p for r, p in self.launches if r == "specifier"]
        self.assertEqual([p.resume for p in plans], [True] + [False] * (sched.MAX_FAST_EXITS - 1))
        self.assertEqual(self.state["specifier"]["status"], "failed")
        self.assertIn("exit_code=1", next(l for l in self.logs if l[0] == "agent-exited"))

    def test_a_specifier_the_human_closes_early_is_not_relaunched(self):
        for code in (0, 130):
            self.state = agent_state.initial_state(ROLES)
            self.launches.clear()
            self.s.tick(self.state)
            self.clock.now += sched.START_GRACE_S + 1
            self.agent_ends("specifier", code)
            self.s.tick(self.state)
            self.assertEqual(self.state["specifier"]["status"], "parked", code)
            self.assertEqual(len(self.launches), 1, code)

    def test_agent_exit_logs_the_panes_last_lines(self):
        self.herdr.read = lambda pane_id: "boot\n\nerror: Unrecognized flag --x\n"
        self.state["specifier"]["status"] = "parked"
        self.state["coder"].update(task="login", session_id="")
        write_handoff(self.row("coder").worktree_path, "new", "a.handoff", task="login")
        self.s.tick(self.state)
        self.clock.now += sched.START_GRACE_S + 1
        self.herdr.agent_up[self.row("coder").pane_id] = False
        self.s.tick(self.state)
        shown = [l for l in self.logs if l[0] == "agent-exit-screen"]
        self.assertTrue(shown)
        self.assertIn("error: Unrecognized flag --x", shown[0][2])

    def start_coder(self):
        self.state["specifier"]["status"] = "parked"
        self.state["coder"]["status"] = "wanted"
        self.s.tick(self.state)
        # Past the boot grace: wakes are not sent to an agent that is still starting.
        self.clock.now += sched.START_GRACE_S + sched.BOOT_MARGIN_S + 1
        return self.row("coder").worktree_path

    def write_raw(self, worktree, box, name, text):
        d = worktree / ".swarmforge" / "handoffs" / "inbox" / box
        d.mkdir(parents=True, exist_ok=True)
        (d / name).write_text(text, encoding="utf-8")

    def launches_of(self, role):
        return len([1 for r, _ in self.launches if r == role])

    def test_unread_mail_is_re_sent_with_backoff_until_picked_up(self):
        # Adapted on purpose: the wake used to repeat every NUDGE_AFTER_S only
        # while herdr said idle; it now backs off 15s, 30s, 60s, 120s and the
        # first attempts do not need an idle pane.
        wt = self.start_coder()
        write_handoff(wt, "new", "a.handoff", task="login")
        self.s.tick(self.state)   # first sight of the mail (herdr says "working")
        self.clock.now += sched.WAKE_BACKOFF_S[0] - 1
        self.s.tick(self.state)
        self.assertEqual(self.herdr.woken, [])
        self.clock.now += 2
        self.s.tick(self.state)
        self.assertEqual(self.herdr.woken, [self.row("coder").pane_id])
        self.assertEqual(self.state["coder"]["wake_attempts"], 1)
        self.clock.now += sched.WAKE_BACKOFF_S[1] + 1
        self.s.tick(self.state)   # still "working" and the last wake is younger than 60s: no double submit
        self.assertEqual(len(self.herdr.woken), 1)
        self.clock.now += sched.WAKE_DOUBLE_SUBMIT_S
        self.s.tick(self.state)
        self.assertEqual(len(self.herdr.woken), 2)

    def test_second_wake_goes_out_at_the_backoff_when_the_pane_is_not_working(self):
        wt = self.start_coder()
        write_handoff(wt, "new", "a.handoff", task="login")
        self.s.tick(self.state)
        self.clock.now += sched.WAKE_BACKOFF_S[0] + 1
        self.s.tick(self.state)
        self.idle("coder")
        self.clock.now += sched.WAKE_BACKOFF_S[1] + 1
        self.s.tick(self.state)
        self.assertEqual(len(self.herdr.woken), 2)

    def test_later_wake_attempts_need_an_idle_pane(self):
        wt = self.start_coder()
        write_handoff(wt, "new", "a.handoff", task="login")
        self.state["coder"]["wake_attempts"] = sched.WAKE_FREE_ATTEMPTS
        self.s.tick(self.state)
        self.clock.now += 200
        self.s.tick(self.state)          # herdr says "working": no more typing
        self.assertEqual(self.herdr.woken, [])
        self.idle("coder")
        self.s.tick(self.state)
        self.assertEqual(len(self.herdr.woken), 1)

    def test_picking_the_mail_up_resets_the_wake_state(self):
        wt = self.start_coder()
        write_handoff(wt, "new", "a.handoff", task="login")
        self.s.tick(self.state)
        self.clock.now += 20
        self.s.tick(self.state)
        self.assertEqual(self.state["coder"]["wake_attempts"], 1)
        (wt / ".swarmforge/handoffs/inbox/new/a.handoff").unlink()
        write_handoff(wt, "in_process", "a.handoff", task="login")
        self.s.tick(self.state)
        coder = self.state["coder"]
        self.assertEqual((coder["wake_attempts"], coder["wake_pending_since"], coder["last_wake_at"]),
                         (0, None, None))

    def test_wake_never_types_into_a_shell_prompt(self):
        wt = self.start_coder()
        write_handoff(wt, "new", "a.handoff", task="login")
        self.herdr.agent_up[self.row("coder").pane_id] = False   # the agent died
        self.clock.now += 100
        self.s.tick(self.state)
        self.assertEqual(self.herdr.woken, [])
        self.assertEqual(self.launches_of("coder"), 2)           # relaunched instead

    def test_a_booting_agent_is_not_woken_and_nothing_is_counted(self):
        self.state["specifier"]["status"] = "parked"
        self.state["coder"]["status"] = "wanted"
        self.s.tick(self.state)                                    # launch
        wt = self.row("coder").worktree_path
        write_handoff(wt, "new", "a.handoff", task="login")
        self.clock.now += sched.START_GRACE_S + sched.BOOT_MARGIN_S - 1
        for _ in range(3):
            self.s.tick(self.state)
        self.assertEqual(self.herdr.woken, [])
        self.assertEqual((self.state["coder"]["wake_attempts"], self.state["coder"]["wake_pending_since"]),
                         (0, None))
        self.clock.now += 2
        self.s.tick(self.state)                                    # boot over: the wait starts now
        self.clock.now += sched.WAKE_BACKOFF_S[0] + 1
        self.s.tick(self.state)
        self.assertEqual(len(self.herdr.woken), 1)

    def give_up_setup(self):
        wt = self.start_coder()
        write_handoff(wt, "new", "a.handoff", task="login")
        self.state["coder"]["wake_attempts"] = sched.MAX_WAKE_ATTEMPTS
        self.idle("coder")
        return wt

    def test_giving_up_needs_a_long_wait_and_sustained_idle(self):
        # Adapted on purpose: reaching MAX_WAKE_ATTEMPTS alone used to stop the
        # agent; now it also needs WAKE_GIVEUP_S and GIVEUP_IDLE_TICKS idle ticks.
        self.give_up_setup()
        self.s.tick(self.state)
        self.clock.now += 200
        self.s.tick(self.state)
        self.assertEqual(self.herdr.stopped, [])                   # attempts alone are not enough
        self.clock.now += sched.WAKE_GIVEUP_S
        self.herdr.status[self.row("coder").pane_id] = "working"
        self.s.tick(self.state)                                    # long enough, but busy: idle streak resets
        self.assertEqual(self.herdr.stopped, [])
        self.idle("coder")
        for _ in range(sched.GIVEUP_IDLE_TICKS - 1):
            self.s.tick(self.state)
            self.assertEqual(self.herdr.stopped, [])
            self.clock.now += 200
        self.s.tick(self.state)
        self.assertEqual(self.herdr.stopped, [self.row("coder").pane_id])
        self.assertEqual(self.launches_of("coder"), 2)
        self.assertEqual(self.state["coder"]["status"], "running")
        self.assertEqual(self.state["coder"]["wake_attempts"], 0)
        self.assertTrue(any(p[0] == "wake-gave-up" for p in self.logs))

    def spec_with_mail(self):
        self.s.tick(self.state)                                    # launches the specifier
        self.clock.now += sched.START_GRACE_S + sched.BOOT_MARGIN_S + 1
        write_handoff(self.row("specifier").worktree_path, "new", "a.handoff", task="login", sender="architect")
        self.state["specifier"]["wake_attempts"] = sched.MAX_WAKE_ATTEMPTS

    def test_the_human_pane_is_never_stopped_and_only_typed_into_while_idle(self):
        self.spec_with_mail()
        self.idle("specifier")
        for _ in range(sched.GIVEUP_IDLE_TICKS + 2):
            self.s.tick(self.state)
            self.clock.now += sched.WAKE_GIVEUP_S
        self.assertEqual(self.herdr.stopped, [])
        self.assertEqual(self.state["specifier"]["status"], "running")
        self.assertTrue(any(p[0] == "wake-gave-up-human-pane" for p in self.logs))
        self.assertTrue(self.herdr.woken)                          # idle: nudging continues
        woken = len(self.herdr.woken)
        self.herdr.status[self.row("specifier").pane_id] = "working"
        self.state["specifier"]["wake_attempts"] = 0
        self.state["specifier"]["last_wake_at"] = None
        self.clock.now += 500
        self.s.tick(self.state)
        self.assertEqual(len(self.herdr.woken), woken)             # busy human pane: no typing, even a first wake

    def test_a_stop_that_does_not_kill_the_agent_never_types_the_launcher(self):
        wt = self.start_coder()
        self.herdr.stop_works = False
        write_handoff(wt, "new", "a.handoff", task="login")
        self.state["coder"]["status"] = "parked"        # a stale "parked" over a live agent
        for _ in range(3):
            self.clock.now += 10
            self.s.tick(self.state)
        self.assertEqual(self.launches_of("coder"), 1)
        self.assertEqual(self.state["coder"]["status"], "running")
        self.assertTrue(self.herdr.stopped)
        self.clock.now += sched.START_GRACE_S + sched.BOOT_MARGIN_S + sched.WAKE_BACKOFF_S[0]
        self.s.tick(self.state)
        self.clock.now += sched.WAKE_BACKOFF_S[0] + 1
        self.s.tick(self.state)
        self.assertEqual(self.herdr.woken, [self.row("coder").pane_id])  # the wake retry takes over
        self.assertTrue(any(p[0] == "park-failed" for p in self.logs))
        # Once the interrupt finally works the launcher is typed.
        self.herdr.stop_works = True
        self.state["coder"]["status"] = "parked"
        self.s.tick(self.state)
        self.assertEqual(self.launches_of("coder"), 2)

    def test_park_is_only_recorded_once_the_shell_is_back(self):
        self.s.tick(self.state)
        self.s.on_sent(self.state, "specifier", "login")
        self.herdr.stop_works = False
        self.clock.now += 30
        self.idle("specifier")
        self.s.tick(self.state)
        self.clock.now += sched.SPECIFIER_IDLE_S + 1
        self.s.tick(self.state)
        self.assertEqual(self.state["specifier"]["status"], "running")
        self.assertTrue(any(p[0] == "park-pending" for p in self.logs))
        self.herdr.stop_works = True
        self.clock.now += sched.SPECIFIER_IDLE_S + 1
        self.s.tick(self.state)
        self.assertEqual(self.state["specifier"]["status"], "parked")

    def test_mail_arriving_while_the_park_is_decided_cancels_it(self):
        wt = self.start_coder()
        self.idle("coder")
        self.s.tick(self.state)                                    # idle timer starts
        self.clock.now += sched.PARK_GRACE_S + 1
        real, coder_calls = sched.pending_work, []

        def racy(worktree):
            if worktree == wt:
                coder_calls.append(1)
                return len(coder_calls) > 1                        # mail lands right after the first look
            return real(worktree)

        sched.pending_work = racy
        self.addCleanup(setattr, sched, "pending_work", real)
        self.s.tick(self.state)
        self.assertEqual(self.herdr.stopped, [])
        self.assertEqual(self.state["coder"]["status"], "running")

    def test_only_one_agent_is_stopped_per_tick(self):
        self.state["specifier"]["status"] = "parked"
        self.state["coder"]["status"] = "wanted"
        self.state["reviewer"]["status"] = "wanted"
        self.s.tick(self.state)
        self.clock.now += sched.START_GRACE_S + sched.BOOT_MARGIN_S + 1
        self.idle("coder")
        self.idle("reviewer")
        self.s.tick(self.state)
        self.clock.now += sched.PARK_GRACE_S + 1
        self.s.tick(self.state)
        self.assertEqual(len(self.herdr.stopped), 1)
        self.s.tick(self.state)
        self.assertEqual(len(self.herdr.stopped), 2)
        self.assertEqual((self.state["coder"]["status"], self.state["reviewer"]["status"]), ("parked", "parked"))

    def test_a_role_that_raises_does_not_stop_the_others(self):
        self.state["specifier"]["status"] = "parked"
        self.state["coder"]["status"] = "wanted"
        self.state["architect"]["status"] = "wanted"
        coder_wt = self.row("coder").worktree_path
        real = sched.pending_work

        def broken(worktree):
            if worktree == coder_wt:
                raise OSError("disk hiccup")
            return real(worktree)

        sched.pending_work = broken
        self.addCleanup(setattr, sched, "pending_work", real)
        self.s.tick(self.state)
        self.s.tick(self.state)
        self.assertEqual([r for r, _ in self.launches], ["architect"])
        self.assertEqual(len([p for p in self.logs if p[0] == "tick-error"]), 1)   # throttled

    def test_unknown_foreground_is_logged_and_does_not_block_the_launch_forever(self):
        self.herdr.answer = False
        self.s.tick(self.state)                      # the specifier is "wanted"
        self.assertEqual(self.launches, [])
        self.assertTrue(any(p[0] == "launch-deferred" for p in self.logs))
        self.clock.now += sched.FG_UNKNOWN_LAUNCH_S - 1
        self.s.tick(self.state)
        self.assertEqual(self.launches, [])
        self.clock.now += 2
        self.s.tick(self.state)
        self.assertEqual([r for r, _ in self.launches], ["specifier"])
        self.assertTrue(any(p[0] == "launch-unverified" for p in self.logs))

    def test_the_unknown_window_restarts_once_the_foreground_is_known(self):
        row, st = self.row("coder"), self.state["coder"]
        self.herdr.answer = False
        self.assertFalse(self.s._pane_ready_for_launch(row, st, self.clock.now))
        self.clock.now += sched.FG_UNKNOWN_LAUNCH_S + 5
        self.herdr.answer = True
        self.assertTrue(self.s._pane_ready_for_launch(row, st, self.clock.now))   # known: shell
        self.assertNotIn("coder", self.s._fg_unknown)
        self.herdr.answer = False
        self.assertFalse(self.s._pane_ready_for_launch(row, st, self.clock.now))  # window restarted

    def test_a_recently_launched_running_role_is_not_launched_blind(self):
        row, st = self.row("coder"), self.state["coder"]
        st.update(status="running", launched_at=self.clock.now - 10)
        self.s._fg_unknown["coder"] = self.clock.now - 1000        # unknown for a very long time
        self.herdr.answer = False
        self.assertFalse(self.s._pane_ready_for_launch(row, st, self.clock.now))
        st["launched_at"] = self.clock.now - sched.RECENT_LAUNCH_S - 1
        self.assertTrue(self.s._pane_ready_for_launch(row, st, self.clock.now))

    def test_unknown_foreground_of_a_running_agent_is_logged_once_per_interval(self):
        self.s.tick(self.state)
        self.herdr.answer = False
        for _ in range(5):
            self.clock.now += 5
            self.s.tick(self.state)
        self.assertEqual(len([p for p in self.logs if p[0] == "foreground-unknown"]), 1)

    def test_waiting_mail_is_logged_with_context(self):
        wt = self.start_coder()
        write_handoff(wt, "new", "a.handoff", task="login")
        self.s.tick(self.state)
        self.s.tick(self.state)
        waiting = [p for p in self.logs if p[0] == "mail-waiting"]
        self.assertEqual(len(waiting), 1)    # rate-limited: same state, same minute
        text = " ".join(waiting[0])
        for needle in ("coder", "state=running", "herdr=working", "fg=agent", "in_process=0", "attempt=0"):
            self.assertIn(needle, text)

    def idle_ticks(self, role, count):
        self.idle(role)
        for _ in range(count):
            self.s.tick(self.state)

    def test_stale_in_process_task_is_reminded_once_per_interval(self):
        wt = self.start_coder()
        write_handoff(wt, "in_process", "a.handoff", task="login")
        self.idle_ticks("coder", sched.STALE_IDLE_TICKS)           # one idle sample is not enough
        self.clock.now += sched.STALE_TASK_S - 1
        self.s.tick(self.state)
        self.assertEqual(self.herdr.messages, [])
        self.clock.now += 2
        self.s.tick(self.state)
        self.assertEqual(self.herdr.messages, [sched.STALE_MESSAGE])
        self.assertIn("done_with_current", sched.STALE_MESSAGE)
        self.clock.now += sched.NUDGE_AFTER_S - 1
        self.s.tick(self.state)
        self.assertEqual(len(self.herdr.messages), 1)
        self.clock.now += 2
        self.s.tick(self.state)
        self.assertEqual(len(self.herdr.messages), 2)

    def test_a_single_idle_sample_does_not_trigger_the_stale_reminder(self):
        wt = self.start_coder()
        write_handoff(wt, "in_process", "a.handoff", task="login")
        for _ in range(4):
            self.idle("coder")
            self.s.tick(self.state)
            self.herdr.status[self.row("coder").pane_id] = "working"   # busy again before the streak builds
            self.s.tick(self.state)
            self.clock.now += sched.STALE_TASK_S
        self.assertEqual(self.herdr.messages, [])

    def test_stale_reminder_is_skipped_when_a_reply_was_sent(self):
        wt = self.start_coder()
        self.write_raw(wt, "in_process", "a.handoff",
                       "from: reviewer\ntype: git_handoff\ntask: login\ndequeued_at: 2026-01-01T10:00:00Z\n\nb\n")
        sent = wt / ".swarmforge/handoffs/sent"
        sent.mkdir(parents=True, exist_ok=True)
        (sent / "r.handoff").write_text(
            "type: git_handoff\ntask: login\ncreated_at: 2026-01-01T10:05:00Z\n\nb\n", encoding="utf-8")
        self.idle("coder")
        for _ in range(sched.STALE_IDLE_TICKS + 3):
            self.s.tick(self.state)
            self.clock.now += sched.STALE_TASK_S
        self.assertEqual(self.herdr.messages, [])

    def test_stale_reminder_is_skipped_for_notes_and_task_less_files(self):
        wt = self.start_coder()
        self.write_raw(wt, "in_process", "n.handoff", "from: x\ntype: note\nmessage: hi\n\nb\n")
        self.write_raw(wt, "in_process", "t.handoff", "from: x\ntype: git_handoff\n\nb\n")
        self.idle("coder")
        for _ in range(sched.STALE_IDLE_TICKS + 3):
            self.s.tick(self.state)
            self.clock.now += sched.STALE_TASK_S
        self.assertEqual(self.herdr.messages, [])

    def test_stale_reminder_is_skipped_for_the_specifier(self):
        self.s.tick(self.state)
        self.clock.now += sched.START_GRACE_S + sched.BOOT_MARGIN_S + 1
        write_handoff(self.row("specifier").worktree_path, "in_process", "a.handoff", task="login",
                      sender="architect")
        self.idle("specifier")
        for _ in range(sched.STALE_IDLE_TICKS + 3):
            self.s.tick(self.state)
            self.clock.now += sched.STALE_TASK_S
        self.assertEqual(self.herdr.messages, [])

    def test_old_agents_json_without_the_new_fields_still_works(self):
        with tempfile.TemporaryDirectory() as d:
            # "mail_waiting_since" is the legacy key of older versions: it must be tolerated.
            old = {r: {"status": "wanted" if r == "specifier" else "parked", "task": "", "session_id": "",
                       "launched_at": None, "sent_since_launch": False, "idle_since": None,
                       "mail_waiting_since": 5.0, "fast_exits": 0} for r in ROLES}
            (Path(d) / agent_state.STATE_FILE_NAME).write_text(json.dumps(old), encoding="utf-8")
            state = agent_state.load(Path(d), ROLES)
        for role in ROLES:
            self.assertEqual(state[role]["wake_attempts"], 0)
            self.assertEqual(state[role]["idle_ticks"], 0)
            self.assertIsNone(state[role]["wake_pending_since"])
            self.assertIsNone(state[role]["stale_since"])
        self.s.tick(state)       # runs with the migrated record
        self.assertEqual(state["specifier"]["status"], "running")

    def test_idle_agent_with_a_task_in_progress_is_not_nudged(self):
        self.state["specifier"]["status"] = "parked"
        self.state["coder"]["status"] = "wanted"
        self.s.tick(self.state)
        self.clock.now += 30
        write_handoff(self.row("coder").worktree_path, "in_process", "a.handoff", task="login")
        write_handoff(self.row("coder").worktree_path, "new", "b.handoff", task="login")
        self.idle("coder")
        for _ in range(3):
            self.s.tick(self.state)
            self.clock.now += sched.NUDGE_AFTER_S
        self.assertEqual(self.herdr.woken, [])

    def test_no_answer_from_herdr_changes_nothing(self):
        self.s.tick(self.state)
        self.herdr.answer = False
        self.clock.now += 1000
        self.s.tick(self.state)
        self.assertEqual(self.state["specifier"]["status"], "running")
        self.assertEqual(len(self.launches), 1)

    def kiro_scheduler(self, lookup):
        for row in self.rows:
            row.agent = "kiro-cli"
        self.s = sched.Scheduler(self.rows, self.herdr, self._launch, lambda *parts: self.logs.append(parts),
                                 self.clock, sleep=lambda seconds: None, kiro_lookup=lookup)

    def test_kiro_session_is_recorded_after_a_fresh_launch_and_resumed_for_the_same_task(self):
        calls = []

        def lookup(cwd, since):
            calls.append((cwd, since))
            return "sess_real", ""

        self.kiro_scheduler(lookup)
        write_handoff(self.row("coder").worktree_path, "new", "a.handoff", task="login")
        self.state["specifier"]["status"] = "parked"
        self.s.tick(self.state)
        coder = self.state["coder"]
        self.assertEqual(coder["session_id"], "")
        self.assertFalse(self.launches[-1][1].resume)
        self.clock.now += sched.KIRO_LOOKUP_EVERY_S + 1
        self.s.tick(self.state)
        self.assertEqual(coder["session_id"], "sess_real")
        self.assertEqual(calls[0][0], self.row("coder").worktree_path)
        coder["status"] = "parked"
        self.s.tick(self.state)
        self.assertEqual(self.launches[-1][1], SessionPlan("sess_real", resume=True))

    def test_opencode_session_is_recorded_after_a_fresh_launch_and_resumed_for_the_same_task(self):
        for row in self.rows:
            row.agent = "opencode"
        self.s = sched.Scheduler(self.rows, self.herdr, self._launch, lambda *parts: self.logs.append(parts),
                                 self.clock, sleep=lambda seconds: None,
                                 opencode_lookup=lambda cwd, since: ("ses_real", ""))
        write_handoff(self.row("coder").worktree_path, "new", "a.handoff", task="login")
        self.state["specifier"]["status"] = "parked"
        self.s.tick(self.state)
        self.assertFalse(self.launches[-1][1].resume)
        self.clock.now += sched.KIRO_LOOKUP_EVERY_S + 1
        self.s.tick(self.state)
        self.assertEqual(self.state["coder"]["session_id"], "ses_real")
        self.state["coder"]["status"] = "parked"
        self.s.tick(self.state)
        self.assertEqual(self.launches[-1][1], SessionPlan("ses_real", resume=True))

    def test_kiro_new_task_starts_fresh_and_never_reuses_the_old_id(self):
        self.kiro_scheduler(lambda cwd, since: (None, "unused"))
        self.state["coder"].update(task="login", session_id="sess_old")
        write_handoff(self.row("coder").worktree_path, "new", "a.handoff", task="billing")
        self.state["specifier"]["status"] = "parked"
        self.s.tick(self.state)
        self.assertEqual(self.launches[-1][1], SessionPlan("", resume=False))
        self.assertEqual(self.state["coder"]["session_id"], "")

    def test_kiro_without_a_stored_id_falls_back_to_fresh_and_says_so(self):
        self.kiro_scheduler(lambda cwd, since: (None, "unused"))
        self.state["coder"].update(task="login", session_id="")
        write_handoff(self.row("coder").worktree_path, "new", "a.handoff", task="login")
        self.state["specifier"]["status"] = "parked"
        self.s.tick(self.state)
        self.assertEqual(self.launches[-1][1], SessionPlan("", resume=False))
        self.assertTrue(any(l[0] == "kiro-resume-fallback" for l in self.logs))

    def test_kiro_failed_lookup_is_logged_with_its_reason_and_bounded(self):
        calls = []

        def lookup(cwd, since):
            calls.append(1)
            return None, "lookup failed: OSError: boom"

        self.kiro_scheduler(lookup)
        write_handoff(self.row("coder").worktree_path, "new", "a.handoff", task="login")
        self.state["specifier"]["status"] = "parked"
        self.s.tick(self.state)
        for _ in range(sched.KIRO_LOOKUP_MAX + 4):
            self.clock.now += sched.KIRO_LOOKUP_EVERY_S + 1
            self.s.tick(self.state)
        self.assertEqual(self.state["coder"]["session_id"], "")
        self.assertEqual(len(calls), sched.KIRO_LOOKUP_MAX)
        self.assertTrue(any(l[0] == "kiro-session-lookup" and "lookup failed" in l[-1] for l in self.logs))
        self.assertTrue(any(l[0] == "kiro-session-unrecorded" for l in self.logs))


class WindowsStopTest(unittest.TestCase):
    def panes(self, events, foreground):
        panes = sched.HerdrPanes("sess", sleep=lambda seconds: events.append(("sleep", seconds)))
        patches = [
            mock.patch("swarm_python.herdr_ops.pane_foreground", side_effect=foreground),
            mock.patch("swarm_python.herdr_ops.pane_send_keys",
                       side_effect=lambda session, pane, *keys: events.append(("keys", keys))),
            mock.patch("swarm_python.herdr_ops.pane_run",
                       side_effect=lambda session, pane, *cmd: events.append(("run", cmd))),
            mock.patch.object(sched, "os", types.SimpleNamespace()),  # no os.killpg: Windows path
            mock.patch.object(sched.subprocess, "run",
                              side_effect=lambda *a, **k: events.append(("taskkill", a[0]))),
        ]
        return panes, patches

    def test_stop_interrupts_then_asks_the_agent_to_quit_then_kills_the_tree(self):
        events = []
        # The agent survives both interrupts and the /exit command.
        panes, patches = self.panes(events, lambda *a: (200, 100))
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)
        self.assertEqual(panes.stop("w1:p1"), "failed")
        self.assertEqual(events, [
            ("keys", ("C-c",)), ("sleep", 1), ("keys", ("C-c",)), ("sleep", 1),
            ("run", ("/exit",)), ("sleep", 2),
            ("taskkill", ["taskkill", "/PID", "200", "/T", "/F"]),
        ])

    def test_stop_is_done_when_the_agent_exits_after_the_interrupt(self):
        events = []
        answers = [(200, 100), (100, 100)]
        panes, patches = self.panes(events, lambda *a: answers.pop(0) if answers else (100, 100))
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)
        self.assertEqual(panes.stop("w1:p1"), "stopped")
        self.assertEqual(events, [("keys", ("C-c",)), ("sleep", 1), ("keys", ("C-c",)), ("sleep", 1)])

    def test_stop_reports_an_empty_pane(self):
        events = []
        panes, patches = self.panes(events, lambda *a: (100, 100))
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)
        self.assertEqual(panes.stop("w1:p1"), "already-stopped")
        self.assertEqual(events, [])

    def test_park_failed_is_logged_when_the_agent_does_not_exit(self):
        herdr = FakeHerdr()
        herdr.stop_works = False  # the agent ignores the stop
        clock = Clock()
        rows = [
            RoleRow(role="specifier", agent="claude", session="swarmforge-specifier",
                    display_name="Specifier", worktree_name="master", worktree_path=Path("."),
                    receive_mode="task", extra_args=None, workspace_id="w1", pane_id="w1:p1"),
            RoleRow(role="coder", agent="claude", session="swarmforge-coder", display_name="Coder",
                    worktree_name="coder", worktree_path=Path("."), receive_mode="task",
                    extra_args=None, workspace_id="w2", pane_id="w2:p1"),
        ]
        logs = []
        s = sched.Scheduler(rows, herdr, lambda *a: None, lambda *parts: logs.append(parts),
                            clock, sleep=lambda seconds: None)
        state = agent_state.initial_state(["specifier", "coder"])
        state["coder"]["status"] = "running"
        state["coder"]["launched_at"] = clock.now
        herdr.agent_up["w2:p1"] = True
        herdr.status["w2:p1"] = "idle"
        clock.now += sched.PARK_GRACE_S + 1
        s.tick(state)   # the idle period starts here
        clock.now += sched.PARK_GRACE_S + 1
        s.tick(state)   # now the role is parked
        self.assertTrue(any("park-failed" in parts for parts in logs), logs)
        self.assertEqual(state["coder"]["status"], "running")


class StateFileTest(unittest.TestCase):
    def test_restart_keeps_sessions_but_nothing_runs(self):
        previous = agent_state.initial_state(ROLES)
        previous["coder"].update(status="running", task="login", session_id="s-1", fast_exits=2)
        state = agent_state.initial_state(ROLES, previous)
        self.assertEqual(state["coder"]["task"], "login")
        self.assertEqual(state["coder"]["session_id"], "s-1")
        self.assertEqual(state["coder"]["status"], "parked")
        self.assertEqual(state["coder"]["fast_exits"], 0)
        self.assertEqual(state["specifier"]["status"], "wanted")

    def test_round_trip_fills_missing_fields(self):
        with tempfile.TemporaryDirectory() as d:
            state = agent_state.initial_state(ROLES)
            state["coder"]["task"] = "login"
            agent_state.save(Path(d), state)
            loaded = agent_state.load(Path(d), ROLES + ["extra"])
            self.assertEqual(loaded["coder"]["task"], "login")
            self.assertEqual(loaded["specifier"]["status"], "wanted")
            self.assertEqual(loaded["extra"], agent_state.blank_role())


class SessionPlanTest(unittest.TestCase):
    def test_backends_without_resume_always_start_fresh(self):
        self.assertIsNone(plan_session("copilot", "coder", "login", {"task": "login", "session_id": "x"}))

    def test_hermes_session_names_are_readable_and_unique(self):
        a = plan_session("hermes", "coder", "login", {})
        b = plan_session("hermes", "coder", "login", {})
        self.assertTrue(a.session_id.startswith("swarmforge-coder-login-"))
        self.assertNotEqual(a.session_id, b.session_id)


def _git_bash_exe():
    git = shutil.which("git")
    if git:
        for rel in ("../bin/bash.exe", "../../bin/bash.exe"):
            candidate = (Path(git).resolve().parent / rel).resolve()
            if candidate.exists():
                return candidate
    return None


# Resolved at import: setUp patches shutil.which process-wide.
GIT_BASH = _git_bash_exe()


class LaunchCommandTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        # resolve(): on macOS the temp dir is /var/... -> /private/var/...,
        # and build_context resolves the project root.
        root = Path(self.tmp.name).resolve()
        (root / ".swarmforge" / "prompts").mkdir(parents=True)
        self.ctx = build_context(root, SCRIPTS)
        self.root = root
        # Resolve agents to native binaries so commands do not depend on how
        # they are installed on the host (a .cmd shim changes the prompt form).
        # shutil.which is patched process-wide, so look up real tools first.
        self.bash = shutil.which("bash")
        which = mock.patch("swarm_python.launch.shutil.which", side_effect=lambda a: f"/usr/bin/{a}")
        which.start()
        self.addCleanup(which.stop)
        # The MCP servers to block are read from the home: never the real one.
        self.home = root / "home"
        env = mock.patch.dict(os.environ, {"HOME": str(self.home), "USERPROFILE": str(self.home),
                                           "XDG_CONFIG_HOME": str(self.home / ".config"),
                                           "CODEX_HOME": str(self.home / ".codex"),
                                           "PI_CODING_AGENT_DIR": str(self.home / ".pi" / "agent")})
        env.start()
        self.addCleanup(env.stop)

    def tearDown(self):
        self.tmp.cleanup()

    def command(self, agent, plan):
        row = RoleRow(role="coder", agent=agent, session="swarmforge-coder", display_name="Coder",
                      worktree_name="master", worktree_path=self.root, receive_mode="task",
                      extra_args=None, workspace_id="w2", pane_id="w2:p1")
        return build_launch_command(self.ctx, 1, row, plan)

    def test_agent_panes_export_utf8_environment(self):
        for plan in (None, SessionPlan("u-1", resume=False), SessionPlan("u-1", resume=True)):
            command = self.command("claude", plan)
            self.assertIn("export PYTHONUTF8=1", command)
            self.assertIn("export PYTHONIOENCODING=utf-8", command)

    def test_claude_creates_then_resumes_by_id(self):
        fresh = self.command("claude", SessionPlan("u-1", resume=False))
        self.assertIn("--session-id u-1 ", fresh)
        # The role prompt goes once, in the system prompt.
        self.assertNotIn('"$(<', fresh)
        self.assertIn("--append-system-prompt-file ", fresh)
        self.assertIn(shell_quote(START_PROMPT), fresh)
        resumed = self.command("claude", SessionPlan("u-1", resume=True))
        self.assertIn("--resume u-1 ", resumed)
        self.assertIn(RESUME_PROMPT, resumed)
        self.assertNotIn(shell_quote(START_PROMPT), resumed)

    def test_codex_opens_its_tui_trusted_and_resumes_the_recorded_session(self):
        fresh = self.command("codex", SessionPlan("", resume=False))
        resumed = self.command("codex", SessionPlan("u-3", resume=True))
        for cmd in (fresh, resumed):
            self.assertNotIn(" exec ", cmd)
            self.assertIn("--no-daemon ", cmd)
            self.assertIn('={trust_level="trusted"}', cmd)
            self.assertIn('-c "developer_instructions=$(<', cmd)
            self.assertEqual(cmd.count('$(<'), 1)
        self.assertIn(shell_quote(START_PROMPT), fresh)
        self.assertNotIn(" resume ", fresh)
        self.assertIn("/usr/bin/codex resume ", resumed)
        self.assertIn(f"u-3 {shell_quote(RESUME_PROMPT)}", resumed)
        unrecorded = self.command("codex", SessionPlan("", resume=True))
        self.assertNotIn(" resume ", unrecorded)

    @unittest.skipUnless(os.name == "posix", "parking signals the process group on POSIX only")
    def test_parking_codex_restores_the_terminal_and_never_ends_the_swarm(self):
        fake = self.root / "codex-fake"
        fake.write_text("#!/bin/sh\necho up\nexec sleep 30\n", encoding="utf-8")
        fake.chmod(0o755)
        script = f"{CODEX_TERM_TRAP} && {shell_quote(str(fake))}; touch {shell_quote(str(self.root / 'cleanup-ran'))}"
        proc = subprocess.Popen([self.bash, "-c", script], stdout=subprocess.PIPE, stdin=subprocess.DEVNULL,
                                start_new_session=True)
        self.assertEqual(proc.stdout.readline(), b"up\n")
        os.killpg(proc.pid, signal.SIGTERM)
        out, _ = proc.communicate(timeout=10)
        self.assertIn(b"\x1b[?1000l", out)
        self.assertIn(b"\x1b[?1049l", out)
        self.assertEqual(proc.returncode, 143)
        self.assertFalse((self.root / "cleanup-ran").exists())

    def test_find_codex_session_returns_only_this_launch_of_this_worktree(self):
        from swarm_python import sessions
        day = self.root / "codex" / "sessions" / "2026" / "12" / "24"
        day.mkdir(parents=True)
        launch = 1_800_000_000.0

        def session(sid, offset, cwd=self.root, **extra):
            stamp = datetime.fromtimestamp(launch + offset, tz=timezone.utc).isoformat().replace("+00:00", "Z")
            meta = {"id": sid, "cwd": str(cwd), "timestamp": stamp, "source": "cli", **extra}
            (day / f"rollout-{sid}.jsonl").write_text(json.dumps({"payload": meta}) + "\n", encoding="utf-8")
            os.utime(day / f"rollout-{sid}.jsonl", (launch + 60, launch + 60))

        session("earlier-feature", -600)
        session("other-worktree", 1, cwd=self.root / "other")
        session("subagent", 1, source={"subagent": "review"})
        (day / "rollout-broken.jsonl").write_text("not json\n", encoding="utf-8")
        home = self.root / "codex"
        self.assertIsNone(sessions.find_codex_session(self.root, launch, home)[0])
        session("mine", 2)
        self.assertEqual(sessions.find_codex_session(self.root, launch, home), ("mine", ""))

    def test_pi_uses_one_flag_for_both(self):
        fresh = self.command("pi", SessionPlan("u-2", resume=False))
        resumed = self.command("pi", SessionPlan("u-2", resume=True))
        self.assertIn("--session-id u-2 ", fresh)
        self.assertIn("--session-id u-2 ", resumed)
        self.assertIn(RESUME_PROMPT, resumed)

    def test_hermes_creates_with_its_route_and_resumes_the_worktree_session(self):
        fresh = self.command("hermes", SessionPlan("swarmforge-coder-x", resume=False))
        self.assertIn("--query-file ", fresh)
        # A named session created with --create-if-missing freezes the profile
        # defaults and then refuses this run's route: hermes owns the identity.
        self.assertNotIn("--continue", fresh)
        self.assertNotIn("--create-if-missing", fresh)
        resumed = self.command("hermes", SessionPlan("swarmforge-coder-x", resume=True))
        self.assertIn("--resume latest ", resumed)
        self.assertIn("-q ", resumed)
        self.assertIn(RESUME_PROMPT, resumed)
        self.assertNotIn("--query-file", resumed)

    def test_hermes_resume_does_not_repeat_the_route(self):
        row = RoleRow(role="coder", agent="hermes", session="swarmforge-coder", display_name="Coder",
                      worktree_name="master", worktree_path=self.root, receive_mode="task",
                      extra_args="--provider opencode-go --model minimax-m3 --reasoning medium --yolo",
                      workspace_id="w2", pane_id="w2:p1")
        fresh = build_launch_command(self.ctx, 1, row, SessionPlan("swarmforge-coder-x", resume=False))
        self.assertIn("--provider opencode-go --model minimax-m3", fresh)
        # The route is frozen when the session is created: repeating it is
        # allowed, changing it is refused, so the resume leaves it out.
        resumed = build_launch_command(self.ctx, 1, row, SessionPlan("swarmforge-coder-x", resume=True))
        self.assertNotIn("--model", resumed)
        self.assertNotIn("--provider", resumed)

    def test_project_root_is_last_on_path_so_agents_can_run_swarm(self):
        cmd = self.command("claude", SessionPlan("u-1", resume=False))
        root = to_msys_path(self.root) if os.name == "nt" else str(self.root)
        self.assertIn(f":$PATH:{shell_quote(root)} &&", cmd)

    def test_prompt_is_read_with_bash_builtin_not_cat(self):
        for agent in ["codex", "copilot", "grok", "opencode"]:
            with mock.patch("swarm_python.launch.shutil.which", return_value=f"/usr/bin/{agent}"):
                cmd = self.command(agent, SessionPlan("u-1", resume=False))
            self.assertNotIn("$(cat", cmd, agent)
            self.assertIn('$(<', cmd, agent)

    def test_cmd_shim_agents_get_a_short_pointer_instead_of_the_inline_prompt(self):
        # A .cmd/.bat shim runs through cmd.exe, which rejects command lines over
        # 8191 chars ("The command line is too long"); role prompts are far larger.
        prompt_file = str(self.ctx.prompts_dir / "coder.md")
        for shim in ("C:\\nvm4w\\nodejs\\opencode.CMD", "C:\\tools\\opencode.bat"):
            with mock.patch("swarm_python.launch.shutil.which", return_value=shim):
                cmd = self.command("opencode", SessionPlan("u-1", resume=False))
            self.assertNotIn('"$(<', cmd, shim)
            self.assertIn(prompt_file, cmd.split("--prompt", 1)[1], shim)
            self.assertIn("if [ ! -s ", cmd, shim)

    def test_opencode_model_and_agent_travel_as_inline_config(self):
        # opencode 2.x's TUI rejects --model/--agent ("Unrecognized flag").
        row = RoleRow(role="coder", agent="opencode", session="swarmforge-coder", display_name="Coder",
                      worktree_name="master", worktree_path=self.root, receive_mode="task",
                      extra_args="--model opencode-go/minimax-m3 --agent build --auto",
                      workspace_id="w2", pane_id="w2:p1")
        with mock.patch("swarm_python.launch.shutil.which", return_value="/usr/bin/opencode"):
            cmd = build_launch_command(self.ctx, 1, row, SessionPlan("u-1", resume=False))
        self.assertIn(
            "OPENCODE_CONFIG_CONTENT='{\"model\":\"opencode-go/minimax-m3\",\"default_agent\":\"build\",\"permission\":\"allow\"}' "
            "/usr/bin/opencode --auto --prompt", cmd)
        self.assertNotIn("--model", cmd)
        self.assertNotIn("--agent", cmd)

    def test_opencode_without_model_sets_no_inline_config(self):
        row = RoleRow(role="coder", agent="opencode", session="swarmforge-coder", display_name="Coder",
                      worktree_name="master", worktree_path=self.root, receive_mode="task",
                      extra_args="-m=openai/gpt-5 --auto", workspace_id="w2", pane_id="w2:p1")
        with mock.patch("swarm_python.launch.shutil.which", return_value="/usr/bin/opencode"):
            cmd = build_launch_command(self.ctx, 1, row, SessionPlan("u-1", resume=False))
        self.assertIn('OPENCODE_CONFIG_CONTENT=\'{"model":"openai/gpt-5","permission":"allow"}\'', cmd)
        bare = RoleRow(role="coder", agent="opencode", session="swarmforge-coder", display_name="Coder",
                       worktree_name="master", worktree_path=self.root, receive_mode="task",
                       extra_args="", workspace_id="w2", pane_id="w2:p1")
        with mock.patch("swarm_python.launch.shutil.which", return_value="/usr/bin/opencode"):
            cmd = build_launch_command(self.ctx, 1, bare, SessionPlan("u-1", resume=False))
        self.assertNotIn("OPENCODE_CONFIG_CONTENT", cmd)

    def test_opencode_without_auto_keeps_asking_for_permissions(self):
        row = RoleRow(role="coder", agent="opencode", session="swarmforge-coder", display_name="Coder",
                      worktree_name="master", worktree_path=self.root, receive_mode="task",
                      extra_args="--model openai/gpt-5", workspace_id="w2", pane_id="w2:p1")
        with mock.patch("swarm_python.launch.shutil.which", return_value="/usr/bin/opencode"):
            cmd = build_launch_command(self.ctx, 1, row, SessionPlan("", resume=False))
        self.assertNotIn("permission", cmd)

    def test_opencode_resume_continues_the_recorded_session_with_only_the_wakeup(self):
        row = RoleRow(role="coder", agent="opencode", session="swarmforge-coder", display_name="Coder",
                      worktree_name="master", worktree_path=self.root, receive_mode="task",
                      extra_args="--model openai/gpt-5 --auto", workspace_id="w2", pane_id="w2:p1")
        with mock.patch("swarm_python.launch.shutil.which", return_value="/usr/bin/opencode"):
            cmd = build_launch_command(self.ctx, 1, row, SessionPlan("ses_abc", resume=True))
            fresh = build_launch_command(self.ctx, 1, row, SessionPlan("", resume=False))
        self.assertIn("/usr/bin/opencode --session ses_abc --auto --prompt 'You have new handoff mail.", cmd)
        self.assertIn('"permission":"allow"', cmd)
        self.assertNotIn("--session", fresh)

    def test_find_opencode_session_picks_the_newest_session_of_this_worktree_after_launch(self):
        import json as _json
        from swarm_python import sessions
        wt = str(self.root)
        listing = _json.dumps([
            {"id": "ses_other", "created": 2_000_000, "directory": "/elsewhere"},
            {"id": "ses_old", "created": 500_000, "directory": wt},
            {"id": "ses_a", "created": 1_500_000, "directory": wt},
            {"id": "ses_b", "created": 1_900_000, "directory": wt},
        ])
        done = mock.Mock(stdout=listing)
        with mock.patch("swarm_python.sessions.subprocess.run", return_value=done):
            self.assertEqual(sessions.find_opencode_session(self.root, 1000.0, "opencode"), ("ses_b", ""))
            found, reason = sessions.find_opencode_session(self.root, 5000.0, "opencode")
        self.assertIsNone(found)
        self.assertTrue(reason)

    def test_cmd_shim_detection_ignores_native_executables(self):
        for native in ("C:\\bin\\codex.EXE", "/usr/local/bin/opencode"):
            with mock.patch("swarm_python.launch.shutil.which", return_value=native):
                cmd = self.command("opencode", SessionPlan("u-1", resume=False))
            self.assertIn('--prompt "$(<', cmd, native)

    def test_fresh_launch_fails_loudly_on_empty_prompt(self):
        fresh = self.command("opencode", SessionPlan("u-1", resume=False))
        self.assertIn("if [ ! -s ", fresh)
        self.assertIn("exit 1", fresh)
        resumed = self.command("opencode", SessionPlan("u-1", resume=True))
        self.assertNotIn("if [ ! -s ", resumed)
        # codex reads the file again on a resume, so it is checked again.
        self.assertIn("if [ ! -s ", self.command("codex", SessionPlan("u-1", resume=True)))

    def test_no_plan_keeps_the_old_command(self):
        cmd = self.command("claude", None)
        self.assertNotIn("--session-id", cmd)
        self.assertNotIn("--resume", cmd)

    def kiro_command(self, plan):
        row = RoleRow(role="coder", agent="kiro-cli", session="swarmforge-coder", display_name="Coder",
                      worktree_name="master", worktree_path=self.root, receive_mode="task",
                      extra_args="--model claude-sonnet-5.5 --trust-all-tools",
                      workspace_id="w2", pane_id="w2:p1")
        return build_launch_command(self.ctx, 1, row, plan)

    def test_kiro_runs_the_role_as_an_agent_on_fresh_and_resumed_launches(self):
        (self.root / "swarmforge").mkdir()
        (self.root / "swarmforge" / "mcp.json").write_text(
            '{"mcpServers": {"docs": {"command": "docs-server"}}}', encoding="utf-8")
        cmd = self.kiro_command(SessionPlan("", resume=False))
        self.assertIn(" chat --agent swarm-role-coder --model claude-sonnet-5.5 --trust-all-tools ", cmd)
        self.assertNotIn('"$(<', cmd)
        self.assertNotIn("--resume-id", cmd)
        resumed = self.kiro_command(SessionPlan("k-1", resume=True))
        self.assertIn(" chat --resume-id k-1 --agent swarm-role-coder ", resumed)
        # It survives the bank, which cleans the swarm's own subagent files.
        agent = json.loads((self.root / ".kiro" / "agents" / "swarm-role-coder.json").read_text(encoding="utf-8"))
        self.assertEqual(agent["prompt"], f"file://{(self.ctx.prompts_dir / 'coder.md').as_posix()}")
        self.assertFalse(agent["includeMcpJson"])
        self.assertEqual(agent["mcpServers"], {"docs": {"command": "docs-server"}})

    def test_kiro_resume_continues_the_stored_session_and_keeps_trust_and_model(self):
        cmd = self.kiro_command(SessionPlan("sess_abc", resume=True))
        self.assertIn("--resume-id sess_abc ", cmd)
        self.assertIn("--trust-all-tools", cmd)
        self.assertIn("--model claude-sonnet-5.5", cmd)
        self.assertIn(RESUME_PROMPT, cmd)
        # The agent file points at the prompt, so it is checked again.
        self.assertIn("if [ ! -s ", cmd)

    def test_kiro_resume_without_a_stored_id_starts_fresh(self):
        cmd = self.kiro_command(SessionPlan("", resume=True))
        self.assertNotIn("--resume-id", cmd)
        self.assertNotIn(RESUME_PROMPT, cmd)
        self.assertIn(shell_quote(START_PROMPT), cmd)
        self.assertIn("--trust-all-tools", cmd)

    def test_kiro_plan_resumes_only_a_stored_id_of_the_same_task(self):
        self.assertEqual(plan_session("kiro-cli", "coder", "login", {}), SessionPlan("", resume=False))
        stored = {"session_id": "sess_1", "task": "login"}
        self.assertEqual(plan_session("kiro-cli", "coder", "login", stored), SessionPlan("sess_1", resume=True))
        self.assertEqual(plan_session("kiro-cli", "coder", "billing", stored), SessionPlan("", resume=False))

    def test_find_kiro_session_compares_parsed_times_and_ignores_older_sessions(self):
        launch = datetime(2026, 11, 19, 12, 0, 0, tzinfo=timezone.utc).timestamp()
        out = json.dumps([{"cwd": "x", "sessions": [
            {"sessionId": "older", "updatedAt": "2026-11-19T11:00:00.000Z"},
            {"sessionId": "mine", "updatedAt": "2026-11-19T12:00:05.500Z"},
            {"sessionId": "later", "updatedAt": "2026-11-19T12:09:00+00:00"},
            {"sessionId": "junk", "updatedAt": "not a date"},
        ], "complete": True}])
        with mock.patch("swarm_python.sessions.subprocess.run", return_value=types.SimpleNamespace(stdout=out)):
            self.assertEqual(find_kiro_session(self.root, launch, "kiro-cli"), ("later", ""))
        only_old = json.dumps([{"sessions": [{"sessionId": "older", "updatedAt": "2026-11-19T11:00:00Z"}]}])
        with mock.patch("swarm_python.sessions.subprocess.run", return_value=types.SimpleNamespace(stdout=only_old)):
            sid, reason = find_kiro_session(self.root, launch, "kiro-cli")
        self.assertIsNone(sid)
        self.assertIn("no session", reason)

    def test_find_kiro_session_reports_a_failed_lookup(self):
        with mock.patch("swarm_python.sessions.subprocess.run", side_effect=OSError("boom")):
            sid, reason = find_kiro_session(self.root, 0, "kiro-cli")
        self.assertIsNone(sid)
        self.assertIn("lookup failed", reason)

    def test_every_launch_records_the_agent_exit_code(self):
        for index in (0, 1):
            cmd = self.claude_cmd(index)
            self.assertIn("exit_code=$?", cmd)
            self.assertIn("coder-agent.log", cmd)
            self.assertIn("agent-exit role=coder exit_code=", cmd)
            self.assertEqual(cmd.count("exit_code=$?"), 1)
            self.assertTrue(cmd.endswith("; exit $exit_code"))

    def launch_as(self, os_name):
        class FakeOs:
            name = os_name
            def __getattr__(self, attr):
                return getattr(os, attr)
        with mock.patch("swarm_python.launch.os", FakeOs()):
            return self.claude_cmd(0)

    def test_windows_launch_writes_bash_wrappers_and_puts_script_dir_first(self):
        cmd = self.launch_as("nt")
        bin_dir = self.ctx.state_dir / "bin" / "coder"
        entries = [shell_quote(to_msys_path(p)) for p in (
            SCRIPTS, bin_dir, self.root / ".swarmforge" / "toolchain" / "bin")]
        self.assertIn("export PATH=" + ":".join(entries) + f":$PATH:{shell_quote(to_msys_path(self.root))} &&", cmd)
        for name in HELPER_NAMES:
            body = (bin_dir / name).read_text(encoding="utf-8")
            target = shell_quote(to_msys_path(SCRIPTS / f"{name}.sh"))
            self.assertEqual(body, f'#!/usr/bin/env bash\nexec "${{BASH:-bash}}" {target} "$@"\n')
            self.assertTrue((SCRIPTS / f"{name}.sh").is_file(), name)

    def test_posix_launch_keeps_wrappers_first_and_execs_the_script(self):
        cmd = self.launch_as("posix")
        bin_dir = self.ctx.state_dir / "bin" / "coder"
        self.assertIn(f"export PATH={shell_quote(str(bin_dir))}:{shell_quote(str(SCRIPTS))}:", cmd)
        for name in HELPER_NAMES:
            body = (bin_dir / name).read_text(encoding="utf-8")
            self.assertEqual(body, f'#!/usr/bin/env bash\nexec {shell_quote(str(SCRIPTS / (name + ".sh")))} "$@"\n')

    def test_msys_path_conversion(self):
        self.assertEqual(to_msys_path("C:\\dev\\x y\\a.sh"), "/c/dev/x y/a.sh")
        self.assertEqual(to_msys_path("/usr/bin/a"), "/usr/bin/a")
        self.assertEqual(to_msys_path("D:\\it's\\a.sh"), "/d/it's/a.sh")

    def test_windows_wrapper_resolves_and_runs_in_git_bash(self):
        bash = GIT_BASH
        if os.name != "nt" or not bash:
            self.skipTest("needs Windows with Git Bash")
        marker_dir = self.root / "scripts_under_test"
        marker_dir.mkdir()
        (marker_dir / "ready_for_next.sh").write_text(
            '#!/usr/bin/env bash\necho "MARKER:$1"\n', encoding="utf-8", newline="\n")
        bin_dir = self.root / "wrapper_bin"
        from swarm_python.launch import write_posix_helper_wrappers
        write_posix_helper_wrappers(bin_dir, marker_dir, run_with_bash=True)
        script = (f"export PATH={shell_quote(to_msys_path(bin_dir))}:/usr/bin:/bin; "
                  "command -v ready_for_next >/dev/null || { echo NOTFOUND; exit 3; }; "
                  "ready_for_next hello")
        result = subprocess.run([str(bash), "-c", script], capture_output=True, text=True, timeout=60)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("MARKER:hello", result.stdout)

    def test_wrapper_rewrite_is_skipped_when_identical(self):
        from swarm_python.launch import write_posix_helper_wrappers
        bin_dir = self.root / "wb"
        write_posix_helper_wrappers(bin_dir, SCRIPTS, run_with_bash=True)
        first = {n: (bin_dir / n).stat().st_mtime_ns for n in HELPER_NAMES}
        write_posix_helper_wrappers(bin_dir, SCRIPTS, run_with_bash=True)
        self.assertEqual(first, {n: (bin_dir / n).stat().st_mtime_ns for n in HELPER_NAMES})
        write_posix_helper_wrappers(bin_dir, self.root, run_with_bash=True)
        self.assertIn(to_msys_path(self.root), (bin_dir / "ready_for_next").read_text(encoding="utf-8"))
        self.assertEqual(sorted(p.name for p in bin_dir.iterdir()), sorted(HELPER_NAMES))

    def test_launch_script_is_valid_bash_for_every_role(self):
        # The script runs under whatever `bash` is on PATH, including the
        # bash 3.2 macOS ships: it must parse (no zsh `&!`) for every role.
        bash = self.bash or "bash"
        for index in (0, 1):
            cmd = self.claude_cmd(index)
            self.assertNotIn("&!", cmd)
            result = subprocess.run([bash, "-n", "-c", cmd], capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)

    def claude_cmd(self, index):
        row = RoleRow(role="coder", agent="claude", session="swarmforge-coder", display_name="Coder",
                      worktree_name="master", worktree_path=self.root, receive_mode="task",
                      extra_args=None, workspace_id="w2", pane_id="w2:p1")
        return build_launch_command(self.ctx, index, row, None)

    def test_the_script_exits_with_the_agent_status_for_every_role(self):
        bash = self.bash
        if not bash:
            self.skipTest("bash not available")
        for index in (0, 1):
            tail = self.claude_cmd(index)
            tail = tail[tail.index("; exit_code=$?"):]
            # Never run the real cleanup script from a unit test.
            tail = tail.replace(shell_quote(str(SCRIPTS / "swarm-cleanup.sh")), "true")
            result = subprocess.run([bash, "-c", f"(exit 7){tail}"], capture_output=True, text=True,
                                    encoding="utf-8", errors="replace", timeout=30)
            self.assertEqual(result.returncode, 7, (index, result.stderr))
            log = (self.root / ".swarmforge" / "logs" / "coder-agent.log").read_text(encoding="utf-8")
            self.assertIn("exit_code=7", log)

    def test_only_a_specifier_that_failed_to_start_leaves_the_swarm_up(self):
        bash = self.bash
        if not bash:
            self.skipTest("bash not available")
        cases = [(1, 0, False), (0, 0, True), (130, 0, True), (1, 61, True)]
        for code, seconds, cleans in cases:
            marker = self.root / f"cleaned-{code}-{seconds}"
            fake = self.root / "cleanup.sh"
            fake.write_text(f"#!/usr/bin/env bash\ntouch {shell_quote(to_msys_path(marker))}\n",
                            encoding="utf-8", newline="\n")
            fake.chmod(0o755)
            tail = self.claude_cmd(0)
            tail = tail[tail.index("; exit_code=$?"):]
            tail = tail.replace(shell_quote(str(SCRIPTS / "swarm-cleanup.sh")), shell_quote(to_msys_path(fake)))
            # `wait` for the background cleanup before looking for its marker.
            tail = tail.replace("; exit $exit_code", "; wait; exit $exit_code")
            result = subprocess.run([bash, "-c", f"SECONDS={seconds}; (exit {code}){tail}"],
                                    capture_output=True, text=True, timeout=30)
            self.assertEqual(result.returncode, code, result.stderr)
            self.assertEqual(marker.exists(), cleans, (code, seconds))


class ClaudeSessionSavedTest(unittest.TestCase):
    def test_only_a_written_conversation_counts_as_saved(self):
        with tempfile.TemporaryDirectory() as d:
            config = Path(d)
            self.assertTrue(claude_session_saved("a", config))  # unknown layout: never drop a session
            project = config / "projects" / "-some-worktree"
            project.mkdir(parents=True)
            self.assertFalse(claude_session_saved("a", config))
            (project / "a.jsonl").write_text("{}\n", encoding="utf-8")
            self.assertTrue(claude_session_saved("a", config))


class DeliveryTest(unittest.TestCase):
    def test_only_running_recipients_get_a_wake_up(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            roles = {
                name: {"worktree-path": str(root / name), "pane-id": f"{name}:p1"}
                for name in ("specifier", "coder", "reviewer")
            }
            outbox = root / "specifier" / ".swarmforge" / "handoffs" / "outbox"
            outbox.mkdir(parents=True)
            msg = outbox / "m.handoff"
            msg.write_text("to: coder,reviewer\ntask: login\n\nbody\n", encoding="utf-8")
            woken, sent = [], []
            original = handoffd.notify
            handoffd.notify = lambda session, pane: woken.append(pane)
            try:
                handoffd.deliver(
                    roles, "s", "specifier", msg, root / "log", root / "daemon",
                    is_running=lambda role: role == "reviewer",
                    on_sent=lambda sender, task: sent.append((sender, task)),
                )
            finally:
                handoffd.notify = original
            self.assertEqual(woken, ["reviewer:p1"])
            self.assertEqual(sent, [("specifier", "login")])
            self.assertTrue((root / "coder/.swarmforge/handoffs/inbox/new/m.handoff").exists())


    def test_the_local_acceptance_suite_travels_with_the_handoff(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            roles = {
                name: {"worktree-path": str(root / name), "pane-id": f"{name}:p1"}
                for name in ("coder", "reviewer")
            }
            suite = root / "coder" / ".swarmforge" / "acceptance" / "features"
            suite.mkdir(parents=True)
            (suite / "login.feature").write_text("Feature: login\n", encoding="utf-8")
            outbox = root / "coder" / ".swarmforge" / "handoffs" / "outbox"
            outbox.mkdir(parents=True)
            msg = outbox / "m.handoff"
            msg.write_text("to: reviewer\ntask: login\n\nbody\n", encoding="utf-8")
            original = handoffd.notify
            handoffd.notify = lambda session, pane: None
            try:
                handoffd.deliver(roles, "s", "coder", msg, root / "log", root / "daemon")
            finally:
                handoffd.notify = original
            copied = root / "reviewer" / ".swarmforge" / "acceptance" / "features" / "login.feature"
            self.assertEqual(copied.read_text(encoding="utf-8"), "Feature: login\n")

    def test_every_delivery_is_recorded_and_a_broken_record_never_blocks_it(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            roles = {n: {"worktree-path": str(root / n), "pane-id": f"{n}:p1"} for n in ("coder", "reviewer")}
            outbox = root / "coder" / ".swarmforge" / "handoffs" / "outbox"
            outbox.mkdir(parents=True)
            recorded = []

            def broken(*args):
                recorded.append(args)
                raise OSError("disk full")
            original = handoffd.notify
            handoffd.notify = lambda session, pane: None
            try:
                msg = outbox / "m.handoff"
                msg.write_text("to: reviewer\ntype: git_handoff\ntask: login\n\n## Cambios\n- a\n", encoding="utf-8")
                handoffd.deliver(roles, "s", "coder", msg, root / "log", root / "daemon", record=broken)
            finally:
                handoffd.notify = original
            self.assertEqual(recorded[0][0], "coder")
            self.assertEqual(recorded[0][2], ["reviewer"])
            self.assertIn("## Cambios", recorded[0][3])
            self.assertTrue((root / "reviewer/.swarmforge/handoffs/inbox/new/m.handoff").exists())

if __name__ == "__main__":
    unittest.main()
