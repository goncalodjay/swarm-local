import { spawn, spawnSync, type ChildProcess } from "node:child_process";
import { existsSync, lstatSync, mkdirSync, readFileSync, readdirSync, rmSync, writeFileSync } from "node:fs";
import path from "node:path";
import { parseHistory, type HistoryEntry } from "./history.ts";
import { currentGroup, currentPlan, type GroupView, type PlanDocument, type PlanView } from "./plan.ts";
import { parseRoles } from "./roles.ts";
import { readHandoffSnapshot } from "./handoffs.ts";
import { appendLogEntry, logPathForRoot } from "./log.ts";
import { child } from "./logger.ts";
import { attachViaPty, ptyAttachSupported } from "./attach-pty.ts";
import { queryHerdrAgents as queryHerdrAgentsImpl } from "./herdr.ts";
import type { AgentExit, TuiIO } from "./app.ts";
import type { AttachResult, AttachTarget, HerdrAgent, HandoffSnapshot, Lifecycle, Role, TerminalSize } from "./types.ts";

const log = child("io");

/**
 * Hands the terminal to and from a foreground child process.
 *
 * Attaching to a role's herdr terminal means giving the terminal away completely:
 * the child inherits stdio and drives the screen until it exits. Whoever
 * owns the terminal (the OpenTUI renderer in the running TUI, plain stdio
 * in tests) supplies this pair so `attach` does not need to know which.
 */
export interface TerminalControl {
  /** Give the terminal to the child process. */
  release(): void;
  /** Take the terminal back after the child exits. */
  reclaim(): void;
}

/**
 * Fallback control used when nothing else is installed. It only restores
 * sane modes, which is all a non-rendering caller needs.
 */
const bareTerminalControl: TerminalControl = {
  release(): void {
    try {
      if (process.stdin.isTTY && process.stdin.isRaw) process.stdin.setRawMode(false);
      process.stdout.write("\x1b[?25h");
      process.stdout.write("\x1b[0m");
    } catch (err) {
      log.warn({ event: "tty_release_failed", err: errMessage(err) }, "tty release failed");
    }
  },
  reclaim(): void {
    try {
      process.stdin.resume();
    } catch (err) {
      log.warn({ event: "tty_reclaim_failed", err: errMessage(err) }, "tty reclaim failed");
    }
  },
};

let terminalControl: TerminalControl = bareTerminalControl;

/**
 * How the TUI leaves. The renderer must be torn down before the process
 * exits, otherwise the terminal is left in raw mode on the alternate
 * screen, so the owner installs its own handler.
 */
let exitHandler: (code: number) => void = (code) => process.exit(code);

/** Install the shutdown path used by `quit`. */
export function setExitHandler(handler: (code: number) => void): void {
  exitHandler = handler;
}

/** Install the terminal owner's release/reclaim pair. */
export function setTerminalControl(control: TerminalControl): void {
  terminalControl = control;
}

function releaseTty(): void {
  terminalControl.release();
}

function reclaimTty(): void {
  terminalControl.reclaim();
}

export function projectRoot(cwd: string): string {
  let dir = path.resolve(cwd);
  for (;;) {
    if (existsSync(path.join(dir, ".swarmforge", "roles.tsv"))) return dir;
    const parent = path.dirname(dir);
    if (parent === dir) throw new Error("SwarmForge project root not found");
    dir = parent;
  }
}

export function readHerdrSession(root: string): string {
  const file = path.join(root, ".swarmforge", "herdr-session");
  if (!existsSync(file)) return "";
  try {
    return readFileSync(file, "utf8").trim();
  } catch (err) {
    log.warn({ event: "herdr_session_read_failed", file, err }, "cannot read herdr-session file");
    return "";
  }
}

export function readRolesText(root: string): string {
  const file = path.join(root, ".swarmforge", "roles.tsv");
  try {
    return readFileSync(file, "utf8");
  } catch (err) {
    log.error({ event: "roles_read_failed", file, err }, "cannot read roles.tsv");
    throw err;
  }
}

export function readSnapshotForRole(role: Role): {
  snapshot: HandoffSnapshot;
  error: string | null;
} {
  const root = path.join(role.worktreePath, ".swarmforge", "handoffs");
  try {
    return { snapshot: readHandoffSnapshot(root), error: null };
  } catch (err) {
    const message = err instanceof Error ? err.message : String(err);
    log.warn(
      { event: "snapshot_read_failed", role: role.role, root, err: message },
      "cannot read handoff snapshot",
    );
    return {
      snapshot: { queued: [], inProcess: [], completed: [], pendingUserNote: false },
      error: message,
    };
  }
}

