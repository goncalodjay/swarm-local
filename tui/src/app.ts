import type { AgentState, AppView, AttachResult, AttachTarget, FocusTarget, HerdrAgent, HerdrStatus, HandoffSnapshot, Key, Lifecycle, Mode, Role, TerminalSize } from "./types.ts";
import { diagnoseAttachEnd } from "./attach.ts";
import { moveSelection } from "./selection.ts";
import { isDisabledMenuItem, menuItems, moveMenuFocus } from "./menu.ts";
import { agentState, isAnimatedMarker } from "./status.ts";
import { child } from "./logger.ts";
import { findAgentForRole } from "./herdr.ts";
import { historyViewLines, type HistoryEntry } from "./history.ts";
import { currentLaneSlice, roleLane, type GroupView, type PlanDocument, type PlanView } from "./plan.ts";
import { markdownLines, wrapMarkdownLine } from "./terminal.ts";
import { notifyBlocked, notifyFinished } from "./sound.ts";
import { alertNeedsHuman } from "./notifications.ts";

const log = child("app");

export const REQUIRED_SIZE: TerminalSize = { cols: 80, rows: 24 };

/**
 * herdr states in which the first role's agent is ready for the user: idle
 * at its prompt, done, or blocked on a question to the human.
 */
const READY_HERDR_STATUSES = new Set(["idle", "done", "blocked"]);

/**
 * Open the dashboard anyway this long after the first role started running,
 * in case herdr cannot detect that backend's state at all.
 */
export const STARTUP_TIMEOUT_MS = 120_000;

const FOCUS_ORDER: FocusTarget[] = ["agents", "detail", "menu"];

/** Repeat the "needs you" alert this often while an agent stays blocked
 * (SWARMTUI_REMIND_MS; 0 alerts only once). */
export const DEFAULT_REMIND_MS = 120_000;

/** Failed herdr queries in a row during which the last answer is kept, so a
 * slow `herdr agent list` does not blank every status for a poll. */
export const HERDR_STALE_POLLS = 3;

/** How the operator is told about an agent. Injected so tests can see it. */
export interface Alerts {
  needsHuman(role: string): void;
  finished(role: string): void;
}

export const defaultAlerts: Alerts = {
  needsHuman(role) {
    alertNeedsHuman(role);
    notifyBlocked(role);
  },
  finished(role) {
    notifyFinished(role);
  },
};

function remindMs(env: NodeJS.ProcessEnv = process.env): number {
  const raw = env.SWARMTUI_REMIND_MS;
  if (raw === undefined || raw.trim() === "") return DEFAULT_REMIND_MS;
  const n = Number(raw);
  return Number.isFinite(n) && n >= 0 ? n : DEFAULT_REMIND_MS;
}

export interface TuiIO {
  readRoles(): Role[];
  readSnapshot(role: Role): HandoffSnapshot;
  /** Role -> lifecycle from .swarmforge/agents.json; empty when absent. */
  readLifecycles(): Record<string, Lifecycle>;
  socketPath(): string;
  socketAvailable(): boolean;
  terminalSize(): TerminalSize;
  /** Hand the terminal to the role's own herdr terminal until the human detaches. */
  attach(target: AttachTarget, socket: string): Promise<AttachResult>;
  sessionExists(session: string): Promise<boolean>;
  /** null when herdr could not be queried (as opposed to "no agents"). */
  queryHerdrAgents(): Promise<HerdrAgent[] | null>;
  log(event: string, fields: Record<string, string | number | boolean | null>): void;
  restore(): void;
  quit(): void;
  /** Stop every agent, the scheduler and the swarm's herdr session. */
  stopSwarm(): Promise<void>;
  /** Ask the scheduler to launch a parked (or failed) role, resuming its session. */
  requestWake(role: string): void;
  /** Tell the scheduler the human is inside this role's terminal (null: nobody). */
  markAttached(role: string | null): void;
  /** The feature group of the plan being built, or null. */
  readGroup(): GroupView | null;
  readPlan(): PlanView | null;
  readDocument(document: PlanDocument): string | null;
  /** Every delivered handoff with its summary, oldest first. */
  readHistory(): HistoryEntry[];
  /** The role's screen when it last finished a turn, or null. */
  readLastAnswer(role: string): string | null;
  /** How the role's agent last ended, from its exit log, or null. */
  readLastExit(role: string): AgentExit | null;
}

