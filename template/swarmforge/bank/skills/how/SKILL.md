---
name: how
description: "Understand how the project works through a read-only research subagent. Use at startup in an existing project, before the interview for each new feature request, and for 'how does X work', 'where should this live', 'which module owns this' or 'is this the right layer' questions."
---

# How

Research the codebase and give the user a solid picture of it before deciding anything.

If the scope is ambiguous, state your interpretation and explore. The user can redirect.

The research is done by the `swarm-repo-explorer` subagent (read-only), in one pass. Give it the question or request and wait for its report. If your CLI cannot launch it, follow its instructions yourself, without editing project files.

The project is blank when it has no source code of its own: nothing beyond a README, license, ignore files or empty scaffolding, not counting the swarm's files (`swarmforge/`, `.swarmforge/`, `.worktrees/`, `swarm`, `swarm.cmd`).

## At startup

Only when `ready_for_next` prints `NO_TASK`. With a task waiting, handle the task instead.

- Blank project: say so in one line and ask what the user wants to build. No research.
- Existing project: present a summary of what it already does, then ask what the user wants to do next.
  - `.swarmforge/research/overview.md` starts with `commit: <hash>`. If that hash is the current `git rev-parse HEAD`, present the saved summary without launching the subagent.
  - Otherwise ask the subagent for a whole-project overview, present it, and save it to that file under the current `commit:` line.

The summary is for the user: what the project does today in their terms first, then how it is built. About one screen.

## Before each new feature

When the user asks for something new, before the first interview question:

1. Ask the subagent how the project works as a whole and, in detail, the area the request touches.
2. Present what it found: what already exists, what the request would touch, where it should live, and anything that conflicts with it.
3. Start the interview. Do not ask the user what this research already answered.

One research run per request. Run another, narrower one only when the interview reveals an area the first did not cover. Research notes never go under `.swarmforge/plan/`.

## Presenting

Present the subagent's report in the user's language. Light edits for clarity or context from the conversation are fine; do not substantially rewrite it. Keep unknowns marked as unknown.
