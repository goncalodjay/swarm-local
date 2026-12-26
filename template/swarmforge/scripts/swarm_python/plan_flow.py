"""Publish, merge detection, sync and next-feature dispatch for plan features.

Features are built one GROUP at a time (a feature without a group is a group
of one); the duo builds the features of a group in parallel, each in its own
wave worktree. After the closing role (the architect, or
the reviewer of the duo, see team.py) reports a feature complete, CODE (never
an LLM) does the delivery:

  1. publish      push the closing commit to `swarm/<plan>/<feature>` and
                  open a PR into the base branch (`awaiting_merge` = PR open)
  2. poll_merges  detect that the human merged the PR (gh, or the commit being
                  reachable from the base branch)
  3. sync         fast-forward the master checkout and reset the idle role
                  worktrees to the new base, never touching uncommitted work
  4. dispatch     reserve the next ready feature through the normal gate and
                  queue the specifier -> coder handoff (the duo: a note telling
                  the specifier the feature started on the new base)

Safety rules that hold everywhere in this module:
  * the swarm never merges a PR and never pushes to the base branch;
  * pushes are never forced and only target `refs/heads/swarm/...`;
  * a worktree is reset only when it is provably idle and clean (no unfinished
    git operation, right branch, empty inbox/outbox, nothing untracked or
    colliding); local commits that would be orphaned get a backup ref first;
  * delivery targets (base branch, origin URL) are pinned at approval and a
    mismatch refuses to push; gh answers are cross-checked before being trusted;
  * the master checkout is never switched, committed to or pushed from;
  * nothing here may raise into the handoff daemon: public hooks catch and log.

In the daemon all of the above runs on ONE background worker thread fed by a
queue, so handoff delivery and the scheduler tick are never blocked by git or
gh. With `synchronous=True` (tests and the `swarm-kura plan` CLI) the same work runs
inline on the calling thread.

Git and gh are reached through injectable runners, so tests need no network.
"""
import datetime
import json
import os
import queue
import re
import subprocess
import tempfile
import threading
import time
import uuid
from collections import namedtuple
from pathlib import Path

from . import git_guard
from . import plan as planlib
from . import team
from . import worktree_ops
from .env import env_long
from .handoff.timefmt import now_id_ts, now_iso
from .handoff.validate import is_completion
from .scheduler import pending_work

Result = namedtuple("Result", "rc out err")
PublishResult = namedtuple("PublishResult", "ok message pr_url")

GIT_TIMEOUT = 60
PUSH_TIMEOUT = 120
GH_TIMEOUT = 60
FETCH_TIMEOUT = 120
# Daemon path: short bounds so a hung network never parks the worker for long.
DAEMON_TIMEOUTS = {"git_timeout": 20, "gh_timeout": 20, "push_timeout": 90, "fetch_timeout": 30}
DEFAULT_POLL_S = 30
BACKOFF_CAP_S = 300
FLOW_LOCK_STALE_S = 600
DEFER_NOTE_AFTER = 5
MAX_REPORT_CHARS = 4000
NO_WORKTREE = ("none", "master")
PR_FIELDS = "state,baseRefName,headRefName,headRefOid,mergeCommit"
# Untracked paths the swarm itself puts in every role worktree (a copy of the
# scripts and the runtime state). They must not make a worktree look dirty,
# otherwise the post-merge sync would be deferred forever. Tracked changes
# anywhere, including inside these paths, still block. The rules live in
# worktree_ops so the sync and the handoff gate agree on them.
SWARM_OWNED_UNTRACKED = worktree_ops.SWARM_OWNED_UNTRACKED

_REDACTIONS = (
    (re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}"), "[redacted-token]"),
    (re.compile(r"github_pat_[A-Za-z0-9_]{20,}"), "[redacted-token]"),
    (re.compile(r"\bsk-[A-Za-z0-9_-]{16,}"), "[redacted-token]"),
    (re.compile(r"\bAKIA[0-9A-Z]{16}\b"), "[redacted-token]"),
    (re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/=-]{8,}"), "Bearer [redacted]"),
    (re.compile(r"(?i)\b(token|secret|password|passwd|api[_-]?key)(\s*[:=]\s*)[^\s`'\"]+"), r"\1\2[redacted]"),
    (re.compile(r"[A-Za-z]:[\\/]+(?:Users|Documents and Settings)[\\/]+[^\\/\s`'\"]+"), "<user-dir>"),
    (re.compile(r"/(?:home|Users)/[^/\s`'\"]+"), "<user-dir>"),
)


def _run(argv, cwd, timeout, extra_env):
    env = dict(os.environ)
    env.update(extra_env)
    try:
        r = subprocess.run(
            argv, cwd=str(cwd) if cwd else None, capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=timeout, env=env,
            stdin=subprocess.DEVNULL,
        )
    except FileNotFoundError:
        return Result(127, "", f"{argv[0]} not found")
    except subprocess.TimeoutExpired:
        return Result(124, "", f"{argv[0]} timed out after {timeout}s")
    except (subprocess.SubprocessError, OSError) as e:
        return Result(126, "", f"{argv[0]} failed to run: {e}")
    return Result(r.returncode, r.stdout.strip(), r.stderr.strip())


def run_git(args, cwd=None, timeout=GIT_TIMEOUT):
    return _run(["git", *args], cwd, timeout, {"GIT_TERMINAL_PROMPT": "0"})


def run_gh(args, cwd=None, timeout=GH_TIMEOUT):
    return _run(["gh", *args], cwd, timeout, {"GH_PROMPT_DISABLED": "1"})


def poll_interval_s():
    return env_long("SWARMFORGE_PLAN_POLL_S", DEFAULT_POLL_S)


# --- pure helpers -------------------------------------------------------------

def _slug(text):
    """A string safe to embed in a git ref component."""
    out = re.sub(r"[^A-Za-z0-9._-]+", "-", str(text)).strip("-.")
    out = re.sub(r"\.{2,}", ".", out)
    if out.endswith(".lock"):
        out = out[: -len(".lock")] + "-lock"
    return out or "plan"


def branch_name(plan, feature_id):
    return f"swarm/{_slug(plan.get('id', 'plan'))}/{_slug(feature_id)}"


def next_revision_branch(branch):
    """`swarm/p/f` -> `swarm/p/f-r2` -> `swarm/p/f-r3` ..."""
    m = re.search(r"-r(\d+)$", branch)
    if m:
        return f"{branch[:m.start()]}-r{int(m.group(1)) + 1}"
    return f"{branch}-r2"


def redact(text, extra_paths=()):
    """Strip absolute user paths and common credential shapes before text is
    published on a PR."""
    text = str(text or "")
    for p in extra_paths:
        for variant in {str(p), str(p).replace("\\", "/")}:
            if len(variant) > 3:
                text = text.replace(variant, "<repo>")
    for pattern, repl in _REDACTIONS:
        text = pattern.sub(repl, text)
    return text


def _position(feats, feature):
    """1-based position of `feature` in the plan, matched by id."""
    for i, f in enumerate(feats):
        if f.get("id") == feature.get("id"):
            return i + 1
    return 1


# Headings of the PR text the swarm adds itself, by plan language. The
# description proper is the architect's, written in that language.
PR_TEXT = {
    "es": {"summary": "Resumen", "acceptance": "Criterios de aceptación",
           "series": "Parte {i} de {n}.", "previous": "PR anterior: {url}"},
    "en": {"summary": "Summary", "acceptance": "Acceptance criteria",
           "series": "Part {i} of {n}.", "previous": "Previous PR: {url}"},
}


def pr_language(plan):
    lang = str(plan.get("language") or "").strip().lower()[:2]
    return lang if lang in PR_TEXT else "en"