const LIFECYCLE_BY_STATUS: Record<string, Lifecycle> = {
  running: "running",
  wanted: "starting",
  parked: "parked",
  failed: "failed",
};

/** Parse the scheduler's agents.json into role -> lifecycle. */
export function parseLifecycles(text: string): Record<string, Lifecycle> {
  const out: Record<string, Lifecycle> = {};
  let data: unknown;
  try {
    data = JSON.parse(text);
  } catch {
    return out;
  }
  if (typeof data !== "object" || data === null) return out;
  for (const [role, entry] of Object.entries(data as Record<string, unknown>)) {
    const status = (entry as { status?: unknown } | null)?.status;
    if (typeof status === "string" && status in LIFECYCLE_BY_STATUS) {
      out[role] = LIFECYCLE_BY_STATUS[status];
    }
  }
  return out;
}

/** A regular file or directory below root, with no symlink path components. */
function confinedPath(root: string, relative: string, kind: "file" | "directory", extension?: string): string | null {
  if (relative === "" || relative.includes("\\") || path.isAbsolute(relative) || /[\x00-\x1f\x7f]/.test(relative)) return null;
  const segments = relative.split("/");
  if (segments.some((segment) => segment === "" || segment === "." || segment === "..")) return null;
  if (extension && !relative.endsWith(extension)) return null;
  const base = path.resolve(root);
  const resolved = path.resolve(base, relative);
  if (resolved !== base && !resolved.startsWith(`${base}${path.sep}`)) return null;
  let current = base;
  try {
    for (const [index, segment] of segments.entries()) {
      current = path.join(current, segment);
      const stat = lstatSync(current);
      if (stat.isSymbolicLink()) return null;
      const last = index === segments.length - 1;
      if (!last && !stat.isDirectory()) return null;
      if (last && (kind === "file" ? !stat.isFile() : !stat.isDirectory())) return null;
    }
    return current;
  } catch {
    return null;
  }
}

function readConfinedText(root: string, relative: string, extension: string): string | null {
  const file = confinedPath(root, relative, "file", extension);
  if (!file) return null;
  try {
    return readFileSync(file, "utf8");
  } catch {
    return null;
  }
}

function planFeatureFiles(root: string): string[] {
  const dir = confinedPath(root, ".swarmforge/plan/features", "directory");
  if (!dir) return [];
  try {
    return readdirSync(dir, { withFileTypes: true })
      .filter((entry) => entry.isFile() && entry.name.endsWith(".md"))
      .map((entry) => entry.name);
  } catch {
    return [];
  }
}

export class FileSystemTuiIO implements TuiIO {
  root: string;

  constructor(root: string) {
    this.root = root;
  }

  readRoles(): Role[] {
    try {
      return parseRoles(readRolesText(this.root));
    } catch (err) {
      log.error({ event: "roles_parse_failed", err }, "cannot parse roles.tsv");
      return [];
    }
  }

  readSnapshot(role: Role): HandoffSnapshot {
    return readSnapshotForRole(role).snapshot;
  }

  readLifecycles(): Record<string, Lifecycle> {
    const file = path.join(this.root, ".swarmforge", "agents.json");
    if (!existsSync(file)) return {};
    try {
      return parseLifecycles(readFileSync(file, "utf8"));
    } catch (err) {
      log.warn({ event: "agents_read_failed", file, err: errMessage(err) }, "cannot read agents.json");
      return {};
    }
  }

  /** Returns the herdr session name (from .swarmforge/herdr-session), not a filesystem path. */
  socketPath(): string {
    return readHerdrSession(this.root);
  }

  socketAvailable(): boolean {
    const herdrSession = this.socketPath();
    if (herdrSession === "") return false;
    try {
      const result = spawnSync("herdr", ["--session", herdrSession, "workspace", "list"], {
        stdio: ["ignore", "ignore", "ignore"],
      });
      return result.status === 0;
    } catch (err) {
      log.warn({ event: "herdr_reachability_check_failed", herdrSession, err }, "cannot reach herdr session");
      return false;
    }
  }

  terminalSize(): TerminalSize {
    return { cols: process.stdout.columns || 0, rows: process.stdout.rows || 0 };
  }

