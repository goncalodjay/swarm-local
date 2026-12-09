---
name: no-comments
description: "Keep the code you write free of unnecessary comments: do not write them, and have a read-only critic check your change before committing. Use while implementing and before every handoff."
---

# No comments

Few people read comments, and they go stale. The code has to explain itself through names, types, structure and tests.

## While writing

Do not write a comment unless it is one of these:

- Something we cannot change: a library bug, an external API quirk, a protocol or platform limit, with the reason the code looks odd.
- A why that no name, type or test can express, in one line.
- Required by a tool or the law: license header, shebang, compiler or type directive, codegen marker, mutation manifest, public API docs the project publishes or lints for.

Everything else goes: restating the code, section banners, change history, TODOs without an owner, commented-out code, docstrings that repeat the signature.

When you feel the need to explain a surprise in your own code, reshape the code instead: rename, extract, use the real API, delete the dead path.

## Scope

Only what your change adds or edits, working tree included. Leave the project's other comments alone, unless your change made one of them false: then fix or delete it.

## Before committing

1. Save the diff since the commit you received with the task to `.swarmforge/comments/change.diff`.
2. Launch the `swarm-comment-critic` subagent with that path and the paths of new untracked files. Do not restate its rules.
3. Check each finding against the code. Reject what falls outside your scope or breaks the list above; apply the rest. When a deletion is ambiguous, delete. When a keep is unproven, delete.
4. A lint or type suppression that hides a correctness or safety problem is a defect: fix the cause, do not just remove the directive.
5. A comment that states a constraint (`do not remove`, `do not change this wording`): enforce it with a type, a runtime check or a test under `tests/`, then delete it. If that is not possible within the feature, keep it as one line and name it under `## Pendientes` in your handoff.
6. Run the tests again if you changed code.

One critic pass per handoff. Mention in the handoff only what stayed open.
