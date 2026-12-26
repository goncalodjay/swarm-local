---
name: behavior-tests
description: "Tests that prove the feature works: few, integration-level, written in the language of the spec, through the module's real entry points. Use while implementing a feature and for every defect you fix."
---

# Behavior Tests

A test earns its place by proving that the module does what the spec asks, so that it fails when that behavior breaks. Coverage numbers and test counts are not the goal: every test is code somebody maintains, and generating many is easy and worth little. Writing the test first is allowed, never required.

## Rank by risk first

Before writing any test, sort the examples and edge cases of the spec by what a failure would cost:

- **High**: money, data loss, security, permissions, state transitions, concurrency, regional or legal rules, a contract others depend on. Each gets its own test, including how it fails.
- **Normal**: the rest of what the user sees the feature do. The main path and the errors that will really happen, grouped in as few tests as stay readable.
- **Low**: appearance, labels, layout, wiring, configuration, trivial pass-through. No test: a static check or the real run is the evidence.

Then, for each test you are about to write, name the real failure that only it would catch. If you cannot, do not write it. Look first for an existing test to extend. Stay within the project's test budget (about 10 test functions for a feature of about 400 lines, a parametrized test counting as one), and stop when the high-risk behavior is proven.

## The shape: a trophy, not a pyramid

Spend effort where it buys the most confidence per test, from the bottom up:

1. **Static (the base, always on).** Types, linter and compiler warnings catch whole classes of bugs before anything runs, for almost nothing. Run them first and fix what they report: `tsc --noEmit` / `ng lint` / `eslint`, `mypy` or `pyright` / `ruff`, `cargo clippy -- -D warnings`, `dotnet build -warnaserror`, `go vet`, or the project's equivalent.
2. **Integration (the bulk).** Most tests live here: the feature driven through its real entry points with real collaborators. This is what the rest of this skill describes.
3. **Unit (small).** Only for logic with many cases that is hard to reach from outside. Its critical rules may get property tests (`critical-properties`).
4. **End to end (the tip, few).** Only when the feature has a UI or crosses processes: the main user path, not every case. Playwright fits React, Angular and plain web alike.

## What to test

1. **The behavior of the feature, from the outside.** Drive the module through its real entry points: its public API, the HTTP handler, the CLI, the job. Examples and edge cases of the same behavior share one test, named after that behavior.
2. **With real collaborators where you can.** A real database (local or in a container), the real filesystem, a local server, the real parser. Fake only what cannot run here (a paid third-party API, production-only state), and fake it at the boundary, not in the middle of your code.
3. **Assertions on observable results.** The response, the stored row, the file written, the error returned, the event emitted. Not which private function was called or how many times.
4. **Unit tests only where they pay.** Logic that is hard to reach from outside and has many cases (parsers, calculations, state machines, validators) gets direct tests, ideally table-driven or property-based.

## Where features break

- **Deterministic**: control time, randomness, order and ports; wait for the event, never sleep.
- **Threads and background tasks**: a failure there must reach the test. Join or await them and assert on their errors; a green run with a dead worker proves nothing.
- **Data from the previous version**: when a stored format, schema or config changes, run the new code on data the previous version wrote.

## What not to write

- Tests of mocks: a test whose assertions mostly check the mocks you set up.
- Tests of scaffolding or shape: that a class exists, that a folder has files, that a function was called.
- Tests that copy the implementation: they pass whatever the code does.
- Tests of appearance (a color, an alignment, a literal label) or of the framework's own work.
- Tests written to raise coverage or any other metric.
- Tests that depend on timing, order of execution or global state without controlling it.
- Several tests for the same behavior that differ only in a value: use one parametrized test.

## Keep, refactor or kill

Look at the existing tests of the code you touch, and only those:

- **Keep** the stable ones that protect critical behavior.
- **Refactor** the valuable ones that are flaky or tied to the implementation. A test that sometimes fails for no reason is a liability: control its cause (time, order, shared state), never add retries or sleeps.
- **Kill** the redundant ones, those of features that no longer exist and those that could not fail. Deleting them is an improvement; say which and why.

Find out why a test fails before you touch it: it may be right. Never delete, skip or weaken one to get a green run.

## Read like the spec

- Name each test as the behavior it proves: `rejects an empty API key with 401 AUTH_INVALID`, not `test_auth_3`.
- Arrange with the domain's words (helpers such as `a_customer_with_balance(100)`), act once, assert the outcome the spec states.
- Someone who reads only the test names should know what the module does.

## Fixing a defect

1. Reproduce it: the smallest observable case, through the closest real entry point.
2. If it could come back and would matter, capture it in a regression test (or a case of an existing one) and check that it fails for the reason you expect. For a trivial or cosmetic defect, running the code is enough.
3. Fix the cause, not the symptom. Run the test and the ones around it, not the whole suite each time.
4. When a failing test is impractical (production-only state, slow infrastructure), use the closest executable check (a script, a real run, a log assertion) and say why.

## Evidence

In your handoff, report evidence, not just "tests pass": which static checks ran clean, which tests prove the high-risk behavior, how the remaining examples and edge cases were checked, what you ran for real, and what you could not run and why.