def pr_title(plan, feature):
    feats = planlib._features(plan)
    index = _position(feats, feature)
    return f"{feature.get('title', feature.get('id', ''))} ({index}/{len(feats)})"


def build_pr_body(plan, feature, metrics=None, previous_url=""):
    """PR description for a human reviewer, in the plan's language.

    The architect's completion report IS the description (what changed, by
    area, how, how to test it). When it already has its own headings it is
    used as written; otherwise it goes under a summary heading after the
    feature's summary. Nothing names the roles or the swarm, and the plan
    metrics stay in the plan (`swarm-kura plan status`): `metrics` is kept
    in the signature for callers, not printed.

    The plan, specs and briefs live in the ignored `.swarmforge/plan/`
    directory, so they are never part of the pushed commit."""
    text = PR_TEXT[pr_language(plan)]
    feats = planlib._features(plan)
    index = _position(feats, feature)
    report = str(feature.get("report", "")).strip()[:MAX_REPORT_CHARS]
    summary = str(feature.get("summary", "")).strip()
    if re.search(r"(?m)^#{1,3} ", report):
        lines = [report, ""]
    else:
        lines = [f"## {text['summary']}", ""]
        lines += [part for part in (summary, report) if part]
        lines.append("")
    acceptance = [a for a in feature.get("acceptance", []) if str(a).strip()]
    if acceptance:
        lines += [f"## {text['acceptance']}", ""]
        lines += [f"- [ ] {a}" for a in acceptance]
        lines.append("")
    footer = text["series"].format(i=index, n=len(feats))
    if previous_url:
        footer += " " + text["previous"].format(url=previous_url)
    lines.append(footer)
    return "\n".join(lines).rstrip() + "\n"


def extract_report(body):
    """The architect's free-form report inside a delivered handoff body."""
    kept = []
    for line in str(body or "").splitlines():
        if line.startswith("Re-read your role and constitution.") or line.startswith(("merge_and_process ", "work_in ")):
            continue
        kept.append(line)
    return "\n".join(kept).strip()[:MAX_REPORT_CHARS]


def swarm_owned_untracked(porcelain_path):
    """True for a `git status --porcelain` untracked path under SWARM_OWNED_UNTRACKED."""
    return worktree_ops.swarm_owned_untracked(porcelain_path)


def _same_path(a, b):
    return os.path.normcase(os.path.abspath(str(a))) == os.path.normcase(os.path.abspath(str(b)))


def roles_from_tsv(path):
    """role -> {worktree-name, worktree-path} from roles.tsv (same file the daemon reads)."""
    return worktree_ops.roles_from_tsv(path)


# --- the flow -----------------------------------------------------------------

