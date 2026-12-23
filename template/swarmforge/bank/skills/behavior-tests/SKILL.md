---
name: behavior-tests
description: "Tests that prove the feature works: few, integration-level, written in the language of the spec, through the module's real entry points. Use while implementing a feature and for every defect you fix."
---

# Behavior Tests

A test earns its place by proving that the module does what the spec asks, so that it fails when that behavior breaks. Coverage numbers and test counts are not the goal. Writing the test first is allowed, never required.

## The shape: a trophy, not a pyramid

Spend effort where it buys the most confidence per test, from the bottom up:

1. **Static (the base, always on).** Types, linter and compiler warnings catch whole classes of bugs before anything runs, for almost nothing. Run them first and fix what they report: `tsc --noEmit` / `ng lint` / `eslint`, `mypy` or `pyright` / `ruff`, `cargo clippy -- -D warnings`, `dotnet build -warnaserror`, `go vet`, or the project's equivalent.
2. **Integration (the bulk).** Most tests live here: the feature driven through its real entry points with real collaborators. This is what the rest of this skill describes.
3. **Unit (small).** Only for logic with many cases that is hard to reach from outside. Its critical rules may get property tests (`critical-properties`).
4. **End to end (the tip, few).** Only when the feature has a UI or crosses processes: the main user path, not every case. Playwright fits React, Angular and plain web alike.

## What to test

1. **The behavior of the feature, from the outside.** Drive the module through its real entry points: its public API, the HTTP handler, the CLI, the job. One test per acceptance example and per edge case of the spec, named after it.
2. **With real collaborators where you can.** A real database (local or in a container), the real filesystem, a local server, the real parser. Fake only what cannot run here (a paid third-party API, production-only state), and fake it at the boundary, not in the middle of your code.
3. **Assertions on observable results.** The response, the stored row, the file written, the error returned, the event emitted. Not which private function was called or how many times.
4. **Unit tests only where they pay.** Logic that is hard to reach from outside and has many cases (parsers, calculations, state machines, validators) gets direct tests, ideally table-driven or property-based.

## What not to write

- Tests of mocks: a test whose assertions mostly check the mocks you set up.
- Tests of scaffolding or shape: that a class exists, that a folder has files, that a function was called.
- Tests that copy the implementation: they pass whatever the code does.
- Tests that depend on timing, order of execution or global state without controlling it.
- Several tests for the same behavior that differ only in a value: use one parametrized test.

## Read like the spec

- Name each test as the behavior it proves: `rejects an empty API key with 401 AUTH_INVALID`, not `test_auth_3`.
- Arrange with the domain's words (helpers such as `a_customer_with_balance(100)`), act once, assert the outcome the spec states.
- Someone who reads only the test names should know what the module does.

## Fixing a defect

1. Reproduce it: the smallest observable case, through the closest real entry point.
2. Capture it in a regression test and check that it fails for the reason you expect.
3. Fix the cause, not the symptom. Run the test and the ones around it.
4. When a failing test is impractical (production-only state, slow infrastructure), use the closest executable check (a script, a real run, a log assertion) and say why.

## Evidence

In your handoff, report evidence, not just "tests pass": which static checks ran clean, which tests prove which acceptance examples and edge cases, what you ran for real, and what you could not run and why.