  async attach(target: AttachTarget, herdrSession: string): Promise<AttachResult> {
    const { workspaceId } = target;
    const plan = planAttach(process.platform, herdrSession, target, resolveTerminalId);
    // No terminal to stream usually means the role's workspace was closed when
    // its agent ended. Say that (diagnoseAttachEnd) instead of falling back to
    // the full client, whose nested-herdr refusal would hide the real cause.
    if (plan.mode === "workspace" && !(await this.sessionExists(workspaceId))) {
      log.warn({ event: "attach_workspace_gone", workspaceId, herdrSession }, "role workspace is gone");
      return { code: 1, reason: "" };
    }
    // Only the full client (workspace mode) is a nested herdr that herdr
    // refuses inside a herdr pane. `herdr terminal attach` streams a single
    // terminal and works fine from inside herdr, so do not block it.
    const nestedBlock = plan.mode === "workspace" ? nestedHerdrBlocked(herdrSession) : null;
    if (nestedBlock !== null) {
      log.warn({ event: "attach_nested_blocked", workspaceId, herdrSession }, nestedBlock);
      return Promise.resolve({ code: 1, reason: nestedBlock });
    }
    log.info({ event: "attach_plan", ...target, herdrSession, mode: plan.mode, args: plan.args.join(" ") }, "attach plan");
    return new Promise((resolve) => {
      releaseTty();
      log.info(
        { event: "tty_released", workspaceId, herdrSession },
        "tty released for herdr attach",
      );

      if (plan.mode === "workspace") {
        // Full herdr client: focus the role's workspace first so it opens there.
        try {
          spawnSync("herdr", ["--session", herdrSession, "workspace", "focus", workspaceId], {
            stdio: ["ignore", "ignore", "ignore"],
          });
        } catch (err) {
          log.warn(
            { event: "workspace_focus_failed", workspaceId, herdrSession, err },
            "cannot focus herdr workspace before attach",
          );
        }
      }

      if (plan.mode === "terminal" && ptyAttachSupported()) {
        // Run the attach client on a PTY we own so `ctrl+k q` can leave the
        // agent view even inside herdr, where the outer herdr eats ctrl+b.
        attachViaPty(plan.args).then(
          (code) => {
            log.info({ event: "herdr_attach_exit", code, mode: plan.mode, pty: true }, "herdr attach exited");
            reclaimTty();
            resolve({ code, reason: "" });
          },
          (err) => {
            log.error({ event: "attach_pty_failed", workspaceId, herdrSession, err }, "pty attach failed");
            reclaimTty();
            resolve({ code: -1, reason: errMessage(err) });
          },
        );
        return;
      }

      let proc: ChildProcess;
      try {
        proc = spawn("herdr", plan.args, { stdio: "inherit" });
      } catch (err) {
        log.error(
          { event: "attach_spawn_failed", workspaceId, herdrSession, err },
          "cannot spawn herdr attach",
        );
        reclaimTty();
        resolve({ code: -1, reason: errMessage(err) });
        return;
      }
      proc.on("error", (err) => {
        log.error(
          { event: "attach_runtime_error", workspaceId, herdrSession, err },
          "herdr attach runtime error",
        );
      });
      proc.on("exit", (code) => {
        log.info({ event: "herdr_attach_exit", code, mode: plan.mode }, "herdr attach exited");
        log.info({ event: "tty_reclaim_start" }, "reclaiming tty from herdr");
        reclaimTty();
        resolve({ code, reason: "" });
      });
    });
  }

  sessionExists(workspaceId: string): Promise<boolean> {
    const herdrSession = this.socketPath();
    if (herdrSession === "") return Promise.resolve(false);
    return new Promise((resolve) => {
      let proc: ChildProcess;
      try {
        proc = spawn("herdr", ["--session", herdrSession, "workspace", "get", workspaceId], {
          stdio: ["ignore", "ignore", "ignore"],
        });
      } catch (err) {
        log.warn(
          { event: "session_exists_spawn_failed", workspaceId, herdrSession, err: errMessage(err) },
          "cannot spawn herdr workspace get",
        );
        resolve(false);
        return;
      }
      proc.on("error", (err) => {
        log.warn(
          { event: "session_exists_error", workspaceId, herdrSession, err: errMessage(err) },
          "herdr workspace get error",
        );
        resolve(false);
      });
      proc.on("exit", (code) => resolve(code === 0));
    });
  }

