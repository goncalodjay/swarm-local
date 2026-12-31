"""Lane-team plan contracts.

`ready_features` and `assignment_errors` are pure queries. `assign_feature`
rechecks approval, dependencies, lane capacity, and path reservations under the
shared plan lock, then writes one atomic snapshot. Coding, review, and an
awaiting PR not yet open occupy a lane. Path reservations last until merge.
"""
import copy

from . import plan as planlib
from . import team

ACTIVE_STATUSES = frozenset({"coding", "review"})
RESERVED_STATUSES = frozenset({"coding", "review", "awaiting_merge"})


def _lane_count(value):
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= team.MAX_LANES:
        raise planlib.PlanError(f"Lane count must be an integer from 1 to {team.MAX_LANES}.")
    return value


def occupies_lane(feature):
    """True until review finishes and the slice PR is actually open."""
    return (
        feature.get("status") in ACTIVE_STATUSES
        or (feature.get("status") == "awaiting_merge" and not feature.get("pr_url"))
    )


def available_lanes(plan, lane_count=team.MAX_LANES):
    """Sorted lane numbers with no active slice or unpublished PR."""
    _lane_count(lane_count)
    busy = {
        feature.get("lane")
        for feature in planlib._features(plan)
        if occupies_lane(feature)
    }
    return [lane for lane in range(1, lane_count + 1) if lane not in busy]


def _paths_overlap(left, right):
    if not left or not right:
        return True
    return any(
        planlib.patterns_overlap(a, b)
        for a in left
        for b in right
    )


def occupancy_errors(plan, feature, lane):
    """Lane and merge-time path conflicts for a slice entering active work."""
    errors = []
    for other in planlib.in_progress_features(plan):
        if other.get("id") == feature.get("id"):
            continue
        if occupies_lane(other) and other.get("lane") == lane:
            errors.append(f"Lane {lane} is occupied by feature '{other.get('id')}'.")
        if other.get("status") in RESERVED_STATUSES and _paths_overlap(
            feature.get("allowed_paths") or [], other.get("allowed_paths") or []
        ):
            errors.append(
                f"Feature '{feature.get('id')}' allowed_paths overlap feature '{other.get('id')}' "
                "until that feature is merged."
            )
    return errors


def assignment_errors(plan, feature_id, lane, lane_count=team.MAX_LANES):
    """Reasons a pending slice cannot start on `lane` in the given snapshot."""
    _lane_count(lane_count)
    if isinstance(lane, bool) or not isinstance(lane, int) or not 1 <= lane <= lane_count:
        return [f"Lane must be an integer from 1 to {lane_count}; got {lane!r}."]
    if plan.get("status") != "approved":
        return ["The lane plan is not approved."]
    feature = planlib.feature_by_id(plan, feature_id)
    if feature is None:
        return [f"Unknown feature '{feature_id}'."]
    if feature.get("status") != "pending":
        return [f"Feature '{feature_id}' is '{feature.get('status')}', not 'pending'."]
    unmerged = planlib.unmerged_dependencies(plan, feature)
    if unmerged:
        return [f"Feature '{feature_id}' depends on unmerged features: {', '.join(unmerged)}."]
    return occupancy_errors(plan, feature, lane)


def ready_features(plan, lane_count=team.MAX_LANES):
    """Pending slices that have a free lane and no dependency/path blocker."""
    lanes = available_lanes(plan, lane_count)
    if plan.get("status") != "approved" or not lanes:
        return []
    ready = []
    for feature in planlib._features(plan):
        if feature.get("status") != "pending":
            continue
        if any(not assignment_errors(plan, feature.get("id"), lane, lane_count) for lane in lanes):
            ready.append(feature)
    return ready


def _approval_errors(plan_dir, plan):
    if not planlib.exists(plan_dir):
        return [f"No feature plan found at {planlib.plan_path(plan_dir)}."]
    if plan.get("status") != "approved":
        return ["The lane plan is not approved."]
    invalid, _ = planlib.validate(plan, plan_dir, interview=False)
    if invalid:
        return ["The approved lane plan is invalid:"] + invalid
    errors = planlib.approval_errors(plan_dir)
    if errors:
        return errors
    pins = planlib.approval_pins(plan_dir)
    if pins is None or "target_branch" not in pins:
        return ["No lane approval pins found; ask the user to approve the plan again."]
    current = {
        "base_branch": plan.get("base_branch") or "",
        "target_branch": plan.get("target_branch") or "",
        "depends_on_plan": plan.get("depends_on_plan") or "",
        "plan_id": plan.get("id") or "",
    }
    for field, value in current.items():
        if pins.get(field, "") != value:
            return [
                f"{field} is {value!r} but {pins.get(field, '')!r} was approved; "
                "ask the user to approve the plan again."
            ]
    return []