class PlanFlow:
    def __init__(self, project_root, git=run_git, gh=run_gh, log=None, clock=time.monotonic,
                 poll_interval=None, synchronous=True, git_timeout=GIT_TIMEOUT,
                 gh_timeout=GH_TIMEOUT, push_timeout=PUSH_TIMEOUT, fetch_timeout=FETCH_TIMEOUT):
        self.root = Path(project_root)
        self.plan_dir = self.root / ".swarmforge" / "plan"
        self.git = git
        self.gh = gh
        self.extra_log = log
        self.clock = clock
        self.poll_interval = poll_interval_s() if poll_interval is None else poll_interval
        self.synchronous = synchronous
        self.t_git, self.t_gh = git_timeout, gh_timeout
        self.t_push, self.t_fetch = push_timeout, fetch_timeout
        self._next_poll = None        # earliest clock() of the next poll; set AFTER a poll ends
        self._failures = 0            # consecutive failed polls (drives the backoff)
        self._poll_pending = False    # a poll job is queued or running (async mode)
        self._deferrals = {}          # feature id -> consecutive sync deferrals
        self._defer_until = 0.0       # sync retry is skipped until this clock() value
        self._last_deferral = None
        self._blocked_roles = {}      # role -> (worktree-name, path, reason) not synced yet
        self._noted = set()           # one-time note keys (per process)
        self._queue = None
        self._worker = None
        self._worker_lock = threading.Lock()

    # -- logging --

    def _log(self, *parts):
        line = f"{now_iso()} {' '.join(str(p) for p in parts)}\n"
        try:
            logs = self.root / ".swarmforge" / "logs"
            logs.mkdir(parents=True, exist_ok=True)
            with (logs / "plan-flow.log").open("a", encoding="utf-8") as f:
                f.write(line)
        except OSError:
            pass
        if self.extra_log is not None:
            try:
                self.extra_log("plan-flow", *parts)
            except Exception:  # noqa: BLE001 - logging must never break the flow
                pass

    # -- worker thread --

    def _ensure_worker(self):
        with self._worker_lock:
            if self._worker is not None and self._worker.is_alive():
                return
            self._queue = queue.Queue()
            self._worker = threading.Thread(
                target=self._worker_loop, args=(self._queue,), name="plan-flow", daemon=True)
            self._worker.start()

    def _worker_loop(self, jobs):
        while True:
            item = jobs.get()
            if item is None:
                return
            kind, args = item
            try:
                if kind == "delivered":
                    self._on_delivered(*args)
                elif kind == "poll":
                    self._poll(*args)
            except Exception as e:  # noqa: BLE001 - the worker must survive any job
                self._log("worker-error", kind, repr(e))
            finally:
                if kind == "poll":
                    self._poll_pending = False

    def _submit(self, kind, *args):
        self._ensure_worker()
        self._queue.put((kind, args))

    def close(self, timeout=5):
        """Stop the worker after the queued jobs; never blocks longer than `timeout`."""
        with self._worker_lock:
            worker, jobs = self._worker, self._queue
            self._worker = None
        if worker is not None and jobs is not None:
            jobs.put(None)
            worker.join(timeout)

    # -- git helpers --

    def _g(self, *args, cwd=None, timeout=None):
        return self.git(list(args), cwd=cwd or self.root, timeout=timeout or self.t_git)

    def _has_origin(self):
        return self._g("remote", "get-url", "origin").rc == 0

    def _origin_url(self):
        r = self._g("remote", "get-url", "origin")
        return r.out if r.rc == 0 else ""

    def _resolve(self, rev, cwd=None):
        r = self._g("rev-parse", "--verify", "--quiet", f"{rev}^{{commit}}", cwd=cwd)
        return r.out if r.rc == 0 and r.out else ""

    def _is_ancestor(self, older, newer, cwd=None):
        return self._g("merge-base", "--is-ancestor", older, newer, cwd=cwd).rc == 0

    def _feature_branch(self, plan, feature):
        return feature.get("pub_branch") or branch_name(plan, feature["id"])

    def _targets(self, plan):
        """(base branch, error). The base must be a safe branch name and, together
        with the origin URL, must equal what was pinned when the human approved."""
        base = plan.get("base_branch")
        base = base.strip() if isinstance(base, str) and base.strip() else (
            planlib.detect_base_branch(self.root) or "")
        if not planlib.valid_base_branch(base):
            return "", f"the base branch {base!r} is empty or not a safe branch name"
        planlib.pin_current_targets(self.plan_dir)  # only acts on pre-pinning approvals
        pins = planlib.approval_pins(self.plan_dir)
        if pins is None:
            return "", ("no approval record with pinned delivery targets exists; "
                        "ask the user to run `swarm-kura plan approve` again")
        if pins["base_branch"] != base:
            return "", (f"base_branch is '{base}' but '{pins['base_branch']}' was approved; "
                        "ask the user to run `swarm-kura plan approve` again if the change is intended")
        url = self._origin_url()
        if url and url != pins["origin_url"]:
            return "", ("the origin remote URL changed since the plan was approved; "
                        "ask the user to check it and run `swarm-kura plan approve` again")
        return base, ""

    def _base_ref(self, base):
        """Ref that holds the merged state: `origin/<base>` when a remote exists."""
        return f"origin/{base}" if self._has_origin() else base

    # -- 1. publish --------------------------------------------------------------

    def on_delivered(self, roles, sender, headers, recipients, body=""):
        """Daemon hook, called after a handoff was delivered. Acts only on the
        completion handoff of a plan feature (architect -> specifier, or the
        duo's reviewer -> specifier with verdict pass). Never raises and, in the
        daemon, returns immediately (the work runs on the worker)."""
        try:
            if not is_completion(sender, recipients, headers.get("type"),
                                 headers.get("verdict"), team.team_of(roles)):
                return
            if not headers.get("task"):
                return
            headers = dict(headers, role=headers.get("role") or sender)
            if self.synchronous:
                self._on_delivered(roles, headers, body)
            else:
                self._submit("delivered", roles, dict(headers), body)
        except Exception as e:  # noqa: BLE001
            self._log("publish-error", repr(e))

    def _on_delivered(self, roles, headers, body):
        task = headers["task"]
        try:
            if not planlib.exists(self.plan_dir):
                return
            plan = planlib.load(self.plan_dir)
            feature = planlib.feature_by_id(plan, task)
            if feature is None:
                return
            if feature.get("status") != "awaiting_merge":
                self._log("publish-skipped", task, f"status is '{feature.get('status')}', not awaiting_merge")
                return
            final = self._resolve_handoff_commit(roles, headers.get("commit", ""), headers.get("role", ""))
            if not final:
                self._log("publish-skipped", task, "handoff commit does not resolve")
                return
            planlib.update_feature(self.plan_dir, task, final_commit=final, report=extract_report(body) or None)
            if plan.get("auto_publish", True) is False:
                self._log("publish-skipped", task, "auto_publish is false")
                return
            result = self.publish(task)
            if not result.ok:
                self._notify_publish_failure(roles, task, result.message)
        except Exception as e:  # noqa: BLE001
            self._log("publish-error", repr(e))
            self._notify_publish_failure(roles, task, f"unexpected error: {e!r}")

    def _resolve_handoff_commit(self, roles, short, sender=""):
        """Full hash of the handoff's commit. An abbreviation that git reports as
        ambiguous falls back to the closing role's branch tip when that tip matches."""
        closer = sender or team.CLOSER[team.team_of(roles)]
        info = roles.get(closer) or {}
        path = info.get("worktree-path") or None
        if not short:
            return ""
        full = self._resolve(short, cwd=path) or self._resolve(short)
        if full:
            return full
        name = info.get("worktree-name") or closer
        tip = self._resolve(f"refs/heads/swarmforge-{name}")
        if tip and tip.startswith(short):
            return tip
        for wave in planlib.WAVE_NAMES:
            tip = self._resolve(f"refs/heads/swarmforge-{wave}")
            if tip and tip.startswith(short):
                return tip
        return ""

    def _closer_branch(self, feature, roles=None):
        """Branch that holds the closing role's work on a feature."""
        if roles is None:
            roles = roles_from_tsv(self.root / ".swarmforge" / "roles.tsv")
        wave = (feature or {}).get("worktree")
        closer = team.CLOSER[team.team_of(roles)]
        name = wave or (roles.get(closer) or {}).get("worktree-name") or closer
        return f"swarmforge-{name}"

    def publish(self, feature_id):
        """Push the feature's final commit to its own branch and open a PR.
        Returns PublishResult; never raises for git/gh problems."""
        try:
            return self._publish(feature_id)
        except planlib.PlanError as e:
            return PublishResult(False, str(e), "")

    def _publish(self, feature_id):
        plan = planlib.load(self.plan_dir)
        feature = planlib.feature_by_id(plan, feature_id)
        if feature is None:
            return PublishResult(False, f"Unknown feature '{feature_id}'.", "")
        if feature.get("status") != "awaiting_merge":
            return PublishResult(
                False, f"Feature '{feature_id}' is '{feature.get('status')}', not 'awaiting_merge'.", "")
        republish = bool(feature.get("pr_closed_at"))
        if feature.get("pr_url") and not republish:
            return PublishResult(True, f"Already published: {feature['pr_url']}", feature["pr_url"])
        final = self._resolve(feature.get("final_commit") or "")
        if not final:
            # The completion handoff was never seen: fall back to the closing role's branch tip.
            fallback = self._closer_branch(feature)
            final = self._resolve(f"refs/heads/{fallback}")
            if not final:
                return PublishResult(False, "The feature has no usable final commit recorded.", "")
            planlib.update_feature(self.plan_dir, feature_id, final_commit=final)
            self._log("publish-fallback", feature_id, f"using the {fallback} tip {final[:10]}")
        base, err = self._targets(plan)
        if err:
            return PublishResult(False, f"Refusing to publish: {err}.", "")
        if not self._has_origin():
            return PublishResult(False, "This repository has no 'origin' remote.", "")
        recorded_base = feature.get("base_commit")
        if recorded_base and not self._is_ancestor(recorded_base, final):
            return PublishResult(
                False, f"The final commit {final[:10]} does not descend from the recorded base "
                       f"commit {str(recorded_base)[:10]}; refusing to push it.", "")
        leaked = self._swarm_files_in(recorded_base or base, final)
        if leaked:
            shown = ", ".join(leaked[:10]) + (f" (+{len(leaked) - 10} more)" if len(leaked) > 10 else "")
            return PublishResult(
                False, f"The final commit {final[:10]} adds or changes swarm files, which are never "
                       f"published: {shown}. Remove them from the commit (they belong in "
                       f".swarmforge/acceptance/ or stay untracked) and hand the feature over again.", "")
        branch = self._feature_branch(plan, feature)
        if republish:
            branch = next_revision_branch(branch)
        for attempt in (1, 2):
            if branch == base or self._g("check-ref-format", f"refs/heads/{branch}").rc != 0:
                return PublishResult(False, f"Refusing to push to unsafe branch name '{branch}'.", "")
            # The exact commit goes to its own branch; the master checkout is not
            # touched and there is no --force, so an existing branch is never rewritten.
            pushed = self._g("push", "origin", f"{final}:refs/heads/{branch}", timeout=self.t_push)
            if pushed.rc == 0:
                break
            if attempt == 1 and re.search(r"rejected|non-fast-forward|fetch first", pushed.err, re.I):
                branch = next_revision_branch(branch)  # stale branch from an older cycle
                continue
            return PublishResult(False, f"git push failed: {pushed.err or pushed.out}", "")

        feats = planlib._features(plan)
        index = _position(feats, feature) - 1
        previous_url = next((f["pr_url"] for f in reversed(feats[:index]) if f.get("pr_url")), "")
        metrics = None
        if recorded_base:
            metrics = planlib.compute_metrics(
                recorded_base, final, feature.get("allowed_paths") or [], cwd=self.root)
        metrics = metrics or feature.get("metrics")
        body = redact(build_pr_body(plan, feature, metrics, previous_url), [self.root])
        url = self._open_pr(plan, feature, base, branch, final, body)
        if not url:
            return PublishResult(
                False, f"The commit was pushed to '{branch}' but gh pr create failed: "
                       f"{self._last_gh_error or 'no PR url returned'}", "")
        planlib.update_feature(self.plan_dir, feature_id, pr_url=url, published_at=now_iso(),
                               pub_branch=branch, pr_closed_at=None,
                               **({"metrics": metrics} if metrics else {}))
        self._log("published", feature_id, url)
        return PublishResult(True, f"Published {feature_id}: {url}", url)

    _last_gh_error = ""

    def _swarm_files_in(self, base, final):
        """Paths of the swarm (features/, acceptance/, .swarmforge/...) that
        the commit changes relative to its base."""
        diff = self._g("diff", "--name-only", "--no-renames", "--diff-filter=ACMR", base, final)
        if diff.rc != 0:
            return []
        return git_guard.swarm_paths_in(diff.out.splitlines(), Path(self.root))

    def _open_pr(self, plan, feature, base, branch, final, body):
        """Create the PR (body through a temp file) or reuse an OPEN one that
        points at exactly this commit. Returns the URL or ''."""
        fd, tmp_name = tempfile.mkstemp(prefix="swarm-pr-", suffix=".md")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(body)
            created = self.gh(
                ["pr", "create", "--base", base, "--head", branch,
                 "--title", pr_title(plan, feature), "--body-file", tmp_name],
                cwd=self.root, timeout=self.t_gh)
        finally:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
        self._last_gh_error = created.err or created.out
        if created.rc == 0:
            url = next((ln.strip() for ln in reversed(created.out.splitlines())
                        if ln.strip().startswith("http")), "")
            if url:
                return url
        # The PR may already exist for this branch (a retry). Reuse it only when
        # it is open and is exactly this commit on this base; an old merged or
        # closed PR of the same branch name must never be adopted.
        viewed = self.gh(["pr", "view", branch, "--json", f"url,{PR_FIELDS}"],
                         cwd=self.root, timeout=self.t_gh)
        if viewed.rc == 0:
            data = self._json(viewed.out)
            if (isinstance(data, dict) and data.get("state") == "OPEN"
                    and self._pr_matches(data, base, branch, final)):
                return str(data.get("url") or "")
        return ""

    @staticmethod
    def _json(text):
        try:
            return json.loads(text)
        except ValueError:
            return None

    @staticmethod
    def _pr_matches(data, base, branch, final):
        return (data.get("baseRefName") == base and data.get("headRefName") == branch
                and bool(final) and data.get("headRefOid") == final)

    def _notify_publish_failure(self, roles, task, why):
        self._log("publish-failed", task, why)
        try:
            feature = planlib.feature_by_id(planlib.load(self.plan_dir), task)
            branch = self._closer_branch(feature, roles)
            self._send_note(
                roles, f"PR for '{task}' not opened; run: swarm-kura plan publish {task}"[:80],
                f"SwarmForge could not publish feature '{task}' automatically.\n\nReason: {why}\n\n"
                f"The feature stays 'awaiting_merge'. Tell the user, who can fix the cause "
                f"(remote, gh login) and run `swarm-kura plan publish {task}`, or push the "
                f"`{branch}` branch and open the PR by hand. Merge detection keeps "
                f"working once the commit lands on the base branch. Without gh and a login, "
                f"squash or rebase merges cannot be detected: the user then runs "
                f"`swarm-kura plan set-status {task} merged`.")
        except Exception as e:  # noqa: BLE001
            self._log("notify-error", repr(e))

    # -- 2. merge detection --------------------------------------------------------

    def poll_merges(self, roles=None, force=False):
        """Rate-limited. Detect merged PRs, then sync and advance. Returns a list
        of short action descriptions. Never raises. In the daemon it only queues
        the poll for the worker and returns [] at once."""
        try:
            if self.synchronous:
                if not force and self._next_poll is not None and self.clock() < self._next_poll:
                    return []
                return self._poll(roles or {}, force)
            if self._poll_pending:
                return []
            if not force and self._next_poll is not None and self.clock() < self._next_poll:
                return []
            self._poll_pending = True
            try:
                self._submit("poll", roles or {}, force)
            except Exception:
                self._poll_pending = False
                raise
        except Exception as e:  # noqa: BLE001
            self._log("poll-error", repr(e))
        return []

    def _poll_delay(self):
        if self._failures <= 0:
            return self.poll_interval
        return min(BACKOFF_CAP_S, max(self.poll_interval, 1) * (2 ** min(self._failures, 10)))

    def _poll(self, roles, force):
        actions = []
        failed = False
        try:
            if not planlib.exists(self.plan_dir):
                return actions
            plan = self._load_migrated()
            feats = planlib._features(plan)
            awaiting = [f for f in feats if f.get("status") == "awaiting_merge" and not f.get("pr_closed_at")]
            unsynced = [f for f in feats if f.get("status") == "merged" and not f.get("synced_at")]
            if not awaiting and not unsynced:
                # Nothing to merge, but a role that could not be moved in an
                # earlier sync may be ready now: no role may stay on a stale
                # base forever.
                if self._blocked_roles and (force or self.clock() >= self._defer_until):
                    actions += self._retry_blocked(roles)
                return actions
            base, err = self._targets(plan)
            if err:
                self._refuse(roles, err)
                return actions
            fetch_state = None
            if self._has_origin():
                fetched = self._g("fetch", "origin", timeout=self.t_fetch)  # once per poll
                fetch_state = fetched.rc == 0
                if not fetch_state:
                    self._log("fetch-failed", fetched.err)
                    failed = True
            for f in awaiting:
                try:
                    kind, detail = self._detect(plan, f, base, roles)
                    if kind == "merged":
                        planlib.mark_merged(self.plan_dir, f["id"], detail)
                        planlib.update_feature(self.plan_dir, f["id"], merge_source="detected")
                        self._log("merged", f["id"], detail or "(reachable from base)")
                        actions.append(f"feature '{f['id']}' merged")
                    elif kind == "closed":
                        self._on_closed(roles, f)
                except planlib.PlanError as e:
                    self._log("poll-error", f["id"], str(e))
            if force or self.clock() >= self._defer_until:
                actions += self._sync_pending(roles, fetch_state)
        except Exception as e:  # noqa: BLE001
            self._log("poll-error", repr(e))
            failed = True
        finally:
            self._failures = self._failures + 1 if failed else 0
            self._next_poll = self.clock() + self._poll_delay()
        return actions

    def _load_migrated(self):
        plan = planlib.load(self.plan_dir)
        if plan.get("flow_version", 0) < planlib.FLOW_VERSION:
            with planlib.plan_lock(self.plan_dir):
                plan = planlib.load(self.plan_dir)
                if planlib.migrate_flow(plan):
                    planlib.save(self.plan_dir, plan)
                    self._log("migrated", "plan marked as flow version", planlib.FLOW_VERSION)
        return plan

    def _detect(self, plan, feature, base, roles):
        """('merged', merge commit or '') | ('closed', '') | ('none', '').

        gh answers are trusted only when they describe exactly this feature:
        base == the pinned base, head == its swarm branch, head oid == the
        recorded final commit. Anything else is ignored (and reported once)."""
        final = feature.get("final_commit") or ""
        branch = self._feature_branch(plan, feature)
        closed = False
        view = self.gh(["pr", "view", feature.get("pr_url") or branch, "--json", PR_FIELDS],
                       cwd=self.root, timeout=self.t_gh)
        if view.rc == 0:
            data = self._json(view.out)
            if isinstance(data, dict) and self._pr_matches(data, base, branch, final):
                if data.get("state") == "MERGED":
                    return "merged", (data.get("mergeCommit") or {}).get("oid") or ""
                closed = data.get("state") == "CLOSED"
            else:
                self._mismatch(roles, feature, data)
        if final:
            # Squash and rebase merges leave the commit unreachable; gh sees them.
            listed = self.gh(["pr", "list", "--state", "merged", "--head", branch, "--base", base,
                              "--json", PR_FIELDS], cwd=self.root, timeout=self.t_gh)
            if listed.rc == 0:
                items = self._json(listed.out)
                for item in items if isinstance(items, list) else []:
                    if (isinstance(item, dict) and item.get("state", "MERGED") == "MERGED"
                            and self._pr_matches(item, base, branch, final)):
                        return "merged", (item.get("mergeCommit") or {}).get("oid") or ""
            if self._is_ancestor(final, self._base_ref(base)):
                return "merged", ""
        if closed:
            return "closed", ""
        return "none", ""

    def _mismatch(self, roles, feature, data):
        fid = feature["id"]
        self._log("pr-mismatch", fid, "ignoring a gh answer that does not match this feature",
                  json.dumps(data)[:300] if data is not None else "unparseable")
        self._note_once(
            roles, f"mismatch:{fid}", f"PR data for '{fid}' does not match; ignored."[:80],
            f"gh returned a pull request for feature '{fid}' whose base branch, head branch or head "
            f"commit do not match what SwarmForge published, so it was ignored and the feature is "
            f"not treated as merged. Tell the user to check the PR "
            f"({feature.get('pr_url') or 'no url recorded'}) and, if it really was merged, run "
            f"`swarm-kura plan set-status {fid} merged`.")

    def _on_closed(self, roles, feature):
        fid = feature["id"]
        planlib.update_feature(self.plan_dir, fid, pr_closed_at=now_iso())
        self._log("pr-closed", fid, feature.get("pr_url", ""))
        self._note_once(
            roles, f"closed:{fid}:{feature.get('pr_url', '')}",
            f"PR for '{fid}' was closed without merging."[:80],
            f"The PR of feature '{fid}' ({feature.get('pr_url', 'no url')}) was closed without being "
            f"merged. SwarmForge stopped polling this feature. Tell the user: to publish it again "
            f"they run `swarm-kura plan publish {fid}` (a fresh branch is used), or they send the feature "
            f"back with `swarm-kura plan set-status {fid} coding`.")

    # -- 3. sync -------------------------------------------------------------------

    def _sync_pending(self, roles, fetch_state=None):
        try:
            with planlib.plan_lock(self.plan_dir, "plan-flow.lock", stale=FLOW_LOCK_STALE_S):
                plan = planlib.load(self.plan_dir)  # re-read under the lock
                if planlib.in_progress_features(plan):
                    return []  # a feature is running: resetting worktrees now would hurt it
                unsynced = [f for f in planlib._features(plan)
                            if f.get("status") == "merged" and not f.get("synced_at")]
                if not unsynced:
                    # Nothing new to sync, but a role that could not be moved in
                    # an earlier sync may be ready now: no role may stay on a
                    # stale base forever.
                    return self._retry_blocked_unlocked(roles)
                delivered = [f for f in unsynced if self._merged_through_delivery(f)]
                return self._sync_locked((delivered or unsynced)[-1]["id"], roles, fetch_state)
        except planlib.PlanError as e:
            self._log("sync-error", str(e))
            return []

    @staticmethod
    def _merged_through_delivery(feature):
        return bool(feature.get("merge_commit") or feature.get("pr_url") or feature.get("merge_source"))

    def _mark_synced(self, features):
        for f in features:
            planlib.update_feature(self.plan_dir, f["id"], synced_at=now_iso())

    def _retry_blocked(self, roles):
        """Move the worktrees a previous sync could not move. Takes the lock."""
        if not self._blocked_roles:
            return []
        try:
            with planlib.plan_lock(self.plan_dir, "plan-flow.lock", stale=FLOW_LOCK_STALE_S):
                return self._retry_blocked_unlocked(roles)
        except planlib.PlanError as e:
            self._log("sync-error", str(e))
            return []

    def _retry_blocked_unlocked(self, roles):
        """Move the worktrees a previous sync could not move. Returns the
        actions (empty when nothing changed)."""
        if not self._blocked_roles:
            return []
        plan = planlib.load(self.plan_dir)
        base, err = self._targets(plan)
        if err:
            return []
        head = self._resolve(f"origin/{base}" if self._has_origin() else base)
        if not head:
            return []
        # The role that holds the feature in progress keeps its worktree: moving
        # it would move the work that is being done. The other roles can catch
        # up (the blocker check below already proves they are idle and clean).
        busy = self._roles_working(plan, team.team_of(roles))
        actions = []
        still = {}
        for role, (name, path, why) in self._blocked_roles.items():
            if role in busy:
                still[role] = (name, path, why)
                continue
            if not Path(path).is_dir():
                continue
            blocker = self._worktree_blocker(role, name, path, head, "")
            if blocker:
                still[role] = (name, path, blocker)
                continue
            moved = self._g("checkout", "-q", "-B", f"swarmforge-{name}", head, cwd=path)
            if moved.rc != 0:
                still[role] = (name, path, f"checkout failed ({moved.err})")
                continue
            self._log("worktree-synced", role, head[:10], "(retry)")
            actions.append(f"synced the {role} worktree to {head[:10]}")
        self._blocked_roles = still
        return actions

    @staticmethod
    def _roles_working(plan, team_=team.QUAD):
        """The roles that hold a feature in progress."""
        holders = team.HOLDER[team_]
        return {holders[f.get("status")] for f in planlib._features(plan) if f.get("status") in holders}

    def sync_and_advance(self, feature_id, roles, fetch_state=None):
        """Bring the checkout and idle worktrees up to the merged base, then
        dispatch the next feature. Returns action descriptions; an empty list
        means it was deferred and will be retried on a later poll. Decide and
        act happen under one cross-process lock (daemon vs `swarm-kura plan sync`)."""
        try:
            with planlib.plan_lock(self.plan_dir, "plan-flow.lock", stale=FLOW_LOCK_STALE_S):
                return self._sync_locked(feature_id, roles, fetch_state)
        except planlib.PlanError as e:
            self._log("sync-error", str(e))
            return []

    def _sync_locked(self, feature_id, roles, fetch_state):
        plan = planlib.load(self.plan_dir)
        feature = planlib.feature_by_id(plan, feature_id)
        if (feature is None or feature.get("status") != "merged" or feature.get("synced_at")
                or planlib.in_progress_features(plan)):
            return []  # another process got here first, or the state moved on
        merged = [f for f in planlib._features(plan)
                  if f.get("status") == "merged" and not f.get("synced_at")]
        base, err = self._targets(plan)
        if err:
            self._refuse(roles, err)
            return []
        has_origin = self._has_origin()
        if has_origin:
            if fetch_state is None:
                fetched = self._g("fetch", "origin", timeout=self.t_fetch)
                fetch_state, fetch_err = fetched.rc == 0, fetched.err
            else:
                fetch_err = "see the previous log line"
            if not fetch_state:
                self._defer(roles, feature, f"git fetch failed: {fetch_err}")
                return []
        target = f"origin/{base}" if has_origin else base
        head = self._resolve(target)
        if not head:
            self._defer(roles, feature, f"{target} does not resolve")
            return []

        warnings = []
        skipped = self._fast_forward_master(base, target, has_origin)
        if skipped:
            warnings.append(skipped)

        # Merged by hand with no PR, merge commit or detection behind it: we do
        # not know what the human merged, so the worktrees are NOT reset.
        manual = not any(self._merged_through_delivery(f) for f in merged)
        if manual:
            self._log("sync-manual", feature_id,
                      "marked merged by hand without a PR or merge commit: master fast-forward "
                      "attempted, worktrees left untouched, next feature not auto-dispatched")
            self._mark_synced(merged)
            return [self._advance_manual(feature_id, roles, warnings)]

        final = feature.get("final_commit") or ""
        safe, blocked = [], []
        for role, info in roles.items():
            name, path = info.get("worktree-name", ""), info.get("worktree-path", "")
            if not path or name in NO_WORKTREE or _same_path(path, self.root) or not Path(path).is_dir():
                continue
            why = self._worktree_blocker(role, name, path, head, final)
            if why:
                blocked.append((role, name, path, why))
            else:
                safe.append((role, name, path))
        # Per role, not all or nothing: one blocked worktree must not keep every
        # other role on the pre-merge base. Each role that can be moved is moved
        # on its own, and the blocked ones are reported by name.
        failed = []
        for role, name, path in safe:
            moved = self._g("checkout", "-q", "-B", f"swarmforge-{name}", head, cwd=path)
            if moved.rc != 0:
                why = f"checkout failed ({moved.err})"
                failed.append(f"{role} ({path}): {why}")
                blocked.append((role, name, path, why))
            else:
                self._log("worktree-synced", role, head[:10])
        for role, name, path, why in blocked:
            self._log("worktree-blocked", role, why)
        self._blocked_roles = {role: (name, path, why) for role, name, path, why in blocked}
        if failed:
            self._defer(roles, feature, "; ".join(failed))
            return []
        # The implementer (the coder, or the duo's specifier) builds the next
        # feature: without the merged base under it the work would stack on
        # commits the base branch does not contain, and the PR would be refused
        # at publish time. So it blocks the dispatch; the other roles do not
        # (they are retried on a later poll).
        implementer = team.IMPLEMENTER[team.team_of(roles)]
        coder_blocked = next(
            (f"{role} ({path}): {why}" for role, name, path, why in blocked if role == implementer), "")
        if coder_blocked:
            self._defer(roles, feature, coder_blocked)
            return []
        if blocked:
            self._note_blocked_roles(roles, blocked)

        self._last_deferral = None
        self._deferrals.pop(feature_id, None)
        self._defer_until = 0.0
        actions = [f"synced worktrees to {head[:10]}"]
        actions.append(self._advance(feature_id, roles, head, warnings))
        self._mark_synced(merged)
        return actions

    def _note_blocked_roles(self, roles, blocked):
        """Tell the specifier which role could not be moved onto the merged base."""
        detail = "; ".join(f"{role}: {why}" for role, name, path, why in blocked)
        self._log("sync-partial", detail)
        self._note_once(
            roles, f"blocked:{detail}",
            f"Worktree not synced: {blocked[0][0]}."[:80],
            f"Some role worktrees could not be moved onto the merged base commit: {detail}. "
            f"The other roles were updated and the next feature was dispatched, but the "
            f"listed worktrees are still on the previous base. Tell the user: finish or "
            f"discard that work (commit, stash or abort the git operation, empty the "
            f"outbox) and SwarmForge retries on its own, or they run `swarm-kura plan sync`.")

    def _worktree_blocker(self, role, name, path, head, final):
        """Why this worktree must not be reset now ('' = safe). May create a
        backup ref for local commits the reset would orphan."""
        wt = Path(path)
        if pending_work(wt):
            return "has pending inbox work"
        outbox = wt / ".swarmforge" / "handoffs" / "outbox"
        if outbox.is_dir() and any(p.is_file() for p in outbox.rglob("*")):
            return "has unsent outbox handoffs"
        for state_path in worktree_ops.GUARDED_STATE_PATHS:
            r = self._g("rev-parse", "--git-path", state_path, cwd=path)
            if r.rc != 0:
                return f"git state could not be inspected ({r.err})"
            p = Path(r.out)
            if not p.is_absolute():
                p = wt / p
            if p.exists():
                return f"has an unfinished git operation ({state_path})"
        head_ref = self._g("symbolic-ref", "-q", "HEAD", cwd=path)
        if head_ref.rc != 0:
            return "HEAD is detached"
        if head_ref.out != f"refs/heads/swarmforge-{name}":
            return f"is on '{head_ref.out}', not swarmforge-{name}"
        status = self._g("status", "--porcelain", "--ignored", cwd=path)
        if status.rc != 0:
            return f"git status failed ({status.err})"
        entries = worktree_ops.parse_status(status.out)
        collide_check = []
        for kind, name in entries:
            if kind == worktree_ops.IGNORED:
                collide_check.append(("ignored", name))
            elif kind == worktree_ops.UNTRACKED and swarm_owned_untracked(name):
                collide_check.append(("untracked", name))  # checkout must not overwrite it either
            else:
                return "has uncommitted or untracked changes"
        for kind, line in collide_check:
            ignored = line.strip().strip('"')
            tracked = self._g("ls-tree", "-r", "--name-only", head, "--", ignored, cwd=path)
            if tracked.rc != 0 or tracked.out:
                if kind == "untracked":
                    return (f"untracked path '{ignored}' collides with files that are tracked in the "
                            f"new base; move or delete that untracked copy so the worktree can be updated")
                return f"ignored path '{ignored}' collides with files in the new base"
        old = self._g("rev-parse", "--verify", "--quiet", "HEAD", cwd=path)
        if old.rc == 0 and old.out:
            tip = old.out
            if not self._is_ancestor(tip, head, cwd=path) and not (
                    final and self._is_ancestor(tip, final, cwd=path)):
                stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
                ref = f"refs/swarmforge/backup/{role}/{stamp}"
                made = self._g("update-ref", ref, tip, cwd=path)
                if made.rc != 0:
                    return f"has local commits that cannot be backed up ({made.err})"
                self._log("backup-ref", role, ref, tip)
        return ""

    def _defer(self, roles, feature, why):
        fid = feature["id"]
        count = self._deferrals[fid] = self._deferrals.get(fid, 0) + 1
        self._defer_until = self.clock() + min(BACKOFF_CAP_S, max(self.poll_interval, 1) * (2 ** (count - 1)))
        message = f"sync of '{fid}' deferred: {why}"
        if message != self._last_deferral:  # log changes only, not every poll
            self._last_deferral = message
            self._log("sync-deferred", fid, why,
                      "- the next feature is NOT dispatched until the sync succeeds; retrying")
        if count >= DEFER_NOTE_AFTER and not feature.get("defer_noted_at"):
            try:
                self._send_note(
                    roles, f"Sync of '{fid}' keeps being deferred."[:80],
                    f"Feature '{fid}' was merged but the worktrees could not be synced after {count} "
                    f"attempts. What blocks it: {why}. Tell the user to finish or discard that work "
                    f"(commit, stash or abort the git operation, empty the outbox); SwarmForge retries "
                    f"on its own, or the user runs `swarm-kura plan sync`.")
                planlib.update_feature(self.plan_dir, fid, defer_noted_at=now_iso())
            except Exception as e:  # noqa: BLE001
                self._log("notify-error", repr(e))

    def _refuse(self, roles, err):
        self._log("refused", err)
        self._note_once(
            roles, f"refused:{err}", "SwarmForge refused to deliver the plan."[:80],
            f"SwarmForge will not push, open PRs or sync worktrees for this plan: {err}. "
            f"Tell the user; nothing was changed.")

    def _fast_forward_master(self, base, target, has_origin):
        """Returns a reason string when the master checkout was NOT updated."""
        current = self._g("rev-parse", "--abbrev-ref", "HEAD")
        if current.rc != 0 or current.out != base:
            return f"the master checkout is on '{current.out or '?'}', not '{base}'; it was not updated"
        dirty = self._g("status", "--porcelain", "--untracked-files=no")
        if dirty.rc != 0 or dirty.out:
            return "the master checkout has uncommitted changes; it was not updated"
        if not has_origin:
            return ""
        merged = self._g("merge", "--ff-only", "-q", target)
        if merged.rc != 0:
            return f"the master checkout could not be fast-forwarded ({merged.err}); update it by hand"
        return ""

    # -- 4. dispatch ---------------------------------------------------------------

    def rebase_feature(self, feature_id, roles=None):
        """Bring the role worktrees back onto the base and reopen the feature.

        The supported recovery path for a feature that got stuck: every
        worktree is put back on the base commit (the local commits that would
        be dropped are kept in a backup ref) and the feature goes back to
        `pending`, ready to be handed to the coder again.

        The coder is reset even when it holds work that is not in the base
        (the human asked for it); the other roles are only moved when they are
        idle and clean, and the ones that could not be moved are named.

        Returns (ok, message)."""
        try:
            plan = planlib.load(self.plan_dir)
        except planlib.PlanError as e:
            return False, str(e)
        feature = planlib.feature_by_id(plan, feature_id)
        if feature is None:
            return False, f"Unknown feature '{feature_id}'."
        base, err = self._targets(plan)
        if err:
            return False, err
        if self._has_origin():
            fetched = self._g("fetch", "origin", "--prune", timeout=self.t_fetch)
            if fetched.rc != 0:
                return False, f"git fetch origin failed: {fetched.err}"
        target = f"origin/{base}" if self._has_origin() else base
        head = self._resolve(target)
        if not head:
            return False, f"{target} does not resolve"
        if roles is None:
            roles = roles_from_tsv(self.root / ".swarmforge" / "roles.tsv")
        implementer = team.IMPLEMENTER[team.team_of(roles)]
        detail = ""
        blocked = []
        for role, info in roles.items():
            name, path = info.get("worktree-name", ""), info.get("worktree-path", "")
            if not path or name in NO_WORKTREE or _same_path(path, self.root) or not Path(path).is_dir():
                continue
            if role == implementer:
                ok, message = worktree_ops.ensure_descends(
                    path, f"swarmforge-{name}", head, role, force=True)
                if not ok:
                    return False, message
                detail = message
                continue
            blocker = self._worktree_blocker(role, name, path, head, "")
            if blocker:
                blocked.append(f"{role}: {blocker}")
                continue
            moved = self._g("checkout", "-q", "-B", f"swarmforge-{name}", head, cwd=path)
            if moved.rc != 0:
                blocked.append(f"{role}: checkout failed ({moved.err})")
                continue
            self._log("worktree-synced", role, head[:10], "(rebase)")
        try:
            planlib.reopen_feature(self.plan_dir, feature_id)
        except planlib.PlanError as e:
            return False, str(e)
        self._log("reopened", feature_id, head[:10], detail)
        message = (
            f"Feature '{feature_id}' is back in 'pending' and the {implementer}'s worktree is on the "
            f"base commit {head[:10]}. {detail} ".strip()
        )
        if blocked:
            message += (
                " These worktrees could not be moved onto the base and are still on the "
                f"previous one: {'; '.join(blocked)}. "
            )
        if feature.get("pr_url"):
            message += (
                f" Its old pull request ({feature['pr_url']}) still points at the previous "
                f"attempt: close it before handing the feature over again. "
            )
        if implementer == "coder":
            message += "Hand it to the coder again (the specifier does it through the normal handoff)."
        else:
            message += f"Start it again with `swarm-kura plan start {feature_id}`."
        try:
            self._send_note(roles, f"Feature {feature_id} reopened."[:80], message)
        except Exception as e:  # noqa: BLE001 - the reopen itself succeeded
            self._log("notify-error", repr(e))
        return True, message

    def start_feature(self, feature_id, roles=None):
        """Duo: the specifier starts the feature it is about to implement.

        Same gate as the four-role specifier -> coder handoff (approved plan,
        dependencies merged, nothing else in progress), after a fetch so the
        base is the tip of the remote base branch. The specifier's worktree
        must descend from that base: a worktree that is behind is fast-forwarded
        and one that only holds the pre-merge copy of merged work is reset onto
        it (old commits kept in a backup ref); anything else is refused, never
        destroyed. Returns (ok, message)."""
        if roles is None:
            roles = roles_from_tsv(self.root / ".swarmforge" / "roles.tsv")
        if team.team_of(roles) != team.DUO:
            return False, ("this swarm has a coder: a feature starts with the specifier's "
                           "git_handoff to the coder, not with `plan start`")
        try:
            plan = planlib.load(self.plan_dir)
        except planlib.PlanError as e:
            return False, str(e)
        if planlib.feature_by_id(plan, feature_id) is None:
            return False, f"Unknown feature '{feature_id}'."
        base, err = self._targets(plan)
        if err:
            return False, err
        if self._has_origin():
            fetched = self._g("fetch", "origin", "--prune", timeout=self.t_fetch)
            if fetched.rc != 0:
                return False, f"git fetch origin failed: {fetched.err}"
        target = f"origin/{base}" if self._has_origin() else base
        head = self._resolve(target)
        if not head:
            return False, f"{target} does not resolve"
        ok, message, _snapshots = self._start(feature_id, roles, head)
        return ok, message

    def _start(self, feature_id, roles, head, synced=False):
        """Reserve the feature and every other pending feature of its group on
        `head`. Returns (ok, message, snapshots). `synced` says the
        specifier's worktree was already moved onto `head`."""
        try:
            with planlib.plan_lock(self.plan_dir, "wave.lock", stale=FLOW_LOCK_STALE_S):
                return self._start_locked(feature_id, roles, head, synced)
        except planlib.PlanError as e:
            return False, str(e), {}

    def _start_locked(self, feature_id, roles, head, synced):
        plan = planlib.load(self.plan_dir)
        feature = planlib.feature_by_id(plan, feature_id)
        members = planlib.group_members(plan, feature)
        tasks = [feature_id]
        if feature.get("status") == "pending":
            tasks = [m["id"] for m in members if m.get("status") == "pending"]
        errors = []
        for task in tasks:
            errors += [e for e in planlib.check_specifier_to_coder(self.plan_dir, task, parallel=True)
                       if e not in errors]
        if errors:
            return False, " ".join(errors), {}
        waves, detail = {}, ""
        if len(members) > 1:
            waves, problem = self._prepare_waves(members, tasks, head)
            if problem:
                return False, problem, {}
        elif not synced:
            info = roles.get("specifier") or {}
            name, path = info.get("worktree-name", ""), info.get("worktree-path", "")
            if path and name not in NO_WORKTREE and not _same_path(path, self.root) and Path(path).is_dir():
                ok, detail = worktree_ops.ensure_descends(path, f"swarmforge-{name}", head, "specifier")
                if not ok:
                    return False, detail, {}
        errors, snapshots = planlib.reserve_features(
            self.plan_dir, tasks, head, parallel=True, worktrees=waves)
        if errors:
            return False, " ".join(errors), {}
        for task in tasks:
            self._log("started", task, head[:10], waves.get(task, detail))
        if not waves:
            return True, f"Feature '{feature_id}' started on the base {head[:10]}. {detail}".strip(), snapshots
        where = ", ".join(f"'{t}' in {self.root / '.worktrees' / waves[t]}" for t in tasks)
        return True, (f"Group '{planlib.group_of(feature)}' started on the base {head[:10]}: {where}. "
                      "Work on each feature only inside its own folder."), snapshots

    def _prepare_waves(self, members, tasks, head):
        """({task: wave name}, '') with every wave on `head`, or ({}, why not).
        All are checked before any is touched."""
        used = {m.get("worktree") for m in members
                if m["id"] not in tasks and m.get("status") in planlib.IN_PROGRESS}
        free = [w for w in planlib.WAVE_NAMES if w not in used]
        waves = dict(zip(tasks, free))
        if len(waves) < len(tasks):
            return {}, "there is no free wave worktree for every feature of the group"
        paths = {w: self.root / ".worktrees" / w for w in waves.values()}
        for wave, path in paths.items():
            why = worktree_ops.wave_blocker(path, f"swarmforge-{wave}")
            if why:
                return {}, (f"the worktree {path} {why}; commit, stash or discard that work "
                            "and start the feature again")
        for wave, path in paths.items():
            ok, message = worktree_ops.prepare_wave(self.root, path, f"swarmforge-{wave}", head)
            if not ok:
                return {}, message
        return waves, ""

    def _request_fresh_session(self, role):
        """The next launch of `role` starts a new session (see scheduler.py)."""
        try:
            fresh = self.root / ".swarmforge" / "fresh"
            fresh.mkdir(parents=True, exist_ok=True)
            (fresh / role).touch()
        except OSError as e:
            self._log("fresh-session-error", role, str(e))

    def _advance_manual(self, merged_id, roles, warnings):
        plan = planlib.load(self.plan_dir)
        extra = (" Warnings: " + "; ".join(warnings) + ".") if warnings else ""
        feats = planlib._features(plan)
        if feats and all(f.get("status") == "merged" for f in feats):
            if plan.get("status") != "done":
                planlib.set_plan_status(self.plan_dir, "done")
            self._send_note(roles, "Plan complete: every feature is merged.",
                            f"Feature '{merged_id}' was marked merged by hand and it was the last one. "
                            f"Tell the user the plan is complete.{extra}")
            return "plan complete"
        self._send_note(roles, f"Feature {merged_id} marked merged by hand."[:80],
                        f"Feature '{merged_id}' was marked merged by hand, so SwarmForge did not reset "
                        f"the role worktrees and did not dispatch the next feature. Tell the user to run "
                        f"`swarm-kura plan set-status {merged_id} merged` only after real PR merges "
                        f"(the swarm detects those itself), and hand off the next ready feature "
                        f"yourself once the worktrees are on the new base.{extra}")
        return f"'{merged_id}' marked merged by hand; worktrees untouched, next feature not dispatched"

    def _advance(self, merged_id, roles, head, warnings):
        plan = planlib.load(self.plan_dir)
        extra = (" Warnings: " + "; ".join(warnings) + ".") if warnings else ""
        feats = planlib._features(plan)
        if feats and all(f.get("status") == "merged" for f in feats):
            if plan.get("status") != "done":
                planlib.set_plan_status(self.plan_dir, "done")
            self._send_note(roles, "Plan complete: every feature is merged.",
                            f"Feature '{merged_id}' was merged and it was the last one. "
                            f"Tell the user the plan is complete.{extra}")
            return "plan complete"
        if planlib.in_progress_features(plan):
            return f"'{merged_id}' merged; a feature is already in progress"
        if plan.get("auto_next", True) is False:
            self._send_note(roles, f"Feature {merged_id} merged; auto_next is off."[:80],
                            f"Feature '{merged_id}' was merged. Automatic dispatch is disabled "
                            f"(auto_next=false): hand off the next ready feature yourself.{extra}")
            return f"'{merged_id}' merged; auto_next is off"
        duo = team.team_of(roles) == team.DUO
        nxt = planlib.next_ready_feature(plan, duo)
        if nxt is None:
            self._send_note(roles, f"Feature {merged_id} merged; no feature is ready."[:80],
                            f"Feature '{merged_id}' was merged but no pending feature has all its "
                            f"dependencies merged. Check `swarm-kura plan status`.{extra}")
            return f"'{merged_id}' merged; no feature ready"
        task = nxt["id"]
        if duo:
            # The duo's specifier implements the features itself: they are
            # reserved on the new base, so the note is the dispatch.
            ok, message, snapshots = self._start(task, roles, head, synced=True)
            if not ok:
                self._send_note(roles, f"Feature {merged_id} merged; {task} not dispatched."[:80],
                                f"The next feature was not started: {message}{extra}")
                return f"'{merged_id}' merged; dispatch of '{task}' rejected"
            if planlib.has_groups(plan):
                self._request_fresh_session("specifier")
            started = ", ".join(snapshots)
            if len(planlib.group_members(plan, nxt)) > 1:
                title = f"Feature {merged_id} merged; started {started}."
                body = (f"Feature '{merged_id}' was merged. {message} Implement {started} now, "
                        f"as your role describes.{extra}")
            else:
                title = f"Feature {merged_id} merged; {task} started."
                body = (f"Feature '{merged_id}' was merged and '{task}' was started "
                        f"automatically on the base {head[:10]}: your worktree is on it. "
                        f"Implement '{task}' now, as your role describes.{extra}")
            try:
                self._send_note(roles, title[:80], body)
            except Exception:
                for fid, snapshot in snapshots.items():
                    planlib.restore_feature(self.plan_dir, fid, snapshot)
                raise
            return f"'{merged_id}' merged; started {', '.join(repr(t) for t in snapshots)}"
        # Same gate as a hand-written specifier -> coder handoff (approval, hash,
        # dependencies, one-in-progress), then the same `coding` reservation.
        errors, snapshot = planlib.reserve_feature(self.plan_dir, task, head)
        if errors:
            self._send_note(roles, f"Feature {merged_id} merged; {task} not dispatched."[:80],
                            "The next feature was rejected by the plan gate:\n- "
                            + "\n- ".join(errors) + extra)
            return f"'{merged_id}' merged; dispatch of '{task}' rejected"
        try:
            short = self._g("rev-parse", "--short=10", head).out or head[:10]
            self._write_outbox(
                roles, "specifier", sender="specifier", to="coder", type_="git_handoff",
                headers=[("role", "specifier"), ("task", task), ("commit", short)],
                body=f"Re-read your role and constitution.\n\nmerge_and_process specifier {short}\n\n"
                     f"Dispatched automatically by SwarmForge: feature '{merged_id}' was merged.")
        except Exception:
            planlib.restore_feature(self.plan_dir, task, snapshot)
            raise
        try:
            self._send_note(roles, f"Feature {merged_id} merged; dispatched {task}."[:80],
                            f"Feature '{merged_id}' was merged and '{task}' was handed to the "
                            f"coder automatically. Nothing for you to do.{extra}")
        except Exception as e:  # noqa: BLE001 - the dispatch itself succeeded
            self._log("notify-error", repr(e))
        return f"'{merged_id}' merged; dispatched '{task}'"

    # -- outbox --------------------------------------------------------------------

    def _note_once(self, roles, key, message, body):
        """Send a specifier note at most once per process for `key`."""
        if key in self._noted:
            return
        self._noted.add(key)
        try:
            self._send_note(roles, message, body)
        except Exception as e:  # noqa: BLE001
            self._log("notify-error", repr(e))

    def _send_note(self, roles, message, body):
        """Note for the specifier (`from: swarmforge`). It is queued in the
        architect's outbox when there is one: the daemon attributes every handoff
        leaving a role's outbox to that role and calls scheduler.on_sent for it,
        which only marks the ARCHITECT as "forwarded work" (sent_since_launch,
        empty task). That must not make the specifier (the role that talks to
        the human) parkable, which is what queueing it in its own outbox would do."""
        via = next((r for r in ("architect", "reviewer") if r in roles), "specifier")
        self._write_outbox(
            roles, via, sender="swarmforge", to="specifier", type_="note",
            headers=[("message", message[:80])],
            body=f"Re-read your role and constitution.\n\n{body}")

    def _write_outbox(self, roles, via, sender, to, type_, headers, body):
        info = roles.get(via)
        if not info or not info.get("worktree-path"):
            raise planlib.PlanError(f"Role '{via}' has no worktree to queue a handoff in.")
        outbox = Path(info["worktree-path"]) / ".swarmforge" / "handoffs" / "outbox"
        tmp_dir = outbox / "tmp"
        tmp_dir.mkdir(parents=True, exist_ok=True)
        stamp = now_id_ts()
        seq = f"pf{uuid.uuid4().hex[:6]}"
        name = f"50_{stamp}_{seq}_from_{sender}_to_{to}.handoff"
        lines = [f"id: {stamp}_{seq}_from_{sender}", f"from: {sender}", f"to: {to}",
                 "priority: 50", f"type: {type_}"]
        lines += [f"{k}: {v}" for k, v in headers]
        lines += [f"created_at: {now_iso()}", "", body]
        tmp = tmp_dir / f"{name}.tmp"
        tmp.write_text("\n".join(lines) + "\n", encoding="utf-8")
        final = outbox / name
        tmp.rename(final)
        return final
