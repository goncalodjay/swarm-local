# Lane teams: install and usage

Lane teams replace the retired two-agent team. The four-agent team remains available and keeps its existing workflow.

## Install

From a complete self-hosted SwarmForge checkout, run:

```bash
swarm-kura init --team lanes --lanes 3
```

The lane count must be in `1..3` and defaults to `3`. The wizard asks for one backend, model, and thinking level per role type (specifier, coder, reviewer), not one per numbered lane. The existing Claude account option and local-only installation behavior are unchanged:

```bash
swarm-kura init --team lanes --lanes 2 --claude-config ~/.claude-trabajo
```

Choosing a team interactively offers only **4 agents** and **lanes**. Selecting lanes also asks for the lane count. No install or update downloads SwarmForge, installs packages, or requires access to project secrets.

## Emitted configuration

A three-lane installation writes `swarmforge/swarmforge.conf` in this form (backend arguments vary with the wizard choices):

```text
lanes 3
window specifier claude specifier --model opus --effort high
window coder pi coder --model provider/model --thinking medium
window reviewer claude reviewer --model sonnet --effort medium
```

`lanes N` and the unnumbered rows are the source of truth. Python configuration code expands the coder and reviewer rows to `coder-1..N` and `reviewer-1..N`; prompts and bank assignments are selected by role type. Do not replace the unnumbered rows with hand-expanded copies: that would make backend reconfiguration and updates ambiguous.

Use `swarm-kura change` with the unnumbered role names to change backends later:

```bash
swarm-kura change coder --model provider/other-model
swarm-kura change reviewer --thinking high
swarm-kura change --list
```

The lane directive is preserved. `swarm-kura update` keeps the existing team, lane count, backend rows, Claude account, live handoffs, sessions, and worktrees while replacing template-owned prompts, bank files, constitution, and scripts. An explicit attempt to switch teams during update is rejected; it is not a migration mechanism.

## Planning and execution

The specifier interviews the user and writes `plan.json`, `decisions.md`, `general.md`, and one Markdown file per slice. The first slice establishes shared contracts. Later slices declare `depends_on` and non-overlapping `allowed_paths`, including tests and documentation.

Approximately 400 lines of production code is an advisory sizing guide for a small slice, not a hard limit. Correctness and complete specifications take precedence over the estimate.

After the user runs `swarm-kura plan approve`, code owns the workflow:

1. Create the general branch `feature/<plan>` and pin its delivery refs.
2. Dispatch a slice only when its dependencies are merged, a lane is free, and its allowed paths do not overlap active or awaiting-merge slices.
3. Run coder-N and reviewer-N in separate terminals and sessions. They share only the `.worktrees/wave-N` folder named by `work_in`.
4. Start a fresh session for each new slice and resume the same session for rework of that slice.
5. Publish the passing slice as `swarm/<plan>/<slice>` into `feature/<plan>`. Opening the small PR frees the lane; the user merges PRs.
6. Open the general PR after every small PR is merged. Local tests and any separately configured review workflow determine their own blocking behavior.

`SWARMFORGE_LANE` identifies each lane. `SWARMFORGE_PORT_BASE` provides its resource base; `general.md` must describe how the project uses both for ports, databases, and other local services.

For five slices (one contracts slice plus four independent slices), the daemon runs the contracts slice first, waits for its merge, fills three lanes, and assigns the fifth slice to the first lane whose small PR opens. Independent work does not wait for the user to merge an unrelated small PR.

### A dependent next plan

When the general PR opens, code archives the current plan and makes the next one available. A new plan can be approved while the previous general PR is open. Set the optional top-level field to the previous plan's existing id:

```json
{
  "id": "new-plan",
  "depends_on_plan": "previous-plan",
  "features": []
}
```

An independent plan starts from `master`. A dependent plan starts from `feature/<previous-plan>`, records that dependency in `general.md`, and its general PR waits for the previous general PR. Merge the previous general PR with a **merge commit**, not a squash, so the pinned history remains valid.

During execution, code records numeric lane assignment such as `"lane": 1` on the slice. The specifier leaves that runtime field out of a draft; dispatch and same-lane routing remain code-owned.

## Migrating a legacy two-agent installation

The legacy two-agent team is **not converted** automatically. `swarm-init --team 2` and `swarm-kura update` on a detected legacy installation stop with a non-zero exit before replacing configuration, prompts, live state, or worktrees. `--yes` and `--team lanes` do not override that safety check.

Use a fresh checkout or a fresh copy of the project for a deliberate migration:

1. Stop the old swarm and commit or back up all project work. Keep its `swarmforge/`, `.swarmforge/`, and `.worktrees/` as recovery data; do not delete them.
2. Create a fresh checkout of the same repository in a different directory.
3. Install the new team there:

   ```bash
   swarm-kura init --team lanes --lanes 3 /path/to/fresh-checkout
   ```

4. Recreate or deliberately revise the plan for slices, dependencies, and disjoint allowed paths, then ask the user to approve it again. Do not copy live runtime databases, handoff queues, session ids, or approval pins into the new installation.
5. Keep the old installation intact until the new plan and any recovered source changes have been reviewed.

This is an explicit new installation, not an in-place update. It avoids silent conversion and leaves all legacy live state available for recovery.
