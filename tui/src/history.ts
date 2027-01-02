/**
 * What each agent did and said, as the swarm records it.
 *
 * The handoff daemon appends every delivered handoff, with the summary the
 * sending agent wrote, to `.swarmforge/history/history.jsonl`, and the
 * scheduler saves each role's last screen to
 * `.swarmforge/history/last/<role>.txt` when it finishes a turn. The detail
 * panel shows the recent part for the selected role; `h` opens all of it.
 */

export interface HistoryEntry {
  at: string;
  from: string;
  to: string[];
  type: string;
  task: string;
  tasks: string[];
  plan: string;
  commit: string;
  verdict: string;
  message: string;
  body: string;
}

function str(value: unknown): string {
  return typeof value === "string" ? value : "";
}

/** Entries from history.jsonl text, oldest first; bad lines are skipped. */
export function parseHistory(text: string): HistoryEntry[] {
  const out: HistoryEntry[] = [];
  for (const line of text.split("\n")) {
    if (!line.trim()) continue;
    let raw: Record<string, unknown>;
    try {
      raw = JSON.parse(line) as Record<string, unknown>;
    } catch {
      continue;
    }
    if (!raw || typeof raw !== "object") continue;
    out.push({
      at: str(raw.at),
      from: str(raw.from),
      to: Array.isArray(raw.to) ? raw.to.filter((r): r is string => typeof r === "string") : [],
      type: str(raw.type),
      task: str(raw.task),
      tasks: Array.isArray(raw.tasks) ? [...new Set(raw.tasks.map(str).filter(Boolean))] : [],
      plan: str(raw.plan_id) || str(raw.plan),
      commit: str(raw.commit),
      verdict: str(raw.verdict),
      message: str(raw.message),
      body: str(raw.body),
    });
  }
  return out;
}

/** The entries a role sent or received, oldest first. */
export function entriesFor(entries: HistoryEntry[], role: string): HistoryEntry[] {
  return entries.filter((e) => e.from === role || e.to.includes(role));
}

/** `2026-12-03T10:04:05Z` → `12-03 10:04`; anything else is returned as is. */
export function shortTime(at: string): string {
  const m = /^\d{4}-(\d{2}-\d{2})T(\d{2}:\d{2})/.exec(at);
  return m ? `${m[1]} ${m[2]}` : at;
}

/** One-line heading of an entry: when, who to whom, about what. */
export function entryHeading(e: HistoryEntry): string {
  const tasks = e.tasks.length > 1 ? `[${e.tasks.join(", ")}]` : e.tasks[0];
  const subject = tasks || e.task || e.message || e.type;
  const what = e.plan ? `${e.plan}${subject ? `/${subject}` : ""}` : subject;
  const verdict = e.verdict ? ` [${e.verdict}]` : "";
  return `${shortTime(e.at)}  ${e.from} → ${e.to.join(",")}  ${what}${verdict}`;
}

/** The first item of the summary, as a one-line gist ("" when none). */
export function entryGist(e: HistoryEntry): string {
  for (const line of e.body.split("\n")) {
    const m = /^\s*(?:[-*]|\d+[.)])\s+(.+)$/.exec(line);
    if (m) return m[1].trim();
  }
  return e.message;
}

export function lastLines(text: string | null, count: number): string[] {
  if (!text) return [];
  const lines = text.replace(/\s+$/, "").split("\n");
  return lines.slice(-count);
}

/** Every line of the full history view for one role, newest first. */
export function historyViewLines(role: string, entries: HistoryEntry[], lastAnswer: string | null): string[] {
  const lines: string[] = [];
  if (lastAnswer) {
    lines.push(`Last answer from ${role}:`, "");
    for (const line of lastAnswer.replace(/\s+$/, "").split("\n")) lines.push(`  ${line}`);
    lines.push("");
  }
  const mine = entriesFor(entries, role).reverse();
  if (mine.length === 0) {
    lines.push("No messages from this agent yet.");
    return lines;
  }
  lines.push(`Messages (${mine.length}), newest first:`, "");
  for (const e of mine) {
    lines.push(entryHeading(e));
    if (e.commit) lines.push(`  commit ${e.commit}`);
    const body = e.body || e.message;
    for (const line of body.split("\n")) lines.push(`  ${line}`);
    lines.push("");
  }
  return lines;
}