export interface AgentExit {
  code: number;
  at: string;
}

/** What to tell the human when the role's terminal no longer exists. */
export function agentGoneMessage(role: string, exit: AgentExit | null): string {
  const how = exit ? ` (exit code ${exit.code}, ${exit.at})` : "";
  return (
    `${role}'s agent ended${how} and its terminal is closed: ` +
    `quit (q) and run ./swarm again; details in .swarmforge/logs/${role}-agent.log and .swarmforge/daemon/handoffd.log`
  );
}

/** Give up waiting for a woken role this long after asking, and open its
 * shell instead so the human can resume it by hand. */
export const WAKE_TIMEOUT_MS = 30_000;

export class App {
  roles: Role[] = [];
  agents: AgentState[] = [];
  selection = 0;
  view: AppView = "dashboard";
  errorMessage = "";
  mode: Mode = "normal";
  focus: FocusTarget = "agents";
  menuFocus = 0;
  hint: string | null = null;
  attachError: string | null = null;
  helpOpen = false;
  /**
   * The swarm is still coming up: nothing but quit is allowed until the
   * first role's agent is running and ready, so the user cannot attach to
   * or type into a half-started swarm. Cleared once, never set again.
   */
  starting = true;
  /** Quit was requested and the swarm is being torn down. */
  stopping = false;
  now: () => number = () => Date.now();
  /** Animation frame of the working/waiting spinners; advanced by `tick`. */
  spinnerFrame = 0;
  /** How to leave an attached terminal, for the footer ("" = say nothing). */
  detachHint = "";
  io: TuiIO;
  private firstRoleRunningSince: number | null = null;
  private lastSocketAvailable: boolean | null = null;
  private lastView: AppView = "dashboard";
  private lastHerdrStatus: Map<string, HerdrStatus> = new Map();
  private herdrAgents: HerdrAgent[] = [];
  private herdrFailures = 0;
  /** A parked role that Enter asked to wake; its terminal opens once it runs. */
  waking: { role: string; since: number } | null = null;
  /** The role whose terminal the human is in, while attached. */
  attachedRole: string | null = null;
  history: HistoryEntry[] = [];
  group: GroupView | null = null;
  plan: PlanView | null = null;
  documentView: { title: string; lines: string[]; scroll: number } | null = null;
  private documentWrap: { source: string[]; width: number; lines: string[] } | null = null;
  lastAnswers: Record<string, string | null> = {};
  /** The full history of one role, opened with `h`; null when closed. */
  historyView: { role: string; scroll: number } | null = null;
  /** role -> when the operator was last alerted that it needs them. */
  private lastAlertAt: Map<string, number> = new Map();
  alerts: Alerts;
  remindMs: number;

  constructor(io: TuiIO, alerts: Alerts = defaultAlerts, remind = remindMs()) {
    this.io = io;
    this.alerts = alerts;
    this.remindMs = remind;
  }

  start(): void {
    this.io.log("tui_start", {});
    this.checkSocket();
    if (this.view === "error") return;
    try {
      this.roles = this.io.readRoles();
    } catch (err) {
      log.error({ event: "start_roles_failed", err }, "cannot read roles at start");
      this.view = "error";
      this.errorMessage = "Cannot read roles.tsv.";
      return;
    }
    this.refreshAgents();
    this.checkSize();
    log.info(
      { event: "tui_ready", roles: this.roles.length, agents: this.agents.length },
      "tui ready",
    );
  }

  refreshAgents(): void {
    const lifecycles = this.io.readLifecycles();
    this.refreshAgentStates(lifecycles);
    this.updateStarting(lifecycles);
    this.detectHerdrTransitions();
    this.alertWaitingAgents();
    this.openWokenRole();
    this.group = this.io.readGroup();
    this.plan = this.io.readPlan();
    this.refreshHistory();
  }

  private refreshHistory(): void {
    try {
      this.history = this.io.readHistory();
      const answers: Record<string, string | null> = {};
      for (const role of this.roles) answers[role.role] = this.io.readLastAnswer(role.role);
      this.lastAnswers = answers;
    } catch (err) {
      log.warn({ event: "history_refresh_failed", err }, "history refresh failed");
    }
  }

