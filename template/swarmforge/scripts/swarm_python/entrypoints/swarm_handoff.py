#!/usr/bin/env python3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

import os
import subprocess

from swarm_python import history
from swarm_python import plan as planlib
from swarm_python import plan_lanes
from swarm_python import team
from swarm_python import worktree_ops
from swarm_python.handoff.format import parse_draft
from swarm_python.handoff.project import roles_file, state_dir
from swarm_python.handoff.roles import role_known
from swarm_python.handoff.sequence import next_sequence
from swarm_python.handoff.timefmt import now_iso, now_id_ts
from swarm_python.handoff.validate import error_report, parse_defects, validate

USAGE = """\
Usage: swarm_handoff <draft-file>

Draft formats:

type: git_handoff
to: <role>[,<role>...]
priority: NN
task: <short-stable-task-name>
commit: <10-char-commit-abbrev>
verdict: pass|fail          (reviewer only, required; it decides the route)
defects: <type>=<n>[,...]   (reviewer only, optional)

type: note
to: <role>[,<role>...]
priority: NN
message: <one line, max 80 chars>

After a blank line, add the summary for the human. A git_handoff (except the
specifier's feature dispatch) MUST have a '## Cambios' / '## Changes' section
(a failing review may use '## Defectos' / '## Defects') with at least one
'- ' item, ideally followed by '## Decisiones' and '## Pendientes'. It is
appended to the generated payload verbatim and kept in the swarm's history.
"""


def usage():
    print(USAGE, file=sys.stderr)
    sys.exit(1)


def exit_with(status, message):
    if message:
        print(message, file=sys.stderr)
    sys.exit(status)


def sender_role():
    role = os.environ.get("SWARMFORGE_ROLE")
    if not role:
        exit_with(1, "Set SWARMFORGE_ROLE.")
    return role


def _wave_folder(task):
    """The wave worktree of a plan feature, or None."""
    try:
        plan_dir = planlib.locate_plan_dir()
        feature = planlib.feature_by_id(planlib.load(plan_dir), task)
    except planlib.PlanError:
        return None
    wave = (feature or {}).get("worktree")
    return planlib.project_root(plan_dir) / ".worktrees" / wave if wave in planlib.WAVE_NAMES else None


def body_text(type_, sender, canonical_commit, note_message, extra_body, task=""):
    if type_ == "git_handoff":
        folder = _wave_folder(task)
        step = (f"work_in {folder} {canonical_commit}" if folder
                else f"merge_and_process {sender} {canonical_commit}")
        text = f"Re-read your role and constitution.\n\n{step}"
    elif type_ == "note":
        text = f"Re-read your role and constitution.\n\n{note_message}"
    else:
        return ""
    if extra_body:
        text += f"\n\n{extra_body}"
    return text


def write_handoff(headers, recipients, canonical_commit, sender, extra_body="", lane_headers=None):
    timestamp_id = now_id_ts()
    created_at = now_iso()
    sequence = next_sequence()
    handoff_id = f"{timestamp_id}_{sequence}_from_{sender}"
    recipient_slug = "_".join(recipients)
    priority = headers.get("priority", "")
    type_ = headers.get("type", "")
    filename = f"{priority}_{timestamp_id}_{sequence}_from_{sender}_to_{recipient_slug}.handoff"
    outbox_dir = state_dir() / "outbox"
    tmp_dir = outbox_dir / "tmp"
    tmp_file = tmp_dir / f"{filename}.tmp"
    outbox_file = outbox_dir / filename

    lines = [
        f"id: {handoff_id}",
        f"from: {sender}",
        f"to: {','.join(recipients)}",
        f"priority: {priority}",
        f"type: {type_}",
    ]
    if type_ == "git_handoff":
        lines.append(f"role: {sender}")
        lines.append(f"task: {headers.get('task', '')}")
        lines.append(f"commit: {canonical_commit}")
        if headers.get("verdict"):
            lines.append(f"verdict: {headers['verdict']}")
        if headers.get("defects"):
            lines.append(f"defects: {headers['defects']}")
    elif type_ == "note":
        lines.append(f"message: {headers.get('message', '')}")

    lines.extend(f"{name}: {value}" for name, value in (lane_headers or {}).items())
    lines.append(f"created_at: {created_at}")
    lines.append("")
    lines.append(body_text(type_, sender, canonical_commit, headers.get("message", ""), extra_body,
                           headers.get("task", "")))

    for d in (tmp_dir, outbox_dir, state_dir() / "sent", state_dir() / "failed"):
        d.mkdir(parents=True, exist_ok=True)

    tmp_file.write_text("\n".join(lines) + "\n", encoding="utf-8")
    tmp_file.rename(outbox_file)
    return outbox_file


