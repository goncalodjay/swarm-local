# Architecture

## What the system does

SwarmForge is a local orchestration tool for running AI coding agents against a Git repository. A small Python runtime prepares worktrees, tracks a feature plan, routes handoffs between agents, schedules agent processes and exposes a terminal dashboard (TUI) built with OpenTUI on Bun. A local SQLite audit store records completed model turns, tool calls, subagents and token cost.

Main flows:

- `swarm-init` installs the template into a project; `bin/swarm-kura` manages installed versions.
- `template/swarmforge/scripts/swarm_python/` contains the Python runtime used by the project launcher and daemon.
- `tui/` reads project state from a state directory and renders the dashboard, agent terminals and handoff history.
- `template/swarmforge/scripts/swarm_python/audit/` validates turn events, writes them to SQLite with deduplicated blobs, queues failed writes for retry and maintains a pricing table refreshed from models.dev.

## Layout

There is no top-level `src/`; the established layout is kept:

- `template/swarmforge/` — canonical installed template: shell wrappers, Python runtime, configuration and tool bucket metadata.
- `template/toolchain/` — vendored Gherkin parser, mutator and IR checker binaries per platform.
- `swarmforge/` — local runtime copy of `template/swarmforge/`; `swarmforge/scripts/**` mirrors `template/swarmforge/scripts/**` byte-for-byte.
- `tui/src/` — TypeScript dashboard: application state, IO adapters, rendering, themes, terminal attach and history.
- `tui/test/` — Bun tests for the TUI, including property tests under `test/property/`.
- `tests/swarm_python/` — Python unit and integration tests for the runtime, launchers, daemon and audit store.
- `tests/swarm_update/` — update-flow tests.
- `acceptance/` — Gherkin acceptance pipeline (entrypoint generator, runtime, step handlers, runner adapter) for TUI features in `features/`.
- `bin/`, `scripts/`, `install.sh`, `install.ps1`, `swarm-init` — distribution, installation and toolchain build entry points.
- `docs/`, `README.md` — user and operator documentation.

## Modules and dependency direction

- `template/swarmforge/scripts/swarm_python/entrypoints/` — thin CLI entry points (`swarm_cli.py`, `swarm_handoff.py`, `ready_for_next.py`, `done_with_current.py`, `handoffd.py`, `stop_handoff_daemon.py`, `swarm_audit.py`). They parse arguments, resolve configuration and call library modules.
- `config.py`, `paths.py`, `env.py`, `tsv.py`, `proc.py` — configuration, path resolution and process helpers; imported by nearly every module.
- `launch.py` — builds shell launch commands, writes helper wrappers and exports role environment variables (`SWARMFORGE_ROLE`, `SWARMFORGE_STATE_DIR`, `SWARMFORGE_PROMPT_FILE`).
- `scheduler.py`, `sessions.py`, `agent_state.py`, `herdr_ops.py`, `worktree_ops.py`, `git_ops.py`, `plan*.py`, `history.py`, `acceptance_sync.py` — scheduling, Git/worktree management, feature plan lifecycle and handoff history. `git_guard.py` keeps orchestration files out of published commits.
- `audit/events.py` — validates and normalizes the turn event JSON contract; depends only on the standard library.
- `audit/log.py` — owns the audit directory path (`<state>/audit/`) and the append-only `audit.log` writer; imports only `events`.
- `audit/pricing.py` — loads `pricing_defaults.json`, the snapshot and local overrides, estimates cost and refreshes the snapshot over HTTP. Imports `events` and `log`.
- `audit/store.py` — opens SQLite (`<state>/audit/audit.db`), creates the schema, inserts turns/tools/subagents/blobs idempotently, spools failed writes under `pending/`, drains them and logs failures. Imports `events`, `log` and `pricing`; nothing imports `store` except entry points and tests.
- `tui/src/app.ts` — dashboard state machine; `io.ts` is the boundary for filesystem, herdr, notifications and process I/O; `render.ts` and `ui/dashboard.ts` render frames; `types.ts` defines shared shapes.
- `acceptance/` — Node/Bun test harness that imports `tui/src/**`; never imported by production code.

External systems: local Git and GitHub CLI, herdr terminal sessions, configured agent CLIs, the Gherkin binaries under `template/toolchain/`, and `https://models.dev/api.json` for pricing (override with `SWARMFORGE_PRICING_URL`, 5 s timeout).

## Conventions

- Edit `template/swarmforge/scripts/**` first, then copy the same bytes to `swarmforge/scripts/**`; tests assert the mirror.
- Python code targets Python 3.10+ and uses the standard library only. Tests are `unittest` files under `tests/swarm_python/`.
- TypeScript code runs on Bun and imports `@opentui/core`; tests are `tui/test/**/*.test.ts`.
- Audit capture is fail-open: errors go to `<state>/audit/audit.log`, never to stdout/stderr, and failed valid events are spooled instead of raising.
- Audit event timestamps are stored as UTC `YYYY-MM-DDTHH:MM:SS.mmmZ`; costs are USD per 1M tokens and cost sources are `reported`, `estimated` or `unknown`.
- Shell scripts are validated with `bash -n`; `.cmd` shims forward the raw command line to the sibling `.sh` script.
- Run tests from the repository root:
  - `python3 -m unittest discover -s tests/swarm_python`
  - `cd tui && bun test test/`
  - `cd tui && bun run build`
- Acceptance generation and acceptance tests run sequentially, from `acceptance/run-acceptance.sh`.

## Decisions

- A1: `template/swarmforge/scripts/**` is the source of truth and `swarmforge/scripts/**` is a byte-for-byte runtime mirror; the installer and updater replace the local copy from the template.
- A2: Keep runtime tooling self-contained with Python stdlib and Bun built-ins; no new npm or pip dependency was added for auditing.
- A3: Store audit data per project in `<state>/audit/audit.db` with SQLite WAL, SHA-256 deduplicated blobs, deterministic short turn ids and idempotency keyed by `agent:sessionId:turnId`.
- A4: Pricing is layered defaults + cached models.dev snapshot + local field-by-field override; a failed refresh logs and preserves the previous snapshot.
- A5: The audit write path is fail-open with a pending-file queue drained by later records, the drain command and daemon startup.
- A6: The project keeps its established `template/`, `tui/src/` and top-level `tests/` layout instead of introducing a root `src/`.
- A7: The audit package dependency direction is `events` ← `log` ← `pricing` ← `store` ← entry points; path and log helpers live in `log.py` so `store` and `pricing` never form an import cycle.