  /** Lines of the open history view (empty when closed). */
  historyLines(): string[] {
    if (!this.historyView) return [];
    const role = this.historyView.role;
    return historyViewLines(role, this.history, this.lastAnswers[role] ?? null);
  }

  openDocument(document: PlanDocument): void {
    const text = this.io.readDocument(document);
    if (text === null) {
      this.hint = `Cannot open ${document.path} safely`;
      return;
    }
    this.historyView = null;
    this.documentView = {
      title: document.path.split("/").at(-1) ?? document.path,
      lines: markdownLines(text),
      scroll: 0,
    };
  }

  documentLines(): string[] {
    if (!this.documentView) return [];
    const width = Math.max(8, this.io.terminalSize().cols - 6);
    if (this.documentWrap?.source === this.documentView.lines && this.documentWrap.width === width) {
      return this.documentWrap.lines;
    }
    const lines = this.documentView.lines.flatMap((line) => wrapMarkdownLine(line, width));
    this.documentWrap = { source: this.documentView.lines, width, lines };
    return lines;
  }

  private openSelectedSlice(): void {
    const role = this.agents[this.selection]?.role;
    const lane = role ? roleLane(role) : null;
    const slice = lane === null ? null : currentLaneSlice(this.plan, lane);
    if (!slice?.document) {
      this.hint = "No generated slice for the selected role";
      return;
    }
    this.openDocument(slice.document);
  }

  private scrollDocument(key: Key): void {
    const view = this.documentView;
    if (!view) return;
    const page = Math.max(1, this.io.terminalSize().rows - 8);
    const max = Math.max(0, this.documentLines().length - page);
    switch (key) {
      case "down":
      case "j":
        view.scroll = Math.min(max, view.scroll + 1);
        break;
      case "up":
      case "k":
        view.scroll = Math.max(0, view.scroll - 1);
        break;
      case "end":
      case "G":
        view.scroll = max;
        break;
      case "home":
      case "g":
        view.scroll = 0;
        break;
      default:
        break;
    }
  }

  private scrollHistory(key: Key): void {
    const view = this.historyView;
    if (!view) return;
    const page = Math.max(1, this.io.terminalSize().rows - 8);
    const max = Math.max(0, this.historyLines().length - page);
    switch (key) {
      case "down":
      case "j":
        view.scroll = Math.min(max, view.scroll + 1);
        break;
      case "up":
      case "k":
        view.scroll = Math.max(0, view.scroll - 1);
        break;
      case "end":
      case "G":
        view.scroll = max;
        break;
      case "home":
      case "g":
        view.scroll = 0;
        break;
      default:
        break;
    }
  }

  /** Once the role Enter woke is running (or waking took too long), open it. */
  private openWokenRole(): void {
    if (!this.waking || this.view !== "dashboard") return;
    const index = this.agents.findIndex((a) => a.role === this.waking?.role);
    const agent = this.agents[index];
    if (!agent) {
      this.waking = null;
      return;
    }
    const timedOut = this.now() - this.waking.since >= WAKE_TIMEOUT_MS;
    if (agent.lifecycle !== "running" && !timedOut) return;
    if (timedOut && agent.lifecycle !== "running") {
      this.attachError = `${agent.role} did not start; opening its shell to resume it by hand`;
    }
    this.waking = null;
    this.selection = index;
    void this.attachSelected(true);
  }

  private refreshAgentStates(lifecycles: Record<string, Lifecycle>): void {
    this.agents = this.roles.map((role, index) => {
      const snapshot = this.io.readSnapshot(role);
      const herdrAgent = findAgentForRole(this.herdrAgents, role);
      return agentState(
        role,
        snapshot,
        herdrAgent?.agent_status ?? null,
        herdrAgent?.terminal_title ?? null,
        lifecycles[role.role] ?? null,
        index === 0,
      );
    });
  }

