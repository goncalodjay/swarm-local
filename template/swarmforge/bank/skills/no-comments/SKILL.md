---
name: no-comments
description: "Keep the code you write free of unnecessary comments: do not write them. Use while writing or fixing code."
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

A lint or type suppression that hides a correctness or safety problem is a defect: fix the cause.

## Scope

Only what your change adds or edits, working tree included. Leave the project's other comments alone, unless your change made one of them false: then fix or delete it.
