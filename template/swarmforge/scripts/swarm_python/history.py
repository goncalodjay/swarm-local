"""What each agent did and said, kept for the human.

Handoffs used to carry one technical line (`merge_and_process reviewer
7470b99bc3`), so nobody could tell what the coder changed, what the reviewer
found or what the architect decided. Now:

- every git_handoff (except the specifier's feature dispatch) must carry a
  summary: a changes (or defects) section with at least one item, and
  ideally the decisions taken and what is still pending;
- the handoff daemon records every delivered handoff, with that summary, in
  `<project>/.swarmforge/history/`: `history.jsonl` (one JSON object per
  line, what the TUI reads) and a readable `<task>/NNN-<from>-to-<to>.md`.
"""
import json
import re
from pathlib import Path

from . import plan as planlib
from . import team
from .handoff.timefmt import now_iso

HISTORY_DIRNAME = "history"
HISTORY_FILE = "history.jsonl"

# Headings accepted as "what I changed / what I found", in the languages the
# swarm writes in. Matched case-insensitively, accents optional.
CHANGES_HEADINGS = (
    "cambios", "changes", "que cambia", "qué cambia", "what changes", "what changed",
    "defectos", "defects", "hallazgos", "findings",
)
SUMMARY_EXAMPLE = """\
## Cambios
- src/http/auth.ts: valida la API key antes de llamar al banco.
- tests/http/auth.test.ts: casos de clave vacía y con espacios.

## Decisiones
- La clave inválida responde 401 con AUTH_INVALID (D12).

## Pendientes
- Ninguno."""

_BOILERPLATE = re.compile(
    r"^(Re-read your role and constitution\.|merge_and_process \S+ \S+|work_in .+ \S+)\s*$")

BACKLOG_FILE = "backlog.md"
BACKLOG_HEADINGS = ("pendientes", "open items", "pending")
_NOTHING = frozenset({"ninguno", "ninguna", "none", "nada", "n/a"})


def history_dir(state_dir) -> Path:
    return Path(state_dir) / HISTORY_DIRNAME


def clean_body(body) -> str:
    """The human part of a handoff body, without the wake-up boilerplate."""
    lines = [line for line in str(body or "").splitlines() if not _BOILERPLATE.match(line.strip())]
    return "\n".join(lines).strip()


def _heading_name(line):
    m = re.match(r"^\s{0,3}#{1,4}\s+(.+?)\s*:?\s*$", line)
    return m.group(1).strip().lower() if m else None


def sections(body):
    """{heading (lowercased): [lines]} of the level 1-4 headings in body."""
    out, current = {}, None
    for line in str(body or "").splitlines():
        name = _heading_name(line)
        if name is not None:
            current = name
            out.setdefault(current, [])
        elif current is not None:
            out[current].append(line)
    return out


def summary_errors(body):
    """Why a handoff body is not a usable summary ([] when it is)."""
    found = sections(clean_body(body))
    for name, lines in found.items():
        if name in CHANGES_HEADINGS and any(re.match(r"^\s*([-*]|\d+[.)])\s+\S", ln) for ln in lines):
            return []
    return [
        "The handoff needs a summary for the human: after a blank line, add a "
        "'## Cambios' (or '## Changes'; a failing review may use '## Defectos') section with "
        "at least one '- ' item saying what changed, where and why, then '## Decisiones' and "
        "'## Pendientes'. Example:\n\n" + SUMMARY_EXAMPLE
    ]


def _slug(text, fallback):
    slug = re.sub(r"[^a-z0-9-]+", "-", str(text or "").lower()).strip("-")
    return slug[:60] or fallback


def open_items(body):
    """The items of the pending sections of a handoff body."""
    out = []
    for name, lines in sections(clean_body(body)).items():
        if name not in BACKLOG_HEADINGS:
            continue
        for line in lines:
            item = re.sub(r"^\s*([-*]|\d+[.)])\s+", "", line).strip()
            if item and item.rstrip(". ").lower() not in _NOTHING and item not in out:
                out.append(item)
    return out


def add_to_backlog(state_dir, task, body):
    """Append the handoff's open items under `## <task>`, once each; the rest
    of the file is kept as it is."""
    items = open_items(body)
    if not items:
        return
    path = Path(state_dir) / BACKLOG_FILE
    lines = path.read_text(encoding="utf-8").splitlines() if path.is_file() else ["# Backlog"]
    heading = f"## {task or 'general'}"
    if heading not in lines:
        lines += ["", heading]
    start = lines.index(heading) + 1
    end = next((i for i in range(start, len(lines)) if lines[i].startswith("## ")), len(lines))
    while end > start and not lines[end - 1].strip():
        end -= 1
    new = [f"- {item}" for item in items if f"- {item}" not in lines[start:end]]
    if new:
        lines[end:end] = new
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def record(state_dir, sender, headers, recipients, body, at=None):
    """Append one delivered handoff to the history. Returns the entry."""
    at = at or now_iso()
    entry = {
        "at": at,
        "from": sender,
        "to": list(recipients),
        "type": headers.get("type", ""),
        "task": headers.get("task", ""),
        "commit": headers.get("commit", ""),
        "verdict": headers.get("verdict", ""),
        "message": headers.get("message", ""),
        "body": clean_body(body),
    }
    if headers.get("defects"):
        entry["defects"] = headers["defects"]
    plan_id = headers.get("plan_id")
    if plan_id:
        entry["plan_id"] = plan_id
    if plan_id and entry["type"] == "note":
        lanes = sorted({team.lane_of(role) for role in (sender, *recipients)} - {None})
        tasks = list(dict.fromkeys(headers[f"lane-{lane}-task"] for lane in lanes
                                   if headers.get(f"lane-{lane}-task")))
        if tasks:
            entry["tasks"] = tasks
            if len(tasks) == 1:
                entry["task"] = tasks[0]
    tasks = entry.get("tasks") or [entry["task"] or "general"]
    for task in tasks:
        try:
            add_to_backlog(state_dir, f"{plan_id}/{task}" if plan_id else task, entry["body"])
        except (OSError, ValueError):
            pass
    base = history_dir(state_dir)
    base.mkdir(parents=True, exist_ok=True)
    with (base / HISTORY_FILE).open("a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    if plan_id:
        base = base / "plans" / (plan_id if planlib.ID_RE.fullmatch(plan_id) else _slug(plan_id, "unknown"))
    title = ("" if entry.get("tasks") else entry["task"]) or entry["message"] or entry["type"]
    meta = [f"- {k}: {entry[k]}" for k in ("at", "type", "plan_id", "commit", "verdict", "defects")
            if entry.get(k)]
    for task in tasks:
        folder = base / (task if plan_id and planlib.ID_RE.fullmatch(task) else _slug(task, "general"))
        folder.mkdir(parents=True, exist_ok=True)
        number = len(list(folder.glob("*.md"))) + 1
        name = f"{number:03d}-{_slug(sender, 'swarm')}-to-{_slug('-'.join(recipients), 'all')}.md"
        (folder / name).write_text(
            f"# {sender} → {', '.join(recipients)}: {title}\n\n" + "\n".join(meta)
            + "\n\n" + (entry["body"] or entry["message"] or "(sin texto)") + "\n",
            encoding="utf-8")
    return entry


def read(state_dir, limit=200):
    """The last `limit` entries, oldest first; unreadable lines are skipped."""
    path = history_dir(state_dir) / HISTORY_FILE
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    out = []
    for line in lines[-limit:]:
        try:
            out.append(json.loads(line))
        except ValueError:
            continue
    return out