  private updateStarting(lifecycles: Record<string, Lifecycle>): void {
    if (!this.starting) return;
    const first = this.agents[0];
    // Only the first role's startup is waited on. Once it has run (parked
    // after forwarding work, or failed) the swarm is past startup, e.g. when
    // `./swarm tui` reattaches in the middle of a feature.
    let ready: boolean;
    if (Object.keys(lifecycles).length === 0 || !first || first.lifecycle === null) {
      ready = true; // a swarm without the scheduler has nothing to wait for
    } else if (first.lifecycle === "starting") {
      ready = false;
    } else if (first.lifecycle === "running") {
      this.firstRoleRunningSince ??= this.now();
      ready =
        READY_HERDR_STATUSES.has(first.herdrStatus ?? "") ||
        this.now() - this.firstRoleRunningSince >= STARTUP_TIMEOUT_MS;
    } else {
      ready = true; // parked or failed: already past startup
    }
    if (ready) {
      this.starting = false;
      this.io.log("swarm_ready", { role: first?.role ?? null, herdr: first?.herdrStatus ?? null });
      log.info({ event: "swarm_ready" }, "swarm ready");
    }
  }

  /** A working agent that went quiet finished something: a soft sound. */
  private detectHerdrTransitions(): void {
    for (const agent of this.agents) {
      const prev = this.lastHerdrStatus.get(agent.role) ?? null;
      const curr = agent.herdrStatus ?? null;
      if (prev === curr) continue;
      this.lastHerdrStatus.set(agent.role, curr);
      if (prev === "working" && (curr === "idle" || curr === "done")) {
        try { this.alerts.finished(agent.role); } catch (err) {
          log.warn({ event: "sound_failed", role: agent.role, err }, "sound dispatch failed");
        }
      }
    }
  }

  /**
   * An agent that needs the human is announced as soon as it is seen that
   * way, whatever state it came from (a TUI that missed the "working" poll,
   * or an agent that started on a permission prompt, used to stay silent),
   * and again every `remindMs` while it keeps waiting.
   */
  private alertWaitingAgents(): void {
    const now = this.now();
    for (const agent of this.agents) {
      if (agent.status !== "needs-human") {
        this.lastAlertAt.delete(agent.role);
        continue;
      }
      const last = this.lastAlertAt.get(agent.role);
      const due = last === undefined || (this.remindMs > 0 && now - last >= this.remindMs);
      if (!due) continue;
      this.lastAlertAt.set(agent.role, now);
      this.io.log("needs_human_alert", { role: agent.role, reminder: last !== undefined });
      try { this.alerts.needsHuman(agent.role); } catch (err) {
        log.warn({ event: "alert_failed", role: agent.role, err }, "alert dispatch failed");
      }
    }
  }

  /** True while some agent shows an animated marker, so the UI must redraw. */
  get animating(): boolean {
    return this.view === "dashboard" && this.agents.some((agent) => isAnimatedMarker(agent.marker));
  }

  /** Advance the spinners one frame. */
  tick(): void {
    this.spinnerFrame = (this.spinnerFrame + 1) % 1_000_000;
  }

  checkSocket(): void {
    if (this.view === "attached") return;
    const available = this.io.socketAvailable();
    if (available === this.lastSocketAvailable) return;
    this.lastSocketAvailable = available;
    if (!available) {
      this.view = "error";
      this.errorMessage = "The swarm's herdr session is unavailable.";
      this.io.log("socket_check", { status: "unavailable" });
      log.warn({ event: "socket_unavailable" }, "socket unavailable");
    } else {
      this.io.log("socket_check", { status: "available" });
      log.info({ event: "socket_available" }, "socket available");
      if (this.view === "error") this.view = "dashboard";
    }
  }

  checkSize(): void {
    if (this.view === "attached" || this.view === "error") return;
    const size = this.io.terminalSize();
    if (size.cols < REQUIRED_SIZE.cols || size.rows < REQUIRED_SIZE.rows) {
      this.view = "too-small";
    } else if (this.view === "too-small") {
      this.view = "dashboard";
    }
    if (this.documentView) {
      const page = Math.max(1, size.rows - 8);
      const max = Math.max(0, this.documentLines().length - page);
      this.documentView.scroll = Math.min(this.documentView.scroll, max);
    }
    this.logViewTransition();
  }

