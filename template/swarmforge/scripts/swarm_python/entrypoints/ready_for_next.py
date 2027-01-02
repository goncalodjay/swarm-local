#!/usr/bin/env python3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

import os

from swarm_python import team
from swarm_python.handoff.format import header_field, header_value, set_header
from swarm_python.handoff.inbox import (
    batch_dirs,
    handoff_files,
    is_group_batch,
    new_batch_dir,
    print_batch,
    print_task,
)
from swarm_python.handoff.project import inbox_dir, lane_mail_identity
from swarm_python.handoff.roles import role_known, role_receive_mode
from swarm_python.handoff.timefmt import now_iso


def fail(status, *lines):
    for line in lines:
        print(line, file=sys.stderr)
    sys.exit(status)


def ensure_inbox_dirs():
    inbox = inbox_dir()
    new_dir = inbox / "new"
    in_process_dir = inbox / "in_process"
    completed_dir = inbox / "completed"
    for d in (new_dir, in_process_dir, completed_dir):
        d.mkdir(parents=True, exist_ok=True)
    return new_dir, in_process_dir


def lane_binding(role):
    if team.lane_of(role) is None:
        return None
    return (os.environ.get("SWARMFORGE_PLAN_ID") or "", os.environ.get("SWARMFORGE_SLICE") or "")


def matching(files, role, binding):
    return [p for p in files if lane_mail_identity(p, role) == binding] if binding else files


def read_lane_note(new_dir, role, binding):
    for note in matching(handoff_files(new_dir), role, binding):
        if header_field(note, "type") != "note":
            continue
        target = new_dir.with_name("completed") / note.name
        if target.exists():
            fail(2, f"AMBIGUOUS_TASK_STATE: completed file already exists: {target}")
        now = now_iso()
        note.rename(target)
        set_header(target, "dequeued_at", now)
        set_header(target, "completed_at", now)
        print_task(target)
        return True
    return False


def run_task_mode(role, binding):
    new_dir, in_process_dir = ensure_inbox_dirs()
    in_process_batches = batch_dirs(in_process_dir)
    in_process_files = handoff_files(in_process_dir)
    if binding:
        current = [*in_process_files, *(p for batch in in_process_batches for p in handoff_files(batch))]
        if len(matching(current, role, binding)) != len(current):
            print("NO_TASK")
            return
        if (len(in_process_files) == 1 and not in_process_batches
                and header_field(in_process_files[0], "type") == "git_handoff"
                and read_lane_note(new_dir, role, binding)):
            return

    if len(in_process_batches) == 1 and not in_process_files and is_group_batch(in_process_batches[0]):
        print_batch(in_process_batches[0])
        return

    if in_process_batches:
        fail(
            2,
            "TASK_IN_PROCESS_IS_BATCH: use ready_for_next or done_with_current.",
            "\n".join(f"- {b}" for b in in_process_batches),
        )

    if len(in_process_files) > 1:
        fail(
            2,
            "AMBIGUOUS_TASK_STATE: multiple tasks are already in process.",
            "\n".join(f"- {f}" for f in in_process_files),
        )

    if len(in_process_files) == 1:
        print_task(in_process_files[0], "" if binding else None)
        return

    new_files = matching(handoff_files(new_dir), role, binding)
    if not new_files:
        print("NO_TASK")
        return

    group = None if binding else header_field(new_files[0], "group")
    together = [f for f in new_files if group and header_field(f, "group") == group]
    if len(together) > 1:
        take_batch(in_process_dir, together)
        return

    source = new_files[0]
    target = in_process_dir / source.name
    if target.exists():
        fail(
            2,
            f"AMBIGUOUS_TASK_STATE: target in-process file already exists: {target}",
        )

    source.rename(target)
    set_header(target, "dequeued_at", now_iso())
    print_task(target, "" if binding else None)


def run_batch_mode(role, binding):
    new_dir, in_process_dir = ensure_inbox_dirs()
    in_process_batches = batch_dirs(in_process_dir)
    in_process_files = handoff_files(in_process_dir)

    if in_process_files:
        fail(
            2,
            "TASK_IN_PROCESS_IS_SINGLE: use ready_for_next or done_with_current.",
            "\n".join(f"- {f}" for f in in_process_files),
        )

    if len(in_process_batches) > 1:
        fail(
            2,
            "AMBIGUOUS_TASK_STATE: multiple batches are already in process.",
            "\n".join(f"- {b}" for b in in_process_batches),
        )

    if len(in_process_batches) == 1:
        batch = in_process_batches[0]
        if binding:
            files = handoff_files(batch)
            if len(matching(files, role, binding)) != len(files):
                print("NO_TASK")
                return
            if (any(header_field(p, "type") == "git_handoff" for p in files)
                    and read_lane_note(new_dir, role, binding)):
                return
        print_batch(batch)
        return

    new_files = matching(handoff_files(new_dir), role, binding)
    if not new_files:
        print("NO_TASK")
        return

    batch_priority = header_value(new_files[0], "priority", "50")
    selected = [
        f for f in new_files if header_value(f, "priority", "50") == batch_priority
    ]
    take_batch(in_process_dir, selected)


def take_batch(in_process_dir, selected):
    batch_dir = new_batch_dir(in_process_dir)
    batch_dir.mkdir(parents=True, exist_ok=False)
    for src in selected:
        tgt = batch_dir / src.name
        if tgt.exists():
            fail(
                2,
                f"AMBIGUOUS_TASK_STATE: target batch file already exists: {tgt}",
            )
        src.rename(tgt)
        set_header(tgt, "dequeued_at", now_iso())

    print_batch(batch_dir)


def main():
    role = os.environ.get("SWARMFORGE_ROLE")
    if not role:
        fail(1, "Set SWARMFORGE_ROLE.")

    if not role_known(role):
        fail(1, f"Unknown role: {role}")

    mode = role_receive_mode(role)
    binding = lane_binding(role)
    if mode == "task":
        run_task_mode(role, binding)
    elif mode == "batch":
        run_batch_mode(role, binding)
    else:
        fail(2, f"INVALID_RECEIVE_MODE: {mode} for role {role}")


if __name__ == "__main__":
    main()
