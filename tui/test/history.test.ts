import { test } from "node:test";
import assert from "node:assert/strict";
import { entriesFor, entryGist, entryHeading, historyViewLines, parseHistory } from "../src/history.ts";
import { recentLines } from "../src/render.ts";

const LINES = [
  { at: "2026-12-03T10:00:00Z", from: "specifier", to: ["coder"], type: "git_handoff", task: "login", commit: "abc", verdict: "", message: "", body: "" },
  { at: "2026-12-03T10:30:00Z", from: "coder", to: ["reviewer"], type: "git_handoff", task: "login", commit: "def", verdict: "", message: "", body: "## Cambios\n- src/auth.ts: valida la API key.\n\n## Pendientes\n- Ninguno." },
  { at: "2026-12-03T10:45:00Z", from: "reviewer", to: ["architect"], type: "git_handoff", task: "login", commit: "def", verdict: "pass", message: "", body: "## Cambios\n- Revisado, sin defectos." },
];
const TEXT = LINES.map((l) => JSON.stringify(l)).join("\n") + "\n{broken\n";

test("history lines are parsed and bad lines skipped", () => {
  const entries = parseHistory(TEXT);
  assert.equal(entries.length, 3);
  assert.deepEqual(entries[1].to, ["reviewer"]);
});

test("a role's entries are the ones it sent or received", () => {
  const entries = parseHistory(TEXT);
  assert.deepEqual(entriesFor(entries, "coder").map((e) => e.from), ["specifier", "coder"]);
  assert.deepEqual(entriesFor(entries, "architect").map((e) => e.from), ["reviewer"]);
});

test("an entry reads as when, who to whom, what, and its first change", () => {
  const [, coder, reviewer] = parseHistory(TEXT);
  assert.equal(entryHeading(coder), "12-03 10:30  coder → reviewer  login");
  assert.equal(entryHeading(reviewer), "12-03 10:45  reviewer → architect  login [pass]");
  assert.equal(entryGist(coder), "src/auth.ts: valida la API key.");
});

test("the detail panel shows the newest messages and the tail of the last answer", () => {
  const lines = recentLines("coder", parseHistory(TEXT), { coder: "a\nb\nc\nd\ne\nf\ng\n\n" }).map((l) => l.text);
  assert.equal(lines[0], "Recent messages (h: full history):");
  assert.equal(lines[1], "  12-03 10:30  coder → reviewer  login");
  assert.equal(lines[2], "    src/auth.ts: valida la API key.");
  assert.equal(lines[3], "  12-03 10:00  specifier → coder  login");
  assert.equal(lines[4], "Last answer:");
  assert.deepEqual(lines.slice(5), ["  b", "  c", "  d", "  e", "  f", "  g"]);
  assert.deepEqual(recentLines("specifier", [], {}), []);
});

test("the full history view has the last answer and every message, newest first", () => {
  const lines = historyViewLines("coder", parseHistory(TEXT), "listo");
  assert.equal(lines[0], "Last answer from coder:");
  assert.ok(lines.includes("  listo"));
  const headings = lines.filter((l) => /^\d{2}-\d{2} /.test(l));
  assert.deepEqual(headings, ["12-03 10:30  coder → reviewer  login", "12-03 10:00  specifier → coder  login"]);
  assert.ok(lines.includes("  - src/auth.ts: valida la API key."));
  assert.deepEqual(historyViewLines("architect", [], null), ["No messages from this agent yet."]);
});
