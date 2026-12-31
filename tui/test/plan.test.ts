import { test } from "node:test";
import assert from "node:assert/strict";
import { currentGroup, currentPlan } from "../src/plan.ts";
import { groupLines, planLines } from "../src/render.ts";

const plan = (features: object[]) => JSON.stringify({ features });

test("shows the group in progress with each member's status", () => {
  const text = plan([
    { id: "a", status: "merged" },
    { id: "b", group: "costs", status: "merged" },
    { id: "c", group: "costs", status: "review" },
    { id: "d", status: "pending" },
  ]);
  assert.deepEqual(groupLines(currentGroup(text)).map((l) => l.text), [
    "Grupo costs: 1 de 2 mergeadas",
    "  b: merged",
    "  c: review",
  ]);
});

test("shows nothing for an unreadable plan or one without groups", () => {
  assert.equal(currentGroup("{"), null);
  assert.equal(currentGroup(plan([{ id: "a", status: "coding" }])), null);
});

test("reads the active plan, numeric lanes and generated Markdown identities", () => {
  const view = currentPlan(JSON.stringify({
    id: "billing",
    title: "Billing lanes",
    status: "approved",
    general_file: "general.md",
    features: [
      { id: "contracts", lane: 1, status: "merged" },
      { id: "api", lane: 1, status: "awaiting_merge" },
      { id: "ui", lane: 2, status: "review" },
      { id: "invalid", lane: "2", status: "pending" },
    ],
  }), ["01-contracts.md", "02-api.md", "03-ui.md", "invalid.md"]);

  assert.equal(view?.id, "billing");
  assert.equal(view?.title, "Billing lanes");
  assert.equal(view?.status, "approved");
  assert.equal(view?.general.path, "general.md");
  assert.deepEqual(view?.slices.map((slice) => [slice.id, slice.lane, slice.status, slice.document?.path]), [
    ["contracts", 1, "merged", "features/01-contracts.md"],
    ["api", 1, "awaiting_merge", "features/02-api.md"],
    ["ui", 2, "review", "features/03-ui.md"],
    ["invalid", null, "pending", "features/invalid.md"],
  ]);
});

test("an unreadable active plan has no view", () => {
  assert.equal(currentPlan("{", []), null);
});

test("plan rows expose general and slice documents with readable states", () => {
  const view = currentPlan(JSON.stringify({
    id: "billing", title: "Billing lanes", status: "approved", general_file: "general.md",
    features: [
      { id: "contracts", lane: 1, status: "merged" },
      { id: "api", lane: 1, status: "awaiting_merge", pr_url: "https://example.test/pr/1" },
      { id: "ui", lane: 2, status: "review" },
      { id: "worker", lane: 1, status: "awaiting_merge" },
      { id: "docs", lane: 2, status: "awaiting_merge", pr_url: "https://example.test/pr/2", pr_closed_at: "2026-12-03T11:00:00Z" },
    ],
  }), ["01-contracts.md", "02-api.md", "03-ui.md", "04-worker.md", "05-docs.md"]);
  const lines = planLines(view);

  assert.deepEqual(lines.map((line) => line.text), [
    "Plan billing · approved",
    "  p general.md",
    "  o 1/contracts · merged",
    "  o 1/api · awaiting merge",
    "  o 2/ui · review",
    "  o 1/worker · PR not open",
    "  o 2/docs · PR closed",
  ]);
  assert.equal(lines[1]?.document?.kind, "general");
  assert.deepEqual(lines.slice(2).map((line) => line.document?.kind), Array(5).fill("slice"));
});
