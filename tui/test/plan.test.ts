import { test } from "node:test";
import assert from "node:assert/strict";
import { currentGroup } from "../src/plan.ts";
import { groupLines } from "../src/render.ts";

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
