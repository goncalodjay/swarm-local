"""Numbered role delivery, prompt context, and mailbox isolation."""
import contextlib
import io
import os
import shutil
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

from test_lanes_plan import LanePlanCase, SCRIPTS, slice_

from swarm_python import agent_state, plan_lanes, scheduler
from test_scheduler import FakeHerdr
from swarm_python.config import parse_config
from swarm_python.entrypoints import done_with_current, ready_for_next, swarm_handoff
from swarm_python.git_ops import sync_worktree_scripts
from swarm_python.handoff.format import body, header_field
from swarm_python.handoff.validate import USAGE as VALIDATION_USAGE
from swarm_python.launch import build_launch_command, write_launch_script
from swarm_python.paths import build_context
from swarm_python.sessions import SessionPlan


class LaneRuntimeTests(LanePlanCase):
    def setUp(self):
        super().setUp()
        self.addCleanup(os.chdir, Path.cwd())
        self.ctx = build_context(self.root, SCRIPTS)
        self.ctx.constitution_file.write_text("Shared constitution", encoding="utf-8")
        self.ctx.roles_dir.mkdir()
        for kind in ("specifier", "coder", "reviewer"):
            (self.ctx.roles_dir / f"{kind}.prompt").write_text(f"The {kind} instructions")
        self.ctx.prompts_dir.mkdir()
        self.rows = {row.role: row for row in parse_config(self.ctx)}
        self.roles_file.write_text("".join(
            f"{role}\t{row.worktree_name}\t{row.worktree_path}\t{row.session}\t{row.display_name}\t{row.agent}\ttask\n"
            for role, row in self.rows.items()
        ))
        self.wave = self.root / ".worktrees" / "wave-2"
        for path in (self.wave, *(r.worktree_path for r in self.rows.values())):
            path.mkdir(parents=True, exist_ok=True)
        env = mock.patch.dict(os.environ, {"SWARMFORGE_PLAN_DIR": str(self.plan_dir)})
        env.start()
        self.addCleanup(env.stop)
        git_root = mock.patch("swarm_python.handoff.project._git_root_or_common", return_value=self.root)
        git_root.start()
        self.addCleanup(git_root.stop)
        os.chdir(self.root)

    def mailbox(self, role):
        return self.rows[role].worktree_path / ".swarmforge" / "handoffs"

    def invoke(self, entry, role, *args, **env):
        out, err = io.StringIO(), io.StringIO()
        with (mock.patch.dict(os.environ, {"SWARMFORGE_ROLE": role, **env}),
              mock.patch.object(sys, "argv", [entry.__name__, *args]),
              contextlib.redirect_stdout(out), contextlib.redirect_stderr(err)):
            try:
                entry.main()
            except SystemExit as e:
                return e.code, out.getvalue(), err.getvalue()
        return 0, out.getvalue(), err.getvalue()

    def draft(self, recipient, task="base", **headers):
        path = self.root / "draft.txt"
        fields = {"type": "git_handoff", "to": recipient, "priority": "50", "task": task,
                  "commit": "abcdef0123", **headers}
        path.write_text("".join(f"{k}: {v}\n" for k, v in fields.items()) + "\n## Changes\n- tests\n")
        return path

    def reserve(self, audit="focused"):
        self.write_plan([slice_("base", security_audit=audit), slice_("other")])
        plan_lanes.assign_feature(self.plan_dir, "base", 2, base_commit="0123456789abcdef" * 2)

    def test_numbered_launch_embeds_only_its_own_slice(self):
        self.reserve()
        row = self.rows["coder-2"]
        prompts = row.worktree_path / "swarmforge" / "roles"
        prompts.mkdir(parents=True)
        (prompts.parent / "constitution.prompt").write_text("Shared constitution")
        (prompts / "coder.prompt").write_text("The coder instructions")
        (prompts / "reviewer.prompt").write_text("The reviewer instructions")
        session = SessionPlan("", False, plan_id="checkout", task="base")
        cmd = build_launch_command(self.ctx, 3, row, session)
        prompt = (self.ctx.prompts_dir / "coder-2.md").read_text()
        for text in ("Shared constitution", "The coder instructions", "overview", "# base"):
            self.assertIn(text, prompt)
        self.assertNotIn("The reviewer instructions", prompt)
        self.assertNotIn("# other", prompt)
        self.assertIn("SWARMFORGE_PLAN_ID=checkout", cmd)
        self.assertIn("SWARMFORGE_SLICE=base", cmd)

    def test_numbered_role_does_not_launch_on_a_draft_plan(self):
        self.write_plan([slice_("base", status="coding", lane=2, worktree="wave-2")], status="draft")
        row = self.rows["coder-2"]
        with self.assertRaisesRegex(swarm_handoff.planlib.PlanError, r"^The lane plan is not approved\.$"):
            build_launch_command(self.ctx, 3, row, SessionPlan("test-session", False, "checkout", "base"))
        self.assertFalse((self.ctx.prompts_dir / "coder-2.md").exists())

    @unittest.skipUnless(os.name != "nt" and shutil.which("bash") and shutil.which("git"),
                         "requires POSIX bash and git")
    def test_installed_numbered_launch_reads_the_generated_prompt_and_mailbox(self):
        self.reserve()
        subprocess.run(["git", "init", "-q", str(self.root)], check=True, capture_output=True, timeout=10)
        (self.wave / ".git").write_text(f"gitdir: {self.root / '.git'}\n")
        scripts = self.ctx.swarm_forge_dir / "scripts"
        shutil.copytree(SCRIPTS, scripts, ignore=shutil.ignore_patterns("__pycache__"))
        ctx = build_context(self.root, scripts)
        ctx.sessions_file.touch()
        ctx.herdr_session_file.touch()
        row = self.rows["coder-2"]
        sync_worktree_scripts(scripts, ctx.state_dir, [row], ctx.sessions_file, ctx.roles_file,
                              ctx.herdr_session_file)
        new = self.mailbox(row.role) / "inbox" / "new"
        new.mkdir(parents=True)
        (new / "50_1.handoff").write_text(
            f"from: swarmforge\npriority: 50\ntype: git_handoff\nplan_id: checkout\ntask: base\n\n"
            f"work_in {self.wave} 0123456789\n"
        )
        stub = self.root / "pi-stub"
        stub.write_text(
            '#!/usr/bin/env bash\n'
            'printf "%s %s %s %s %s\\n" "$PWD" "$SWARMFORGE_ROLE" "$SWARMFORGE_LANE" '
            '"$SWARMFORGE_PORT_BASE" "$SWARMFORGE_PLAN_ID/$SWARMFORGE_SLICE"\n'
            'while [ "$#" -gt 1 ]; do\n'
            '  if [ "$1" = --append-system-prompt ]; then printf "%s\\n" "$2"; cat "$2"; shift; fi\n'
            '  shift\n'
            'done\n'
            'cd "$SWARMFORGE_PROJECT_ROOT/.worktrees/wave-$SWARMFORGE_LANE" && ready_for_next\n'
        )
        stub.chmod(0o755)
        with mock.patch("swarm_python.launch.shutil.which", return_value=str(stub)):
            command = build_launch_command(ctx, 3, row, SessionPlan("test-session", False, "checkout", "base"))
        script = write_launch_script(ctx, row.role, command)
        result = subprocess.run(["bash", str(script)], capture_output=True, text=True, timeout=10)
        self.assertEqual((result.returncode, result.stderr), (0, ""))
        lines = result.stdout.splitlines()
        self.assertEqual(lines[0], f"{row.worktree_path} coder-2 2 4200 checkout/base")
        self.assertEqual(lines[1], str(ctx.prompts_dir / "coder-2.md"))
        for expected in ("Shared constitution", "The coder instructions", "overview", "# base"):
            self.assertIn(expected, lines)
        self.assertNotIn("The reviewer instructions", lines)
        self.assertNotIn("# other", lines)
        self.assertIn(f"TASK: {new.parent / 'in_process' / '50_1.handoff'}", lines)
        self.assertIn(f"work_in {self.wave} 0123456789", lines)

    def test_ready_for_next_does_not_dequeue_another_plan_in_an_old_session(self):
        box = self.mailbox("coder-2") / "inbox" / "new"
        box.mkdir(parents=True)
        path = box / "50_1.handoff"
        content = "plan_id: newer\ntask: base\ntype: git_handoff\n\nwork_in wave-2 abcdef0123\n"
        path.write_text(content)
        os.chdir(self.rows["coder-2"].worktree_path)
        result = self.invoke(ready_for_next, "coder-2", SWARMFORGE_PLAN_ID="older", SWARMFORGE_SLICE="base")
        self.assertEqual(result, (0, "NO_TASK\n", ""))
        self.assertEqual(path.read_text(), content)
        self.assertEqual(list((box.parent / "in_process").iterdir()), [])

    def test_bound_batch_role_dequeues_only_mail_for_its_slice(self):
        roles = self.roles_file.read_text().splitlines()
        self.roles_file.write_text("\n".join(line.removesuffix("task") + "batch" if line.startswith("coder-2\t")
                                            else line for line in roles) + "\n")
        inbox = self.mailbox("coder-2") / "inbox"
        box = inbox / "new"
        box.mkdir(parents=True)
        old, own = box / "50_1.handoff", box / "50_2.handoff"
        content = "plan_id: older\ntype: note\nlane-2-task: base\n\nPrevious clarification\n"
        old.write_text(content)
        own.write_text("plan_id: checkout\ntype: note\nlane-2-task: base\n\nUse 4200.\n")
        os.chdir(self.wave)
        code, out, err = self.invoke(ready_for_next, "coder-2", SWARMFORGE_PLAN_ID="checkout", SWARMFORGE_SLICE="base")
        self.assertEqual((code, err), (0, ""))
        batch, = (inbox / "in_process").iterdir()
        self.assertEqual(out, f"BATCH: {batch}\nCOUNT: 1\nPRIORITY: 50\n\nBATCH_ITEM: 1\n"
                         f"TASK: {batch / own.name}\nFROM: unknown\nTYPE: note\nPRIORITY: 50\nPAYLOAD:\nUse 4200.\n")
        self.assertEqual(old.read_text(), content)
        self.assertEqual([path.name for path in batch.iterdir()], [own.name])
        self.assertFalse(own.exists())

    def test_same_git_base_does_not_bind_untagged_mail_to_the_current_plan(self):
        self.reserve()
        inbox = self.mailbox("coder-2") / "inbox"
        box = inbox / "new"
        box.mkdir(parents=True)
        path = box / "50_1.handoff"
        content = "from: swarmforge\ntask: base\ncommit: 0123456789\ntype: git_handoff\n\nwork_in wave-2 0123456789\n"
        path.write_text(content)
        os.chdir(self.wave)
        result = self.invoke(ready_for_next, "coder-2", SWARMFORGE_PLAN_ID="checkout", SWARMFORGE_SLICE="base")
        self.assertEqual(result, (0, "NO_TASK\n", ""))
        self.assertEqual(path.read_text(), content)
        self.assertEqual(list((inbox / "in_process").iterdir()), [])

    def test_numbered_role_reads_user_answer_without_completing_git_work(self):
        self.reserve()
        inbox = self.mailbox("coder-2") / "inbox"
        for sub in ("new", "in_process"):
            (inbox / sub).mkdir(parents=True)
        work = inbox / "in_process" / "50_1.handoff"
        work.write_text("plan_id: checkout\ntask: base\ntype: git_handoff\n\nwork_in wave-2 abcdef0123\n")
        note = inbox / "new" / "50_2.handoff"
        note.write_text("plan_id: checkout\nlane-2-task: base\ntype: note\nfrom: specifier\n\nUse 4200.\n")
        original = work.read_text()
        os.chdir(self.wave)
        code, out, err = self.invoke(ready_for_next, "coder-2", SWARMFORGE_PLAN_ID="checkout", SWARMFORGE_SLICE="base")
        target = inbox / "completed" / note.name
        self.assertEqual((code, out, err), (0, f"TASK: {target}\nFROM: specifier\nTYPE: note\n"
                         "PRIORITY: 50\nPAYLOAD:\nUse 4200.\n", ""))
        self.assertEqual(work.read_text(), original)
        self.assertFalse(note.exists())
        self.assertTrue(header_field(target, "completed_at"))

    def test_coder_handoff_adds_metrics_security_and_the_plan_id(self):
        self.reserve()
        draft = self.draft("reviewer-2")
        os.chdir(self.wave)
        metrics = {"prod_lines": 401, "files_total": 1, "outside_allowed": []}
        with (mock.patch("swarm_python.handoff.validate.canonical_commit", return_value=("abcdef0123", None)),
              mock.patch("swarm_python.plan.compute_metrics", return_value=metrics),
              mock.patch("swarm_python.plan.descends_from", return_value=True)):
            code, out, err = self.invoke(swarm_handoff, "coder-2", str(draft))
        self.assertEqual(code, 0)
        queued, = (self.mailbox("coder-2") / "outbox").glob("*.handoff")
        self.assertEqual(out, f"HANDOFF QUEUED: {queued}\n")
        self.assertEqual(err, swarm_handoff.planlib.plan_check_text(metrics) + "\n")
        self.assertFalse(draft.exists())
        self.assertEqual(header_field(queued, "plan_id"), "checkout")
        self.assertIn(f"work_in {self.wave} abcdef0123", body(queued))
        self.assertIn("SECURITY_AUDIT: focused", body(queued))
        self.assertEqual(self.feature("base")["metrics"], metrics)
        self.assertEqual(self.feature("base")["status"], "review")

    def test_reviewer_pass_preserves_the_full_audit_guard(self):
        self.reserve(audit="full")
        plan_lanes.apply_transition(self.plan_dir, "coder-2", ["reviewer-2"], "base")
        draft = self.draft("specifier", verdict="pass")
        before = self.load()
        os.chdir(self.wave)
        with mock.patch("swarm_python.handoff.validate.canonical_commit", return_value=("abcdef0123", None)):
            code, out, err = self.invoke(swarm_handoff, "reviewer-2", str(draft))
        self.assertEqual((code, out), (2, ""))
        self.assertIn("requires the full security audit", err)
        self.assertTrue(draft.exists())
        self.assertFalse(self.mailbox("reviewer-2").exists())
        self.assertEqual(self.load(), before)

    def test_lane_note_without_a_plan_is_rejected_without_creating_mail(self):
        draft = self.root / "draft.txt"
        draft.write_text("type: note\nto: coder-2\npriority: 50\nmessage: Clarification\n")
        seq = self.mailbox("specifier") / "sequence"
        code, out, err = self.invoke(swarm_handoff, "specifier", str(draft))
        self.assertEqual((code, out), (2, ""))
        reason = f"No feature plan found at {self.plan_dir / 'plan.json'}."
        self.assertEqual(err, f"HANDOFF INVALID: {draft}\nReason: {reason}\n\nErrors:\n- {reason}\n\n"
                         + VALIDATION_USAGE + "\n")
        self.assertTrue(draft.exists())
        self.assertFalse(seq.exists())
        self.assertFalse(self.mailbox("specifier").exists())

    def test_custom_role_cannot_enqueue_git_work_on_a_lane(self):
        self.reserve()
        with self.roles_file.open("a", encoding="utf-8") as roles:
            roles.write(f"helper\tmaster\t{self.root}\tswarmforge-helper\tHelper\tpi\ttask\n")
        draft = self.draft("reviewer-2")
        before = self.load()
        seq = self.mailbox("specifier") / "sequence"
        with mock.patch("swarm_python.handoff.validate.canonical_commit", return_value=("abcdef0123", None)):
            code, out, err = self.invoke(swarm_handoff, "helper", str(draft))
        reason = "Role 'helper' may not hand off to lane role 'reviewer-2'."
        self.assertEqual((code, out, err), (2, "", f"HANDOFF INVALID: {draft}\nReason: {reason}\n\nErrors:\n"
                         f"- {reason}\n\n" + VALIDATION_USAGE + "\n"))
        self.assertTrue(draft.exists())
        self.assertFalse(seq.exists())
        self.assertFalse(self.mailbox("specifier").exists())
        self.assertEqual(self.load(), before)

    def test_numbered_role_cannot_read_another_roles_mailbox(self):
        inbox = self.mailbox("reviewer-2") / "inbox"
        box = inbox / "new"
        box.mkdir(parents=True)
        path = box / "50_1.handoff"
        content = "plan_id: checkout\ntask: base\ntype: git_handoff\n\nwork_in wave-2 abcdef0123\n"
        path.write_text(content)
        os.chdir(self.rows["reviewer-2"].worktree_path)
        result = self.invoke(ready_for_next, "coder-2", SWARMFORGE_PLAN_ID="checkout", SWARMFORGE_SLICE="base")
        self.assertEqual(result, (2, "", "Role 'coder-2' must use its own mailbox or worktree wave-2.\n"))
        self.assertEqual(path.read_text(), content)
        self.assertFalse((inbox / "in_process").exists())

    def test_scheduler_launches_current_mail_behind_obsolete_heads(self):
        for kind, status in (("coder", "coding"), ("reviewer", "review")):
            role = f"{kind}-2"
            row = self.rows[role]
            row.pane_id = role
            for label, stale_headers in (
                ("previous plan", "plan_id: closed-plan\ntask: base\ntype: git_handoff\n"),
                ("untagged", "task: base\ntype: git_handoff\n"),
                ("released slice", "plan_id: checkout\nlane-2-task: other\ntype: note\n"),
                ("wrong recipient", "plan_id: checkout\ntask: base\ntype: git_handoff\nrecipient: specifier\n"),
            ):
                with self.subTest(role=role, head=label):
                    self.write_plan([
                        slice_("other", status="awaiting_merge", lane=2, worktree="wave-2", pr_url="https://example.test/pr/1"),
                        slice_("base", status=status, lane=2, worktree="wave-2"),
                    ])
                    box = self.mailbox(role) / "inbox" / "new"
                    box.mkdir(parents=True, exist_ok=True)
                    old, own = box / "50_1.handoff", box / "50_2.handoff"
                    stale = stale_headers + "\nNot for this conversation.\n"
                    old.write_text(stale)
                    valid = (f"to: {role}\nfrom: specifier\nplan_id: checkout\nlane-2-task: base\n"
                             "type: note\n\nCurrent clarification.\n")
                    own.write_text(valid)
                    launches, logs = [], []

                    def launch(index, row, session):
                        build_launch_command(self.ctx, index, row, session)
                        launches.append((row.role, session.plan_id, session.task, session.resume))

                    state = agent_state.initial_state([role])
                    state[role]["status"] = "parked"
                    sched = scheduler.Scheduler([row], FakeHerdr(), launch, lambda *parts: logs.append(parts))
                    sched.tick(state)
                    self.assertEqual((state[role]["status"], launches, logs), (
                        "running", [(role, "checkout", "base", False)], [("launching", role, "task=base", "fresh")],
                    ))
                    self.assertEqual((old.read_text(), own.read_text()), (stale, valid))
                    os.chdir(row.worktree_path)
                    try:
                        target = box.parent / "in_process" / own.name
                        self.assertEqual(self.invoke(ready_for_next, role, SWARMFORGE_PLAN_ID="checkout",
                                                     SWARMFORGE_SLICE="base"), (
                            0, f"TASK: {target}\nFROM: specifier\nTYPE: note\nPRIORITY: 50\nPAYLOAD:\nCurrent clarification.\n", "",
                        ))
                        self.assertEqual(old.read_text(), stale)
                        self.assertFalse(own.exists())
                        self.assertEqual(list(target.parent.iterdir()), [target])
                        target.unlink()
                    finally:
                        os.chdir(self.root)

    def current_lane_mail(self, role="coder-2"):
        box = self.mailbox(role)
        for sub in ("inbox/new", "inbox/in_process", "inbox/completed", "outbox", "sent"):
            (box / sub).mkdir(parents=True)
        (box / "sequence").write_text("4\n")
        mail = box / "inbox/in_process/50_2.handoff"
        mail.write_text(f"to: {role}\nplan_id: checkout\ntask: base\ntype: git_handoff\n"
                        "dequeued_at: 2026-01-01T00:00:00Z\n\nwork_in wave-2 abcdef0123\n")
        return box, mail

    def mailbox_contents(self, box):
        return {p.relative_to(box): p.read_bytes() for p in box.rglob("*") if p.is_file()}

    def test_stale_sessions_cannot_complete_current_mail_even_without_reply(self):
        self.reserve()
        box, _ = self.current_lane_mail()
        before = self.mailbox_contents(box)
        os.chdir(self.wave)
        for plan, task in (("closed-plan", "base"), ("checkout", "other"), ("", "base")):
            with self.subTest(plan=plan, task=task):
                self.assertEqual(self.invoke(done_with_current, "coder-2", "--no-reply",
                                             SWARMFORGE_PLAN_ID=plan, SWARMFORGE_SLICE=task), (
                    2, "", "STALE_LANE_SESSION: current mail does not belong to this lane session. Nothing was completed.\n",
                ))
                self.assertEqual(self.mailbox_contents(box), before)

    def test_reply_must_match_plan_slice_and_sender(self):
        self.reserve()
        box, _ = self.current_lane_mail()
        os.chdir(self.wave)
        reply = box / "sent/50_reply.handoff"
        for plan, task, sender in (("closed-plan", "base", "coder-2"), ("checkout", "other", "coder-2"),
                                   ("checkout", "base", "reviewer-2")):
            with self.subTest(plan=plan, task=task, sender=sender):
                reply.write_text(f"from: {sender}\nto: reviewer-2\nplan_id: {plan}\ntask: {task}\n"
                                 "type: git_handoff\ncreated_at: 2026-02-01T00:00:00Z\n\nReply\n")
                before = self.mailbox_contents(box)
                self.assertEqual(self.invoke(done_with_current, "coder-2", SWARMFORGE_PLAN_ID="checkout",
                                             SWARMFORGE_SLICE="base"), (
                    2, "", "REPLY_REQUIRED: you have not sent a handoff for 'base' since you picked it up. Nothing was completed.\n"
                    "Send your git_handoff (to reviewer-2 or specifier) with swarm_handoff first, then run done_with_current again.\n"
                    "If this step legitimately ends without a reply, run: done_with_current --no-reply\n",
                ))
                self.assertEqual(self.mailbox_contents(box), before)

    def test_stale_or_unbound_handoffs_cannot_tag_current_slice(self):
        self.reserve()
        box, _ = self.current_lane_mail()
        before, plan_before = self.mailbox_contents(box), self.load()
        os.chdir(self.wave)
        for plan, task in (("closed-plan", "base"), ("checkout", "other"), ("", "base"), ("", "")):
            with self.subTest(plan=plan, task=task):
                draft = self.draft("reviewer-2")
                contents = draft.read_bytes()
                with (mock.patch("swarm_python.handoff.validate.canonical_commit", return_value=("abcdef0123", None)),
                      mock.patch("swarm_python.plan.compute_metrics", return_value={"prod_lines": 401, "files_total": 1, "outside_allowed": []}),
                      mock.patch("swarm_python.plan.descends_from", return_value=True)):
                    result = self.invoke(swarm_handoff, "coder-2", str(draft),
                                         SWARMFORGE_PLAN_ID=plan, SWARMFORGE_SLICE=task)
                reason = "This lane session belongs to a different plan or slice."
                self.assertEqual(result, (2, "", f"HANDOFF INVALID: {draft}\nReason: {reason}\n\nErrors:\n"
                                                f"- {reason}\n\n{VALIDATION_USAGE}\n"))
                self.assertEqual(draft.read_bytes(), contents)
                self.assertEqual(self.mailbox_contents(box), before)
                self.assertEqual(self.load(), plan_before)

    def test_scheduler_and_ready_for_next_skip_same_plan_prior_slice_mail(self):
        self.write_plan([
            slice_("prior", status="awaiting_merge", lane=2, worktree="wave-2",
                   pr_url="https://example.test/pr/1"),
            slice_("base", status="coding", lane=2, worktree="wave-2"),
        ])
        row = self.rows["coder-2"]
        row.pane_id = "coder-2"
        box = self.mailbox("coder-2") / "inbox" / "new"
        box.mkdir(parents=True)
        prior = box / "50_0_prior.handoff"
        prior_text = ("to: coder-2\nfrom: reviewer-2\nplan_id: checkout\ntask: prior\n"
                      "type: git_handoff\n\nOld slice reply.\n")
        prior.write_text(prior_text)
        own = box / "50_2_current.handoff"
        own.write_text("to: coder-2\nfrom: specifier\nplan_id: checkout\nlane-2-task: base\n"
                       "type: note\n\nCurrent answer.\n")
        launches = []

        def launch(index, role_row, session):
            build_launch_command(self.ctx, index, role_row, session)
            launches.append(session)

        state = agent_state.initial_state(["coder-2"])
        sched = scheduler.Scheduler([row], FakeHerdr(), launch, lambda *parts: None)
        sched.tick(state)
        self.assertEqual([(s.plan_id, s.task) for s in launches], [("checkout", "base")])

        os.chdir(row.worktree_path)
        code, out, err = self.invoke(ready_for_next, "coder-2", SWARMFORGE_PLAN_ID="checkout",
                                     SWARMFORGE_SLICE="base")
        self.assertEqual((code, err), (0, ""))
        target = box.parent / "in_process" / own.name
        self.assertTrue(out.startswith(f"TASK: {target}\n"))
        self.assertEqual(prior.read_text(), prior_text)
        self.assertFalse(own.exists())

    def test_scheduler_does_not_launch_on_only_prior_or_untagged_mail(self):
        self.write_plan([
            slice_("prior", status="awaiting_merge", lane=2, worktree="wave-2",
                   pr_url="https://example.test/pr/1"),
            slice_("base", status="coding", lane=2, worktree="wave-2"),
        ])
        row = self.rows["coder-2"]
        row.pane_id = "coder-2"
        box = self.mailbox("coder-2") / "inbox" / "new"
        box.mkdir(parents=True)
        files = {
            "50_1_prior.handoff": "to: coder-2\nplan_id: checkout\ntask: prior\ntype: git_handoff\n\nPrior.\n",
            "50_2_untagged.handoff": "to: coder-2\ntask: base\ntype: git_handoff\n\nUntagged.\n",
        }
        for name, text in files.items():
            (box / name).write_text(text)
        launches = []
        state = agent_state.initial_state(["coder-2"])
        sched = scheduler.Scheduler([row], FakeHerdr(), lambda *args: launches.append(args),
                                    lambda *parts: None)
        sched.tick(state)
        self.assertEqual(launches, [])
        self.assertEqual(state["coder-2"]["status"], "parked")
        self.assertEqual({p.name: p.read_text() for p in box.iterdir()}, files)

    def test_unbound_lane_session_cannot_dequeue_or_complete_a_batch(self):
        roles = self.roles_file.read_text().splitlines()
        self.roles_file.write_text("\n".join(line.removesuffix("task") + "batch" if line.startswith("coder-2\t")
                                            else line for line in roles) + "\n")
        inbox = self.mailbox("coder-2") / "inbox"
        box = inbox / "new"
        box.mkdir(parents=True)
        pending = box / "50_1.handoff"
        pending.write_text("to: coder-2\nplan_id: checkout\nlane-2-task: base\ntype: note\n\nAnswer\n")
        os.chdir(self.wave)
        self.assertEqual(self.invoke(ready_for_next, "coder-2"), (0, "NO_TASK\n", ""))
        self.assertTrue(pending.exists())

        batch = inbox / "in_process" / "batch_1"
        batch.mkdir(parents=True)
        work = batch / "50_2.handoff"
        work.write_text("to: coder-2\nplan_id: checkout\ntask: base\ntype: git_handoff\n\nWork\n")
        before = work.read_bytes()
        self.assertEqual(self.invoke(done_with_current, "coder-2", "--no-reply",
                                     SWARMFORGE_PLAN_ID="checkout", SWARMFORGE_SLICE="prior"), (
            2, "", "STALE_LANE_SESSION: current mail does not belong to this lane session. Nothing was completed.\n",
        ))
        self.assertEqual(work.read_bytes(), before)
        self.assertFalse((inbox / "completed" / "batch_1").exists())

    def test_lane_note_handoff_rejects_unset_session_slice_binding(self):
        self.reserve()
        draft = self.root / "note.txt"
        draft.write_text("type: note\nto: specifier\npriority: 50\nmessage: Need input\n")
        os.chdir(self.wave)
        code, out, err = self.invoke(swarm_handoff, "coder-2", str(draft),
                                     SWARMFORGE_PLAN_ID="checkout", SWARMFORGE_SLICE="")
        reason = "This lane session belongs to a different plan or slice."
        self.assertEqual((code, out, err), (2, "", f"HANDOFF INVALID: {draft}\nReason: {reason}\n\nErrors:\n"
                                            f"- {reason}\n\n{VALIDATION_USAGE}\n"))
        self.assertTrue(draft.exists())
        self.assertFalse(self.mailbox("coder-2").exists())

    def test_handoff_from_a_different_wave_cannot_write_to_the_role_mailbox(self):
        self.reserve()
        draft = self.draft("reviewer-2")
        wrong = self.wave.with_name("wave-1")
        wrong.mkdir()
        os.chdir(wrong)
        before = self.load()
        code, out, err = self.invoke(swarm_handoff, "coder-2", str(draft))
        self.assertEqual((code, out, err), (2, "", "Role 'coder-2' may only use worktree wave-2.\n"))
        self.assertTrue(draft.exists())
        self.assertFalse(self.mailbox("coder-2").exists())
        self.assertEqual(self.load(), before)