  queryHerdrAgents(): Promise<HerdrAgent[] | null> {
    const herdrSession = this.socketPath();
    if (herdrSession === "") return Promise.resolve([]);
    return queryHerdrAgentsImpl(herdrSession);
  }

  readGroup(): GroupView | null {
    const file = path.join(this.root, ".swarmforge", "plan", "plan.json");
    try {
      return currentGroup(readFileSync(file, "utf8"));
    } catch {
      return null;
    }
  }

  readPlan(): PlanView | null {
    const text = readConfinedText(this.root, ".swarmforge/plan/plan.json", ".json");
    return text === null ? null : currentPlan(text, planFeatureFiles(this.root));
  }

  readDocument(document: PlanDocument): string | null {
    if (path.isAbsolute(document.path)) return null;
    return readConfinedText(this.root, `.swarmforge/plan/${document.path}`, ".md");
  }

  readHistory(): HistoryEntry[] {
    const file = path.join(this.root, ".swarmforge", "history", "history.jsonl");
    if (!existsSync(file)) return [];
    try {
      return parseHistory(readFileSync(file, "utf8"));
    } catch (err) {
      log.warn({ event: "history_read_failed", file, err: errMessage(err) }, "cannot read history");
      return [];
    }
  }

  readLastAnswer(role: string): string | null {
    const file = path.join(this.root, ".swarmforge", "history", "last", `${role}.txt`);
    try {
      return existsSync(file) ? readFileSync(file, "utf8") : null;
    } catch {
      return null;
    }
  }

  readLastExit(role: string): AgentExit | null {
    const file = path.join(this.root, ".swarmforge", "logs", `${role}-agent.log`);
    try {
      return existsSync(file) ? parseLastExit(readFileSync(file, "utf8")) : null;
    } catch {
      return null;
    }
  }

  /** `.swarmforge/attached`: the role the human is in, rewritten every poll (the scheduler reads its age). */
  markAttached(role: string | null): void {
    const file = path.join(this.root, ".swarmforge", "attached");
    try {
      if (role === null) rmSync(file, { force: true });
      else writeFileSync(file, `${role}\n`);
    } catch (err) {
      log.warn({ event: "attached_mark_failed", role, err: errMessage(err) }, "cannot mark attached role");
    }
  }

  /** `.swarmforge/wake/<role>`: the scheduler launches the role on its next tick. */
  requestWake(role: string): void {
    try {
      const dir = path.join(this.root, ".swarmforge", "wake");
      mkdirSync(dir, { recursive: true });
      writeFileSync(path.join(dir, role), "");
    } catch (err) {
      log.warn({ event: "wake_request_failed", role, err: errMessage(err) }, "cannot request wake");
    }
  }

  stopSwarm(): Promise<void> {
    return new Promise((resolve) => {
      let proc: ChildProcess;
      try {
        proc = spawn("bash", stopSwarmArgs(this.root), { stdio: "ignore" });
      } catch (err) {
        log.error({ event: "swarm_stop_spawn_failed", err: errMessage(err) }, "cannot run swarm stop");
        resolve();
        return;
      }
      proc.on("error", (err) => {
        log.error({ event: "swarm_stop_error", err: errMessage(err) }, "swarm stop failed");
        resolve();
      });
      proc.on("exit", (code) => {
        log.info({ event: "swarm_stopped", code }, "swarm stop finished");
        resolve();
      });
    });
  }

  log(event: string, fields: Record<string, string | number | boolean | null>): void {
    appendLogEntry(logPathForRoot(this.root), event, fields);
  }

  restore(): void {
    try {
      process.stdout.write("\x1b[?25h");
      process.stdout.write("\x1b[0m");
      if (process.stdin.isTTY && process.stdin.isRaw) process.stdin.setRawMode(false);
    } catch (err) {
      log.warn({ event: "restore_failed", err: errMessage(err) }, "cannot restore terminal");
    }
  }

  quit(): void {
    exitHandler(0);
  }
}

function errMessage(err: unknown): string {
  return err instanceof Error ? err.message : String(err);
}

/** Last `<time> agent-exit role=<role> exit_code=<n>` line of an agent log. */
export function parseLastExit(text: string): AgentExit | null {
  const last = [...text.matchAll(/^(\S+) agent-exit role=\S+ exit_code=(\d+)$/gm)].at(-1);
  return last ? { at: last[1]!, code: Number(last[2]) } : null;
}

/** `bash <root>/swarm stop`: the project's launcher tears the swarm down. */
export function stopSwarmArgs(root: string): string[] {
  return [path.join(root, "swarm"), "stop"];
}