def assign_feature(plan_dir, feature_id, lane, lane_count=team.MAX_LANES, base_commit=""):
    """Atomically reserve one ready slice on a lane and return its new snapshot."""
    _lane_count(lane_count)
    with planlib.plan_lock(plan_dir):
        plan = planlib.load(plan_dir)
        errors = _approval_errors(plan_dir, plan)
        errors += assignment_errors(plan, feature_id, lane, lane_count)
        if errors:
            raise planlib.PlanError(" ".join(errors))
        feature = planlib.feature_by_id(plan, feature_id)
        planlib.reset_runtime_counters(feature)
        feature["status"] = "coding"
        feature["lane"] = lane
        feature["worktree"] = f"wave-{lane}"
        feature.pop("base_commit", None)
        if base_commit:
            feature["base_commit"] = base_commit
        planlib.save(plan_dir, plan)
        return copy.deepcopy(feature)


def handoff_errors(plan, sender, recipients, task, verdict=None, type_="git_handoff"):
    """Reject unknown, stale, or cross-lane git handoffs in a plan snapshot."""
    if type_ != "git_handoff" or team.lane_of(sender) is None:
        return []
    feature = planlib.feature_by_id(plan, task)
    if feature is None:
        return [f"Unknown lane feature '{task}'."]
    lane = team.lane_of(sender)
    if feature.get("lane") != lane:
        return [f"Feature '{task}' belongs to lane {feature.get('lane')}, not lane {lane}."]
    move = planlib.planned_transition(sender, recipients, verdict)
    if move is None:
        return [f"Handoff from '{sender}' to {','.join(recipients)} has no lane transition."]
    expected, _target = move
    if feature.get("status") != expected:
        return [
            f"Stale handoff for feature '{task}': status is '{feature.get('status')}', "
            f"expected '{expected}'."
        ]
    return []


def note_errors(plan, sender, recipients, task=None):
    """Require an active same-lane slice for every numbered note route."""
    sender_lane = team.lane_of(sender)
    recipient_lanes = [team.lane_of(role) for role in recipients]
    lanes = {lane for lane in recipient_lanes if lane is not None}
    if sender_lane is not None:
        lanes.add(sender_lane)
        if any(lane not in (None, sender_lane) for lane in recipient_lanes):
            return [f"Role '{sender}' may not send a note to another lane."]
    errors = []
    for lane in sorted(lanes):
        active = any(
            feature.get("lane") == lane
            and feature.get("status") in ACTIVE_STATUSES
            and (task is None or feature.get("id") == task)
            for feature in planlib._features(plan)
        )
        if not active:
            errors.append(f"No slice is in coding or review on lane {lane}; the note is stale.")
    return errors


def apply_transition(plan_dir, sender, recipients, task, verdict=None, metrics=None, defects=None):
    """Validate and apply one same-lane handoff atomically."""
    with planlib.plan_lock(plan_dir):
        plan = planlib.load(plan_dir)
        errors = _approval_errors(plan_dir, plan)
        errors += handoff_errors(plan, sender, recipients, task, verdict)
        if errors:
            raise planlib.PlanError(" ".join(errors))
        return planlib._apply_handoff_transition_unlocked(
            plan_dir, sender, recipients, task, verdict, metrics, defects, plan=plan
        )


def _delivery_feature(plan, feature_id, expected):
    feature = planlib.feature_by_id(plan, feature_id)
    if feature is None:
        raise planlib.PlanError(f"Unknown feature '{feature_id}'.")
    if feature.get("status") != expected:
        raise planlib.PlanError(
            f"Feature '{feature_id}' is '{feature.get('status')}', expected '{expected}'."
        )
    if team.lane_of(f"coder-{feature.get('lane')}") is None:
        raise planlib.PlanError(f"Feature '{feature_id}' has no valid lane assignment.")
    return feature


def mark_pr_open(plan_dir, feature_id, pr_url, final_commit="", published_at=""):
    """Record an opened slice PR; its lane is free, its paths stay reserved."""
    if not isinstance(pr_url, str) or not pr_url.strip():
        raise planlib.PlanError("pr_url must be a non-empty string.")
    with planlib.plan_lock(plan_dir):
        plan = planlib.load(plan_dir)
        errors = _approval_errors(plan_dir, plan)
        if errors:
            raise planlib.PlanError(" ".join(errors))
        feature = _delivery_feature(plan, feature_id, "awaiting_merge")
        existing = feature.get("pr_url")
        if existing and existing != pr_url:
            raise planlib.PlanError(f"Feature '{feature_id}' already has a different PR URL.")
        feature["pr_url"] = pr_url
        if final_commit:
            feature["final_commit"] = final_commit
        if published_at:
            feature["published_at"] = published_at
        planlib.save(plan_dir, plan)
        return copy.deepcopy(feature)


def mark_merged(plan_dir, feature_id, merge_commit="", synced_at=""):
    """Mark a slice PR merged and release its path reservation atomically."""
    with planlib.plan_lock(plan_dir):
        plan = planlib.load(plan_dir)
        errors = _approval_errors(plan_dir, plan)
        if errors:
            raise planlib.PlanError(" ".join(errors))
        feature = _delivery_feature(plan, feature_id, "awaiting_merge")
        if not feature.get("pr_url"):
            raise planlib.PlanError(f"Feature '{feature_id}' has no open PR.")
        feature["status"] = "merged"
        if merge_commit:
            feature["merge_commit"] = merge_commit
        if synced_at:
            feature["synced_at"] = synced_at
        planlib.save(plan_dir, plan)
        return copy.deepcopy(feature)