def _is_feature_handoff(sender, headers, recipients):
    return (sender == "specifier" and headers.get("type") == "git_handoff"
            and "coder" in recipients)


def _loud_transition_failure(task, why, fix):
    bar = "!" * 72
    print(bar, file=sys.stderr)
    print(
        f"WARNING: the handoff of feature '{task}' is being queued, but the plan could "
        f"NOT be updated ({why}).",
        file=sys.stderr,
    )
    print(
        f"Specifier / human: run `{fix}` NOW, otherwise the plan status will be wrong.",
        file=sys.stderr,
    )
    print(bar, file=sys.stderr)


def _head_commit():
    try:
        r = subprocess.run(
            ["git", "rev-parse", "HEAD"], capture_output=True, text=True,
            encoding="utf-8", errors="replace",
        )
    except OSError:
        return None
    return r.stdout.strip() if r.returncode == 0 and r.stdout.strip() else None


def _base_commit(plan_dir, canonical_commit):
    """The commit the feature starts from.

    It is the commit the handoff carries (the specifier's `commit:` header),
    NOT whatever the specifier's own checkout happens to be: the checkout can
    be stale while the header is the tip of the freshly fetched base branch.
    Falls back to the checkout's HEAD only when the header does not resolve."""
    resolved = ""
    if canonical_commit:
        resolved = planlib.resolve_commit(
            canonical_commit, root=planlib.project_root(plan_dir))
    return resolved or _head_commit() or canonical_commit or ""


def _coder_base_problem(plan_dir, base_commit):
    """Why the coder's worktree cannot start from `base_commit` ('' = it can).

    The work must be built on the merged base, otherwise the feature stacks on
    commits the base branch does not contain and the PR is refused at publish
    time, after the whole code/review/architect cycle was already spent. This
    check runs when the feature STARTS, so the problem is found early."""
    if not base_commit:
        return ""
    roles = worktree_ops.roles_from_tsv(Path(plan_dir).parent / "roles.tsv")
    info = roles.get("coder") or {}
    path = info.get("worktree-path") or ""
    name = info.get("worktree-name") or ""
    if not path or name in ("none", "master") or not Path(path).is_dir():
        return ""
    ok, message = worktree_ops.ensure_descends(
        path, f"swarmforge-{name}", base_commit, "coder")
    if ok:
        if message:
            print(f"Plan check: {message}", file=sys.stderr)
        return ""
    return (
        f"The coder's worktree is not on the base commit of this handoff: {message}. "
        f"Reconcile it (rebase or reset it onto {base_commit[:10]}) or run "
        f"`swarm-kura plan rebase <feature-id>` and hand the feature off again."
    )


def mark_feature_coding(sender, headers, recipients, base_commit=None):
    """Reserve the handed-off feature: re-check the gate and move it to
    `coding` under the plan lock, recording the base commit. Returns
    (snapshot, errors); `snapshot` is None when nothing was reserved.

    The recorded base is the commit the handoff carries (the `commit:` header),
    so the finished commit descends from the base the feature really started
    from, not from whatever the specifier's checkout happened to be.

    Ordering (validate -> mark coding -> write outbox -> remove draft) is the
    safest of the options: if the process dies after marking but before the
    outbox write, the worst case is a feature stuck in `coding` with no
    handoff (visible, fixed with `swarm-kura plan set-status <id> pending`, and we
    roll back on ordinary failures). The opposite order could leave a queued
    handoff with a `pending` feature, which lets the specifier hand the same
    feature to the coder twice. Marking here (not in handoffd.deliver) also
    closes the outbox -> daemon-tick window. If the transition itself cannot
    be written (e.g. Windows file lock), the handoff is still queued but the
    failure is reported loudly.
    """
    if not _is_feature_handoff(sender, headers, recipients):
        return None, []
    task = headers.get("task", "")
    base = base_commit or _head_commit()
    try:
        errors, snapshot = planlib.reserve_feature(planlib.locate_plan_dir(), task, base)
    except (planlib.PlanError, OSError) as e:
        _loud_transition_failure(task, e, f"swarm-kura plan set-status {task} coding")
        return None, []
    return snapshot, errors


