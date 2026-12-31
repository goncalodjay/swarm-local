# Lane runtime

Configure one to three lanes with `lanes N` in `swarmforge/swarmforge.conf`. The base `coder` and `reviewer` window rows expand into numbered pairs. The specifier handles the interview and user approval; the daemon assigns approved slices. The quad team keeps its existing workflow.

## Sessions and workspace

Each numbered role starts in its own `.worktrees/<role>` checkout, with its own pane, mailbox and conversation. The generated `.swarmforge/prompts/<role>.md` is role-specific; its source role prompt is the unnumbered `coder.prompt` or `reviewer.prompt`. Fresh work includes the constitution, `general.md` and only the assigned slice. A new plan or slice starts a fresh conversation; rework resumes the same role's conversation where its CLI supports session resumption.

Coder and reviewer take turns in the shared `work_in <path> <commit>` checkout, `.worktrees/wave-N`. The handoff commands resolve the role's mailbox from its own checkout or its own wave, not from another lane or role. `SWARMFORGE_LANE=N` and `SWARMFORGE_PORT_BASE` (`4100`, `4200`, `4300`) tell tools which resources to use. The project describes the actual port and database mapping in `general.md`. The 400-line guide is advisory, not a gate.

## Handoffs and history

Run `ready_for_next` to pick up mail. Numbered sessions require both `SWARMFORGE_PLAN_ID` and `SWARMFORGE_SLICE`, and select by that pair. Notes use `lane-<N>-task` and git handoffs use `task`, always with `plan_id` and addressed to the role. Old-plan, released-slice, wrong-recipient and untagged files stay untouched in `inbox/new`; mail for a prior slice of the same plan also stays there while the lane's active slice runs. The scheduler chooses the same current lane slice as `ready_for_next`, so obsolete inbox heads never steer a launch. A session can only complete (`done_with_current`) mail matching its plan and slice, and a counted reply must come from that role with the same plan and task. `swarm_handoff` from a bound lane session rejects a missing or different plan/slice binding before validating or tagging a handoff. Coder-N hands the slice to reviewer-N. A failing review returns it to coder-N; a passing review goes to the specifier and triggers daemon-owned publication. For a user-only question, numbered roles send a `note` to the specifier, who can answer about an active slice. A note returned from `inbox/completed` is already acknowledged: continue the git handoff in progress instead of marking it complete early.

Delivered mail remains in `.swarmforge/history/history.jsonl` for recent-message views. Readable lane history lives under `.swarmforge/history/plans/<plan-id>/<slice-id>/`; a note about multiple slices appears under each addressed slice. Legacy quad history keeps its existing layout. If a numbered role doesn't start after an upgrade, check that its queued mail has the daemon-written `plan_id` and slice metadata. A matching Git commit alone cannot establish plan identity.