/**
 * Synchronous variant for signal handlers (terminal closed, SIGTERM), where
 * the process is about to die and cannot wait on a callback.
 */
export function stopSwarmSync(root: string): void {
  try {
    spawnSync("bash", stopSwarmArgs(root), { stdio: "ignore", timeout: 60_000 });
  } catch (err) {
    log.error({ event: "swarm_stop_sync_failed", err: errMessage(err) }, "cannot run swarm stop");
  }
}

export const NESTED_HERDR_HINT =
  "herdr refuses to open inside herdr: set allow_nested = true under [experimental] " +
  "in ~/.config/herdr/config.toml, or run the TUI from a plain terminal";

/**
 * Inside a herdr pane (HERDR_ENV=1) the attach client is itself a nested
 * herdr, which herdr rejects unless `[experimental] allow_nested` is on. It
 * prints that refusal to the terminal we hand over and the TUI then redraws
 * on top of it, so probe first: a client started without a terminal reports
 * either the refusal or, when nesting is allowed, that it has no terminal.
 * Returns the hint to show when nesting is blocked, otherwise null.
 */
export function nestedHerdrBlocked(
  herdrSession: string,
  env: NodeJS.ProcessEnv = process.env,
  probe: (session: string) => string = probeHerdrClient,
): string | null {
  if (env.HERDR_ENV !== "1") return null;
  return /nested herdr is disabled/i.test(probe(herdrSession)) ? NESTED_HERDR_HINT : null;
}

function probeHerdrClient(herdrSession: string): string {
  try {
    const result = spawnSync("herdr", ["--session", herdrSession], {
      stdio: ["ignore", "pipe", "pipe"],
      timeout: 3000,
      encoding: "utf8",
    });
    return `${result.stdout ?? ""}${result.stderr ?? ""}`;
  } catch (err) {
    log.warn({ event: "nested_probe_failed", herdrSession, err: errMessage(err) }, "nested herdr probe failed");
    return "";
  }
}

/**
 * How to open one role's terminal.
 *
 * - `terminal`: `herdr terminal attach` streams only that role's terminal,
 *   full screen, with input. `ctrl+k q` detaches back to the TUI (translated
 *   to herdr's own `ctrl+b q`, see detach-key.ts).
 *   `--takeover` makes this client own input even if a stale one exists.
 * - `workspace`: the full herdr client focused on the role's workspace. Used
 *   on native Windows, where herdr has no direct terminal attach, and when
 *   the role's terminal cannot be resolved (old swarms without a pane id).
 */
export interface AttachPlan {
  mode: "terminal" | "workspace";
  args: string[];
}

export function planAttach(
  platform: NodeJS.Platform,
  herdrSession: string,
  target: AttachTarget,
  resolveTerminal: (session: string, paneId: string) => string | null,
): AttachPlan {
  if (platform !== "win32" && target.paneId !== "") {
    const terminalId = resolveTerminal(herdrSession, target.paneId);
    if (terminalId) {
      return {
        mode: "terminal",
        args: ["--session", herdrSession, "terminal", "attach", terminalId, "--takeover"],
      };
    }
  }
  return { mode: "workspace", args: ["--session", herdrSession] };
}

/** Key sequence that leaves an attached terminal, shown in the footer. */
export function detachHint(platform: NodeJS.Platform = process.platform): string {
  return platform === "win32" ? "" : "Ctrl+k q back";
}

/** The herdr terminal id behind a pane, or null when herdr cannot say. */
export function resolveTerminalId(herdrSession: string, paneId: string): string | null {
  try {
    const result = spawnSync("herdr", ["--session", herdrSession, "pane", "get", paneId], {
      stdio: ["ignore", "pipe", "pipe"],
      timeout: 3000,
      encoding: "utf8",
    });
    if (result.status !== 0) return null;
    return parseTerminalId(result.stdout ?? "");
  } catch (err) {
    log.warn({ event: "terminal_resolve_failed", herdrSession, paneId, err: errMessage(err) }, "cannot resolve terminal");
    return null;
  }
}

export function parseTerminalId(stdout: string): string | null {
  try {
    const parsed = JSON.parse(stdout) as { result?: { pane?: { terminal_id?: unknown } } };
    const id = parsed.result?.pane?.terminal_id;
    return typeof id === "string" && id !== "" ? id : null;
  } catch {
    return null;
  }
}