def _coder_metrics(plan_dir, task, commit):
    """Advisory size/scope numbers for coder -> reviewer, or None (stderr note)."""
    try:
        feature = planlib.feature_by_id(planlib.load(plan_dir), task)
    except planlib.PlanError:
        return None
    if feature is None:
        return None
    base = feature.get("base_commit")
    if not base or not commit:
        print("Plan check skipped: no base commit recorded for this feature.", file=sys.stderr)
        return None
    metrics = planlib.compute_metrics(base, commit, feature.get("allowed_paths") or [])
    if metrics is None:
        print("Plan check skipped: git could not compute the diff.", file=sys.stderr)
    return metrics


ESCALATION_TEXT = (
    "ESCALATION: the review round cap was reached and the reviewer still reports defects "
    "(verdict fail). The feature is NOT going back to the coder. Either fix the remaining "
    "defects yourself with minimal, contained changes, or accept them and list them in your "
    "report to the specifier."
)


def _descent_warning(plan_dir, task, commit):
    """Warning when the coder's commit does not descend from the base commit
    the feature started from.

    It is a warning and not an error: the review still happens, but the coder
    is told to rebase BEFORE the review is finished, instead of the PR being
    refused at publish time when the whole cycle was already spent."""
    if not task or not commit:
        return ""
    try:
        feature = planlib.feature_by_id(planlib.load(plan_dir), task)
    except planlib.PlanError:
        return ""
    if feature is None:
        return ""
    base = feature.get("base_commit")
    if not base:
        return ""
    if planlib.descends_from(base, commit, root=planlib.project_root(plan_dir)):
        return ""
    return (
        f"Plan check: the commit {commit[:10]} does not descend from the base commit "
        f"{str(base)[:10]} this feature started from. The review will see the difference "
        f"against the wrong base: the coder must rebase onto {str(base)[:10]} before the "
        f"review is finished."
    )


def _with_security_audit(plan_dir, task, body):
    """Tell the architect which security review the plan asks for."""
    audit = planlib.security_audit(plan_dir, task)
    if audit is None:
        return body
    mode, audit_dir = audit
    lines = f"SECURITY_AUDIT: {mode}"
    if mode == "full":
        lines += f"\nAudit directory: {audit_dir}"
    return f"{lines}\n\n{body}" if body else lines


def apply_feature_transition(sender, headers, recipients, canonical_commit, extra_body):
    """Status move for coder/reviewer/architect handoffs of a plan feature.
    Returns (transition, extra_body); transition is None for legacy tasks.
    Same ordering and rollback as the reservation: transition first, outbox
    second, snapshot restored if the outbox write fails."""
    task = headers.get("task", "")
    if headers.get("type") != "git_handoff" or not task:
        return None, extra_body
    plan_dir = planlib.locate_plan_dir()
    team_ = team.current_team()
    lane = team.lane_of(sender) if team_ == team.LANES else None
    move = planlib.planned_transition(sender, recipients, headers.get("verdict"))
    to_review = (move == ("coding", "review") if lane else
                 sender == team.IMPLEMENTER[team.QUAD] and recipients == ["reviewer"])
    if (lane and to_review) or (sender == "reviewer" and recipients == ["architect"]):
        extra_body = _with_security_audit(plan_dir, task, extra_body)
    metrics = None
    if to_review and planlib.exists(plan_dir):
        try:
            metrics = _coder_metrics(plan_dir, task, canonical_commit)
        except Exception as e:  # advisory only: never block the handoff
            print(f"Plan check skipped: {e}", file=sys.stderr)
            metrics = None
        try:
            warning = _descent_warning(plan_dir, task, canonical_commit)
        except Exception:  # noqa: BLE001 - advisory only
            warning = ""
        if warning:
            print(f"WARNING: {warning}", file=sys.stderr)
            extra_body = f"{extra_body}\n\n{warning}" if extra_body else warning
    apply = plan_lanes.apply_transition if lane else planlib.apply_handoff_transition
    try:
        transition = apply(
            plan_dir, sender, recipients, task, headers.get("verdict"), metrics,
            parse_defects(headers["defects"]) if headers.get("defects") else None,
        )
    except (planlib.PlanError, OSError) as e:
        if lane:
            raise
        target = move[1] if move else "<status>"
        _loud_transition_failure(task, e, f"swarm-kura plan set-status {task} {target} --force")
        return None, extra_body
    if transition is None:
        return None, extra_body
    if transition.skipped:
        print(f"Plan status note: {transition.skipped}.", file=sys.stderr)
    elif metrics is not None:
        check = planlib.plan_check_text(metrics)
        print(check, file=sys.stderr)
        extra_body = f"{extra_body}\n\n{check}" if extra_body else check
    if transition.escalated:
        # The architect prompt says the body STARTS with ESCALATION: lead with it.
        extra_body = f"{ESCALATION_TEXT}\n\n{extra_body}" if extra_body else ESCALATION_TEXT
    return transition, extra_body