  poll(): void {
    if (this.stopping) return;
    // Heartbeat: while the human is in a terminal the scheduler never stops
    // that agent or types into it (an agent waiting for input looks idle).
    if (this.view === "attached" && this.attachedRole) this.io.markAttached(this.attachedRole);
    void this.refreshHerdrAndAgents();
    this.checkSocket();
    this.checkSize();
  }

  private async refreshHerdrAndAgents(): Promise<void> {
    let agents: HerdrAgent[] | null;
    try {
      agents = await this.io.queryHerdrAgents();
    } catch (err) {
      log.warn({ event: "herdr_query_failed", err }, "herdr query threw");
      agents = null;
    }
    if (agents !== null) {
      this.herdrAgents = agents;
      this.herdrFailures = 0;
    } else if (++this.herdrFailures > HERDR_STALE_POLLS) {
      this.herdrAgents = []; // herdr is really gone: stop showing old states
    }
    this.refreshAgents();
  }

  async press(key: Key): Promise<void> {
    if (this.view === "attached" || this.stopping) return;
    this.hint = null;
    if (this.starting) {
      if (key === "quit") await this.quit();
      else if (key === "ctrl+k") this.mode = "prefix";
      else if (this.mode === "prefix") this.mode = "normal";
      return;
    }
    if (this.helpOpen) {
      if (key === "quit" || key === "esc" || key === "?") this.helpOpen = false;
      return;
    }
    if (this.documentView && this.mode !== "prefix") {
      if (key === "quit" || key === "esc" || key === "p" || key === "o") this.documentView = null;
      else this.scrollDocument(key);
      return;
    }
    if (this.historyView && this.mode !== "prefix") {
      if (key === "quit" || key === "esc" || key === "h") this.historyView = null;
      else this.scrollHistory(key);
      return;
    }
    if (this.mode === "prefix") {
      this.mode = "normal";
      switch (key) {
        case "tab":
          this.cycleFocus();
          break;
        case "?":
          this.helpOpen = true;
          break;
        case "quit":
          await this.quit();
          break;
        default:
          break;
      }
      return;
    }
    switch (key) {
      case "up":
      case "down":
      case "j":
      case "k":
      case "home":
      case "end":
      case "g":
      case "G":
        this.selection = moveSelection(this.selection, key, this.agents.length);
        break;
      case "left":
      case "right":
        if (this.focus === "menu") this.menuFocus = moveMenuFocus(this.menuFocus, key, menuItems(this.roles).length);
        break;
      case "tab":
        this.cycleFocus();
        break;
      case "enter":
        await this.activate();
        break;
      case "ctrl+k":
        this.mode = "prefix";
        break;
      case "quit":
        await this.quit();
        break;
      case "esc":
        this.attachError = null;
        break;
      case "h": {
        const agent = this.agents[this.selection];
        if (agent) {
          this.refreshHistory();
          this.documentView = null;
          this.historyView = { role: agent.role, scroll: 0 };
        }
        break;
      }
      case "p":
        if (this.plan) this.openDocument(this.plan.general);
        else this.hint = "No active plan";
        break;
      case "o":
        this.openSelectedSlice();
        break;
      default:
        break;
    }
  }

  cycleFocus(): void {
    const index = FOCUS_ORDER.indexOf(this.focus);
    this.focus = FOCUS_ORDER[(index + 1) % FOCUS_ORDER.length];
    log.debug({ event: "focus_changed", focus: this.focus }, "focus cycled");
  }

  async activate(): Promise<void> {
    if (this.focus === "agents") {
      await this.attachSelected();
      return;
    }
    if (this.focus !== "menu") return;
    const items = menuItems(this.roles);
    const item = items[this.menuFocus] ?? "dashboard";
    if (isDisabledMenuItem(item)) {
      this.hint = `${item}: not implemented`;
      log.debug({ event: "menu_disabled", item }, "menu item disabled");
      return;
    }
    const lane = /^lane-(\d+)$/.exec(item)?.[1];
    const roleIndex = lane
      ? this.roles.findIndex((role) => role.role === `coder-${lane}`)
      : this.roles.findIndex((role) => role.role === item);
    if (roleIndex >= 0) {
      this.focus = "agents";
      this.selection = roleIndex;
    }
  }

