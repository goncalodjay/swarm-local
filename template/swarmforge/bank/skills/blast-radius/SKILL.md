---
name: blast-radius
description: "Find what the change under review could break somewhere else, beyond the diff, and prove the one fact it is safe because of by running real code. Use on every handoff of implemented work before deciding the verdict."
---

# Blast radius

Find what the change under review breaks somewhere else, before it moves on. The goal is to verify that it does not affect any other part of the code, in any way.

Listing the callers is not the job: grep does that in a second. The job is the breakage grep won't show you.

## Don't trust your own writeup

A blast-radius writeup that sounds right is worthless: it reads as convincing whether or not it's true. Find the one or two facts the whole change depends on and prove them by running code.

### How sure are you

For each fact the change's safety depends on, get it as far down this list as is cheap, and say where it stopped.

1. You said so. Worthless on its own.
2. You pointed at the line. A real `file:line`, or the library's own source.
3. You showed the bad case can't happen. You walked the failure step by step and it doesn't reach.
4. You ran it. A script or test that calls the real code and fails loud if you're wrong.
5. You reproduced it in the running app.

Step 4 is usually one small script that imports the same library the app ships and calls the exact function you're worried about.

## Steps

1. Read the change: its commits since the feature's base commit, their diff, the symbols it adds, changes and deletes, and what the code now does differently, including the part the diff doesn't spell out.
2. Find the one fact it's safe because of. Most changes that look risky are safe because of a single fact, like "this call only drops already-dead cache entries and does nothing else". If it holds, most risky cases are cleared at once. Spend your time here, not on a long list of maybes.
3. Look where grep stops. Read the source of the library you call, and check its pinned version and any local patch. Work out when things run: async ordering, startup, unmount and teardown. Follow what a symbol search misses: the JSON an API returns, a DB column, a wire format, another language reading the same bytes, a feature flag, code three hops downstream.
4. Be honest about each risk. Give it a real chance of happening and a real cost if it does. Keep the risks you confirmed and list the ones you checked and cleared separately. Cite a real `file:line`; a search that finds nothing is still an answer; never make up a caller or an API.
5. Prove the one fact. Write a script or test that runs the real code, run it, and read what happened. Throwaway scripts go in `.swarmforge/blast-radius/` (never committed). A check worth keeping becomes a test under `tests/`.

## Result

Write the full analysis to `.swarmforge/blast-radius/<task-name>.md`:

- **What it does.** What changed, including the part that isn't obvious.
- **The one fact it's safe because of.** State it, the step you got it to, and the proof. If you couldn't prove it, write unproven.
- **Risks.** Each one: how it breaks, the `file:line`, how likely, how bad, how to check.
- **Cleared.** What you checked and why it's fine.

Then carry the outcome into your verdict and handoff summary, kept short:

- A confirmed breakage anywhere is a defect: `verdict: fail`, listed under `## Defectos` (`## Defects`) with `file:line`, how it breaks and the cheapest test that catches it. If you fix it yourself because the fix is contained, prove the fix the same way.
- Under `## Decisiones` (`## Decisions`), state the safety fact and whether it is proven or unproven.
- A risk you could neither confirm nor clear goes under `## Pendientes` (`## Open items`). Never report unproven as safe.