def rollback_feature(headers, snapshot):
    """Restore a feature to its pre-transition state after the outbox write failed."""
    task = headers.get("task", "")
    try:
        planlib.restore_feature(planlib.locate_plan_dir(), task, snapshot)
    except (planlib.PlanError, OSError) as e:
        print(
            f"WARNING: the handoff failed and feature '{task}' could not be rolled back "
            f"({e}). Check it with `swarm-kura plan status` and fix it with "
            f"`swarm-kura plan set-status {task} <status> --force`.",
            file=sys.stderr,
        )


def main():
    args = sys.argv[1:]
    if len(args) != 1:
        usage()

    draft = Path(args[0])
    if not draft.is_file():
        exit_with(1, f"Draft file not found: {draft}")

    sender = sender_role()
    if not role_known(sender):
        exit_with(1, f"Unknown sender role: {sender}")

    if team.lane_of(sender) is not None:
        state_dir()
    parsed = parse_draft(draft)
    if team.lane_of(sender) is not None:
        has_env = "SWARMFORGE_PLAN_ID" in os.environ or "SWARMFORGE_SLICE" in os.environ
        current_dir = state_dir() / "inbox" / "in_process"
        has_current = any(current_dir.rglob("*.handoff"))
        if has_env or has_current:
            session_plan = os.environ.get("SWARMFORGE_PLAN_ID") or ""
            session_slice = os.environ.get("SWARMFORGE_SLICE") or ""
            try:
                current_plan = planlib.load(planlib.locate_plan_dir()).get("id") or ""
            except (planlib.PlanError, OSError):
                current_plan = ""
            task = parsed["headers"].get("task", "")
            if (not session_plan or not session_slice or (current_plan and session_plan != current_plan)
                    or (parsed["headers"].get("type") == "git_handoff" and task != session_slice)):
                error_report(draft, ["This lane session belongs to a different plan or slice."])
                sys.exit(2)
    validation = validate(parsed["headers"], parsed["ordered"], sender)
    all_errors = list(parsed["errors"]) + list(validation["errors"])

    if (not all_errors and parsed["headers"].get("type") == "git_handoff"
            and not _is_feature_handoff(sender, parsed["headers"], validation["recipients"])):
        all_errors += history.summary_errors(parsed["body"])

    if all_errors:
        error_report(draft, all_errors)
        sys.exit(2)

    plan_dir = planlib.locate_plan_dir()
    base = ""
    if _is_feature_handoff(sender, parsed["headers"], validation["recipients"]):
        stale_errors, stale_warnings = planlib.base_freshness(
            plan_dir, validation["canonical-commit"],
        )
        for warning in stale_warnings:
            print(f"WARNING: {warning}", file=sys.stderr)
        if stale_errors:
            error_report(draft, stale_errors)
            sys.exit(2)
        # The feature starts from the commit the handoff carries, and the
        # coder's worktree must be on it. Both are checked BEFORE the feature
        # is reserved, so a problem is reported now and not at publish time.
        base = _base_commit(plan_dir, validation["canonical-commit"])
        problem = _coder_base_problem(plan_dir, base)
        if problem:
            error_report(draft, [problem])
            sys.exit(2)

    snapshot, gate_errors = mark_feature_coding(
        sender, parsed["headers"], validation["recipients"], base,
    )
    if gate_errors:
        error_report(draft, gate_errors)
        sys.exit(2)
    body = parsed["body"]
    if snapshot is None:
        try:
            transition, body = apply_feature_transition(
                sender, parsed["headers"], validation["recipients"],
                validation["canonical-commit"], body,
            )
        except (planlib.PlanError, OSError) as e:
            error_report(draft, [str(e)])
            sys.exit(2)
        snapshot = transition.snapshot if transition else None
    try:
        outbox_file = write_handoff(
            parsed["headers"],
            validation["recipients"],
            validation["canonical-commit"],
            sender,
            body,
            validation["lane-headers"],
        )
    except BaseException:
        if snapshot is not None:
            rollback_feature(parsed["headers"], snapshot)
        raise
    draft.unlink()
    print(f"HANDOFF QUEUED: {outbox_file}")


if __name__ == "__main__":
    main()
