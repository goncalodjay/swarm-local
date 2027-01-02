"""Daemon delivery for numbered lanes; the quad flow stays serial."""
import json
import re
import time
import uuid
from pathlib import Path

from . import plan as planlib, plan_lanes, team, worktree_ops
from .handoff.format import body, header_field
from .handoff.inbox import handoff_files
from .handoff.timefmt import now_id_ts, now_iso
from .scheduler import pending_work


def _oid(value):
    return isinstance(value, str) and re.fullmatch(r"[0-9a-f]{40}(?:[0-9a-f]{24})?", value) is not None


def _mail(roles, role):
    return Path(roles[role]["worktree-path"]) / ".swarmforge" / "handoffs"


class LaneDelivery:
    def __init__(self, flow):
        self.flow = flow
        self.plan_dir = flow.plan_dir
        self.state = self.plan_dir.parent
        self.record_path = self.plan_dir / "delivery.json"

    def targets(self, plan):
        errors = plan_lanes._approval_errors(self.plan_dir, plan)
        if errors:
            return "", " ".join(errors)
        origin = planlib.approval_pins(self.plan_dir)["origin_url"]
        push = self.flow._g("remote", "get-url", "--push", "--all", "origin")
        if not origin or self.flow._origin_url() != origin or push.rc or push.out != origin:
            return "", "the origin fetch and push URLs must match the approved origin"
        base = plan["base_branch"]
        if base == plan["target_branch"]:
            return "", "the lane base and general PR target must be different branches"
        try:
            self._read_record(plan)
        except FileNotFoundError:
            pass
        except (OSError, ValueError, planlib.PlanError) as e:
            return "", str(e)
        return base, ""

    def _ref_pins(self, plan):
        return {"plan_id": plan["id"], "origin": self.flow._origin_url(),
                "base_branch": plan["base_branch"], "target_branch": plan["target_branch"],
                "depends_on_plan": plan.get("depends_on_plan") or ""}

    def _read_record(self, plan):
        record = json.loads(self.record_path.read_text(encoding="utf-8"))
        if not isinstance(record, dict) or any(record.get(k) != v for k, v in self._ref_pins(plan).items()):
            raise planlib.PlanError("Lane delivery record does not match the approved plan, refs and origin.")
        return record

    def _archive(self, pid):
        return self.state / "plan-archive" / pid

    def _save(self, record):
        tmp = self.record_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
        tmp.replace(self.record_path)

    def _prior(self, plan):
        pid = plan.get("depends_on_plan")
        if not pid:
            return None
        archive = self._archive(pid)
        try:
            record = json.loads((archive / "delivery.json").read_text(encoding="utf-8"))
            pr = record["general_pr"]
            if (record["plan_id"] != pid or record["base_branch"] != f"feature/{pid}"
                    or pr["head"] != record["base_branch"] or pr["base"] != record["target_branch"]
                    or pr["base"] != plan["target_branch"] or not pr["url"]
                    or not _oid(pr["commit"]) or record["origin"] != self.flow._origin_url()):
                raise ValueError("archived refs do not match")
            return pr
        except (OSError, ValueError, KeyError, TypeError) as e:
            raise planlib.PlanError(f"Waiting for the general PR of plan '{pid}': {e}") from e

    def _fetch(self):
        fetched = self.flow._g("fetch", "--prune", "--no-tags", "--no-prune-tags", "origin",
                               "+refs/heads/*:refs/remotes/origin/*", timeout=self.flow.t_fetch)
        if fetched.rc:
            raise planlib.PlanError(f"git fetch origin failed: {fetched.err}")

    def _tip(self, plan, base, prior=None, bootstrap=False):
        head = self.flow._resolve(f"refs/remotes/origin/{base}")
        try:
            record = self._read_record(plan)
        except FileNotFoundError:
            if not bootstrap:
                raise planlib.PlanError("The lane branch has not been initialized by the daemon.") from None
            if head or self._archive(plan["id"]).exists():
                raise planlib.PlanError(f"Refusing to reuse existing lane plan branch '{base}'.")
            start = self.flow._resolve(f"refs/remotes/origin/{plan['target_branch']}")
            if prior:
                start = self.flow._resolve(f"refs/remotes/origin/{prior['head']}") or prior["commit"]
                if not self.flow._is_ancestor(prior["commit"], start):
                    raise planlib.PlanError("The prior general branch no longer contains its published commit.")
            if not start:
                raise planlib.PlanError("The approved source branch does not resolve on origin.")
            record = {**self._ref_pins(plan), "start": start}
            self._save(record)
        start, observed = record["start"], record.get("tip")
        if not observed:
            if not bootstrap:
                raise planlib.PlanError("The lane branch has not been initialized by the daemon.")
            if head and head != start:
                raise planlib.PlanError(f"'{base}' does not point to the pinned starting commit.")
            if not head:
                ref = f"refs/heads/{base}"
                pushed = self.flow._g("push", f"--force-with-lease={ref}:", "origin", f"{start}:{ref}",
                                      timeout=self.flow.t_push)
                if pushed.rc:
                    raise planlib.PlanError(f"Could not create '{base}' on origin: {pushed.err}")
                head = start
        elif not head or not self.flow._is_ancestor(observed, head):
            raise planlib.PlanError(f"'{base}' disappeared or no longer contains its last observed tip.")
        if head != observed:
            record["tip"] = head
            self._save(record)
        return head, record

    def existing_tip(self, plan, base):
        self._fetch()
        return self._tip(plan, base)[0]

    def poll(self, roles, plan):
        if plan.get("status") not in ("approved", "done"):
            return []
        try:
            if plan["status"] == "done":
                return self._finish_archive(plan, self._read_record(plan))
            base, error = self.targets(plan)
            if error:
                self.flow._refuse(roles, error)
                return []
            prior = self._prior(plan)
            self._fetch()
            head, record = self._tip(plan, base, prior, bootstrap=True)
            actions = self._poll_slices(roles, plan, base, head, record)
            plan = planlib.load(self.plan_dir)
            features = planlib._features(plan)
            for feature in features:
                if feature.get("status") != "merged":
                    continue
                commit = feature.get("merge_commit")
                if not (_oid(commit) and self.flow._is_ancestor(commit, head)):
                    self.flow._log("lanes-deferred", feature["id"], "missing merge evidence on the general branch")
                    return actions
            if all(f.get("status") == "merged" for f in features):
                actions += self._general_pr(plan, base, head, prior, record)
            else:
                actions += self._dispatch(roles, plan, head, record)
            return actions
        except (planlib.PlanError, OSError, ValueError, KeyError) as e:
            self.flow._log("lanes-deferred", str(e))
            return []

    def _poll_slices(self, roles, plan, base, head, record):
        actions = []
        for feature in planlib._features(plan):
            if feature.get("status") != "awaiting_merge" or feature.get("pr_closed_at"):
                continue
            fid = feature["id"]
            if not feature.get("pr_url"):
                self.record_completion(roles, feature, record)
                if plan.get("auto_publish", True):
                    result = self.flow._publish(fid, lanes=True)
                    if not result.ok:
                        self.flow._note_once(roles, f"lane-publish:{fid}:{result.message}",
                                             f"PR for '{fid}' not opened.", result.message)
                    else:
                        actions.append(result.message)
                continue
            kind, detail = self.flow._detect(plan, feature, base, roles)
            merged = detail or feature.get("final_commit")
            if kind == "merged" and _oid(merged) and self.flow._is_ancestor(merged, head):
                plan_lanes.mark_merged(self.plan_dir, fid, merged, now_iso())
                actions.append(f"feature '{fid}' merged")
            elif kind == "closed":
                self.flow._on_closed(roles, feature, lanes=True)
        return actions

    def record_completion(self, roles, feature, record):
        if feature.get("final_commit"):
            return
        fid = feature["id"]
        assignment = record.get("assignments", {}).get(fid)
        reviewer = f"reviewer-{feature.get('lane')}"
        if not assignment or reviewer not in roles:
            return
        wave = self.flow.root / ".worktrees" / feature["worktree"]
        for path in reversed(handoff_files(_mail(roles, reviewer) / "sent")):
            if path.stat().st_mtime_ns < assignment["since"]:
                continue
            fields = ("type", "from", "to", "verdict", "plan_id", "task")
            if tuple(header_field(path, key) for key in fields) != (
                    "git_handoff", reviewer, "specifier", "pass", record["plan_id"], fid):
                continue
            commit = header_field(path, "commit")
            tip = self.flow._resolve(f"refs/heads/swarmforge-{feature['worktree']}")
            if commit and tip and tip.startswith(commit) and worktree_ops.head_commit(wave) == tip:
                self.flow._record_final(fid, tip, body(path))
                return

    def _dispatch(self, roles, plan, head, record):
        actions = []
        assignments = record.setdefault("assignments", {})
        for feature in planlib._features(plan):
            entry = assignments.get(feature["id"])
            if entry and not entry.get("queued") and feature.get("status") == "coding":
                self._queue(roles, plan["id"], feature, entry)
                self._save(record)
        if plan.get("auto_next", True) is False:
            return actions
        lanes = [n for n in range(1, team.MAX_LANES + 1)
                 if {f"coder-{n}", f"reviewer-{n}"} <= roles.keys()]
        if not lanes:
            return actions
        for lane in plan_lanes.available_lanes(plan, max(lanes)):
            if lane not in lanes or not self._idle(roles, lane):
                continue
            feature = next(iter(plan_lanes.ready_features(plan, max(lanes))), None)
            if feature is None:
                break
            wave = f"wave-{lane}"
            path = self.flow.root / ".worktrees" / wave
            branch = f"swarmforge-{wave}"
            blocker = worktree_ops.wave_blocker(self.flow.root, path, branch, head)
            if blocker:
                self.flow._log("wave-blocked", path, blocker)
                continue
            ok, why = worktree_ops.prepare_wave(self.flow.root, path, branch, head)
            if not ok:
                self.flow._log("wave-blocked", path, why)
                continue
            fid = feature["id"]
            entry = assignments[fid] = {"stamp": now_id_ts(), "seq": f"pf{uuid.uuid4().hex[:6]}",
                                         "since": time.time_ns()}
            self._save(record)
            assigned = plan_lanes.assign_feature(self.plan_dir, fid, lane, max(lanes), head)
            self._queue(roles, plan["id"], assigned, entry)
            self._save(record)
            actions.append(f"dispatched '{fid}' to coder-{lane}")
            plan = planlib.load(self.plan_dir)
        return actions

    def _idle(self, roles, lane):
        names = {f"coder-{lane}", f"reviewer-{lane}"}
        source = roles.get("specifier", {}).get("worktree-path")
        if not source:
            return False
        for path in handoff_files(_mail(roles, "specifier") / "outbox"):
            try:
                recipients = (header_field(path, "to") or "").split(",")
            except FileNotFoundError:
                continue
            if names.intersection(recipients):
                return False
        entries = [roles.get(name) for name in names]
        if not all(entry and entry.get("worktree-path") for entry in entries):
            return False
        paths = [Path(entry["worktree-path"]) for entry in entries]
        wave = self.flow.root / ".worktrees" / f"wave-{lane}"
        if not all(p.is_dir() for p in paths) or len({p.resolve() for p in [*paths, wave]}) != 3:
            return False
        return all(not pending_work(p) and not handoff_files(p / ".swarmforge" / "handoffs" / "outbox")
                   for p in paths)

    def reopen(self, plan, feature, roles):
        base, error = self.targets(plan)
        if error:
            raise planlib.PlanError(error)
        fid = feature["id"]
        if feature["status"] == "merged":
            raise planlib.PlanError(f"Slice '{fid}' is already merged; use a new slice to change it.")
        if feature.get("pr_url") and not feature.get("pr_closed_at"):
            raise planlib.PlanError(f"Close the PR for slice '{fid}' and let the daemon detect it first.")
        self.existing_tip(plan, base)
        lane = feature.get("lane")
        if lane and plan_lanes.occupies_lane(feature) and not self._idle(roles, lane):
            raise planlib.PlanError(f"Lane {lane} still has work in its mailboxes.")
        planlib.reopen_feature(self.plan_dir, fid)
        self.flow._log("reopened", fid)
        return True, f"Feature '{fid}' is back in 'pending'; the daemon will dispatch it again."

    def _queue(self, roles, plan_id, feature, entry):
        lane, fid, head = feature["lane"], feature["id"], feature["base_commit"]
        coder = f"coder-{lane}"
        source = _mail(roles, "specifier")
        stamp, seq = entry["stamp"], entry["seq"]
        name = f"50_{stamp}_{seq}_from_swarmforge_to_{coder}.handoff"
        if not (source / "outbox" / name).exists() and not (source / "sent" / name).exists():
            self.flow._request_fresh_session(coder)
            self.flow._request_fresh_session(f"reviewer-{lane}")
            wave = self.flow.root / ".worktrees" / feature["worktree"]
            self.flow._write_outbox(
                roles, "specifier", "swarmforge", coder, "git_handoff",
                [("role", "specifier"), ("task", fid), ("plan_id", plan_id), ("commit", head)],
                f"Re-read your role and constitution.\n\nwork_in {wave} {head}\n",
                identity=(stamp, seq),
            )
        entry["queued"] = True

    def _prior_merged(self, prior, target, start):
        view = self.flow.gh(["pr", "view", prior["url"], "--json",
                             "state,baseRefName,headRefName,headRefOid,mergeCommit"],
                            cwd=self.flow.root, timeout=self.flow.t_gh)
        data = self.flow._json(view.out) if view.rc == 0 else None
        if not (isinstance(data, dict) and data.get("state") == "MERGED"
                and data.get("baseRefName") == target and data.get("headRefName") == prior["head"]):
            return False
        merge = data.get("mergeCommit")
        oid = merge.get("oid") if isinstance(merge, dict) else None
        head = data.get("headRefOid")
        target_ref = f"refs/remotes/origin/{target}"
        return (_oid(oid) and _oid(head) and self.flow._is_ancestor(oid, target_ref)
                and self.flow._resolve(f"{oid}^2") == head
                and self.flow._is_ancestor(prior["commit"], head)
                and self.flow._is_ancestor(start, target_ref))

    def _general_pr(self, plan, base, head, prior, record):
        target = plan["target_branch"]
        if prior and not self._prior_merged(prior, target, record["start"]):
            self.flow._log("general-pr-deferred", plan["id"], "waiting for prior PR and ancestry")
            return []
        if "general_pr" not in record:
            if plan.get("auto_publish", True) is False:
                return []
            url = self.flow._open_general_pr(plan, base, target, head)
            if not url:
                self.flow._log("general-pr-deferred", plan["id"], self.flow._last_gh_error)
                return []
            record["general_pr"] = {"url": url, "base": target, "head": base, "commit": head}
            self._save(record)
        planlib.set_plan_status(self.plan_dir, "done")
        return self._finish_archive(plan, record)

    def _finish_archive(self, plan, record):
        dest = self._archive(plan["id"])
        if dest.exists():
            raise planlib.PlanError(f"Plan archive already exists: {dest}.")
        dest.parent.mkdir(parents=True, exist_ok=True)
        self.plan_dir.rename(dest)
        message = f"general PR opened: {record['general_pr']['url']}; archived '{plan['id']}'"
        self.flow._log(message)
        return [message]