  /**
   * Open the selected role's terminal. A parked or failed role is woken
   * first (its session resumed by the scheduler) and opened once it runs;
   * Enter again while it wakes, or `force`, opens its shell right away, where
   * the human can resume the agent by hand when a launch went wrong.
   */
  async attachSelected(force = false): Promise<void> {
    const agent = this.agents[this.selection];
    if (!agent) {
      log.warn({ event: "attach_no_agent", selection: this.selection }, "no agent at selection");
      return;
    }
    const asleep = agent.lifecycle === "parked" || agent.lifecycle === "failed";
    const alreadyWaking = this.waking?.role === agent.role;
    if (asleep && !force && !alreadyWaking) {
      this.waking = { role: agent.role, since: this.now() };
      this.io.requestWake(agent.role);
      this.io.log("wake_request", { role: agent.role, lifecycle: agent.lifecycle });
      this.hint = `waking ${agent.role}… its terminal opens when it is up (Enter again: open its shell now)`;
      return;
    }
    if (alreadyWaking) this.waking = null;
    if (!force) this.attachError = null;
    log.info(
      { event: "attach_start", role: agent.role, workspaceId: agent.workspaceId, paneId: agent.paneId, socket: this.io.socketPath() },
      "attaching",
    );
    this.io.log("attach_start", {
      role: agent.role,
      workspaceId: agent.workspaceId,
      paneId: agent.paneId,
      lifecycle: agent.lifecycle,
      socket: this.io.socketPath(),
    });
    this.attachedRole = agent.role;
    this.io.markAttached(agent.role);
    this.beginAttach();
    let result: AttachResult;
    try {
      result = await this.io.attach({ workspaceId: agent.workspaceId, paneId: agent.paneId }, this.io.socketPath());
    } catch (err) {
      log.error({ event: "attach_threw", workspaceId: agent.workspaceId, err }, "attach threw");
      this.resumeAfterDetach({ code: -1, reason: errMessage(err) });
      return;
    }
    const diagnosis = await diagnoseAttachEnd(result, agent.workspaceId, this.io);
    this.io.log("attach_end", {
      role: agent.role,
      workspaceId: agent.workspaceId,
      code: result.code,
      reason: diagnosis.reason,
      socket_available: diagnosis.socketAvailable,
      session_alive: diagnosis.sessionAlive,
    });
    log.info(
      {
        event: "attach_end",
        role: agent.role,
        workspaceId: agent.workspaceId,
        code: result.code,
        reason: diagnosis.reason,
        socket_available: diagnosis.socketAvailable,
        session_alive: diagnosis.sessionAlive,
      },
      "attach ended",
    );
    const gone = diagnosis.socketAvailable === true && diagnosis.sessionAlive === false;
    const reason = gone ? agentGoneMessage(agent.role, this.io.readLastExit(agent.role)) : diagnosis.reason;
    this.resumeAfterDetach({ code: result.code, reason });
  }

  beginAttach(): void {
    this.view = "attached";
  }

  resumeAfterDetach(result: AttachResult): void {
    this.view = "dashboard";
    this.attachedRole = null;
    this.io.markAttached(null);
    this.attachError = result.reason === "" ? null : result.reason;
    this.poll();
    this.logViewTransition();
  }

  /**
   * Quitting the TUI ends the swarm: every agent, the scheduler and the
   * herdr session are stopped so nothing keeps holding memory. Sessions are
   * kept, so the next `./swarm` resumes them.
   */
  async quit(): Promise<void> {
    if (this.stopping) return;
    this.stopping = true;
    log.info({ event: "tui_quit" }, "tui quitting; stopping swarm");
    this.io.log("swarm_stop", {});
    try {
      await this.io.stopSwarm();
    } catch (err) {
      log.error({ event: "swarm_stop_failed", err }, "stopping the swarm failed");
    }
    this.io.restore();
    this.io.quit();
  }

  private logViewTransition(): void {
    if (this.view !== this.lastView) {
      log.debug(
        { event: "view_changed", from: this.lastView, to: this.view },
        "view changed",
      );
      this.lastView = this.view;
    }
  }
}

function errMessage(err: unknown): string {
  return err instanceof Error ? err.message : String(err);
}