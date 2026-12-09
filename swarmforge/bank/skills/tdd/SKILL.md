---
name: tdd
description: "Test first, for new behavior and for fixes: a focused test that fails before the change and passes after it. Use for every behavior slice and for every defect you are sent back."
---

# TDD

Make the wanted behavior executable before you change production code. The goal is a focused test that fails before the change and passes after it.

## New behavior

For every behavior slice of the feature:

1. Write the smallest test of the observable behavior the spec asks for. It encodes intent, not the implementation you have in mind.
2. Run it and confirm it fails for the intended reason.
3. Write only enough production code to pass it.
4. Run it again, with the tests around it.

## Fixing a defect

For rework from the reviewer or the architect, security findings included:

1. **Understand the bug.** Intended behavior, current behavior, affected path and smallest observable reproduction.
2. **Choose the narrowest executable check.** Prefer the closest unit, component, integration or regression test already used for that codepath.
3. **Write the failing test first.** The smallest focused test that would have caught the bug.
4. **Run it before fixing.** If it passes, or fails for an unrelated reason, correct the test or the reproduction before editing the implementation.
5. **Fix the bug.** The smallest production change that satisfies the intended behavior and preserves nearby contracts.
6. **Rerun it.**

## When a failing test is impractical

Only for fixes: broad harness setup, brittle mocks, slow end-to-end infrastructure, production-only state or vague reproduction. Use the closest executable check instead (a targeted script, a reproduction command, browser automation, a snapshot or log assertion) and say why.

Prefer no new test over a bad test: one that mostly tests mocks, encodes implementation details, depends on timing or global state, or would be deleted right after proving the fix.

## Guardrails

- Do not change tests merely to match a wrong implementation.
- Do not weaken existing assertions unless the expected behavior really changed and the reason is clear.
- Keep a regression test focused on its bug.
- If the bug is flaky, make the test deterministic and say which signal it locks down.
- If the bug exposes a wider class of failures, land the focused test first, then consider the siblings.

## Evidence

In your handoff, report evidence, not just the outcome: the test or check that failed before and with what failure, the run that passed after, and why when you could not show a failing one.
