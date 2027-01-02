/**
 * Frame model and text formatting.
 *
 * This module is pure: it turns application state into plain strings and
 * never emits escape sequences. All color and layout live in the OpenTUI
 * layer (`ui/dashboard.ts`), which reads these strings and styles them
 * with theme tokens. Keeping the two apart means the wording can be tested
 * without a terminal, and the styling can change without touching wording.
 */

import { REQUIRED_SIZE, type App } from "./app.ts";
import { entriesFor, entryGist, entryHeading, lastLines, type HistoryEntry } from "./history.ts";
import { currentLaneSlice, roleLane, type GroupView, type PlanDocument, type PlanSlice, type PlanView } from "./plan.ts";
import { isDisabledMenuItem, MENU_DASHBOARD, menuItems } from "./menu.ts";
import { lifecycleLabel } from "./status.ts";
import type { AgentState, FocusTarget, HandoffInfo, Mode, Role, Status, TerminalSize } from "./types.ts";

/** Width of the agents panel, in columns. */
export const PANEL_WIDTH = 30;

export interface FrameModel {
  view: "dashboard" | "error" | "too-small" | "starting" | "stopping";
  roles: Role[];
  agents: AgentState[];
  selection: number;
  errorMessage: string;
  attachError: string | null;
  terminalSize: TerminalSize;
  requiredSize: TerminalSize;
  socket: string;
  mode: Mode;
  focus: FocusTarget;
  menuFocus: number;
  hint: string | null;
  helpOpen: boolean;
  herdrMatched: number;
  herdrTotal: number;
  /** Animation frame for the working/waiting spinners. */
  spinnerFrame: number;
  /** Footer note on how to come back from an attached terminal ("" = none). */
  detachHint: string;
  /** Recent messages and last answer of the selected role, for the detail panel. */
  recent: DetailLine[];
  /** The feature group being built (empty when the plan uses none). */
  group?: DetailLine[];
  /** The open full-history view (`h`), or null. */
  historyView: { role: string; lines: string[]; scroll: number } | null;
  /** Active plan rows, with general and slice document actions. */
  plan?: DetailLine[];
  activePlan?: PlanView | null;
  /** Complete read-only Markdown view (`p` general, `o` slice), or null. */
  documentView?: { title: string; lines: string[]; scroll: number } | null;
}

export function frameModel(app: App): FrameModel {
  let herdrMatched = 0;
  for (const agent of app.agents) {
    if (agent.herdrStatus !== null) herdrMatched += 1;
  }
  return {
    view: frameView(app),
    roles: app.roles,
    agents: app.agents,
    selection: app.selection,
    errorMessage: app.errorMessage,
    attachError: app.attachError,
    terminalSize: app.io.terminalSize(),
    requiredSize: REQUIRED_SIZE,
    socket: app.io.socketPath(),
    mode: app.mode,
    focus: app.focus,
    menuFocus: app.menuFocus,
    hint: app.hint,
    helpOpen: app.helpOpen,
    herdrMatched,
    herdrTotal: app.roles.length,
    spinnerFrame: app.spinnerFrame,
    detachHint: app.detachHint,
    group: groupLines(app.group),
    plan: planLines(app.plan ?? null),
    activePlan: app.plan ?? null,
    recent: recentLines(app.agents[app.selection]?.role ?? null, app.history, app.lastAnswers, app.plan?.id ?? null),
    historyView: app.historyView
      ? { role: app.historyView.role, lines: app.historyLines(), scroll: app.historyView.scroll }
      : null,
    documentView: app.documentView
      ? { ...app.documentView, lines: app.documentLines() }
      : null,
  };
}

export function groupLines(group: GroupView | null): DetailLine[] {
  if (!group) return [];
  return [
    { text: `Grupo ${group.name}: ${group.merged} de ${group.members.length} mergeadas`, tone: "default" },
    ...group.members.map((m): DetailLine => ({ text: `  ${m.id}: ${m.status}`, tone: "muted" })),
  ];
}

export function planLines(plan: PlanView | null): DetailLine[] {
  if (!plan) return [];
  const phase = plan.status === "draft" ? "awaiting approval" : plan.status;
  const lines: DetailLine[] = [
    { text: `Plan ${plan.id} · ${phase}`, tone: "default" },
    { text: `  p ${plan.general.path}`, tone: "muted", document: plan.general },
  ];
  for (const slice of plan.slices) {
    const status = sliceStageLabel(slice);
    const lane = slice.lane === null ? "" : `${slice.lane}/`;
    lines.push({
      text: `  ${slice.document ? "o" : "-"} ${lane}${slice.id} · ${status}`,
      tone: "muted",
      ...(slice.document ? { document: slice.document } : {}),
    });
  }
  return lines;
}

function sliceStageLabel(slice: PlanSlice): string {
  if (slice.status !== "awaiting_merge") return slice.status;
  if (slice.lane === null) return "PR pending";
  if (slice.prClosed) return "PR closed";
  return slice.prRecorded ? "awaiting merge" : "PR not open";
}

const RECENT_MESSAGES = 3;
const RECENT_ANSWER_LINES = 6;

/** The selected role's last messages (with the gist of each) and the tail of its last answer. */
export function recentLines(
  role: string | null,
  history: HistoryEntry[],
  lastAnswers: Record<string, string | null>,
  activePlan: string | null = null,
): DetailLine[] {
  if (!role) return [];
  const lines: DetailLine[] = [];
  const entries = entriesFor(history, role);
  const identified = activePlan !== null && entries.some((entry) => entry.plan !== "");
  const relevant = identified ? entries.filter((entry) => entry.plan === activePlan) : entries;
  const mine = relevant.slice(-RECENT_MESSAGES).reverse();
  if (mine.length > 0) {
    lines.push({ text: "Recent messages (h: full history):", tone: "default" });
    for (const e of mine) {
      lines.push({ text: `  ${entryHeading(e)}`, tone: "default" });
      const gist = entryGist(e);
      if (gist) lines.push({ text: `    ${gist}`, tone: "muted" });
    }
  }
  const answer = lastLines(lastAnswers[role] ?? null, RECENT_ANSWER_LINES);
  if (answer.length > 0) {
    lines.push({ text: mine.length > 0 ? "Last answer:" : "Last answer (h: full history):", tone: "default" });
    for (const line of answer) lines.push({ text: `  ${line}`, tone: "muted" });
  }
  return lines;
}

function frameView(app: App): FrameModel["view"] {
  if (app.stopping) return "stopping";
  if (app.view === "error" || app.view === "too-small") return app.view;
  if (app.starting) return "starting";
  return "dashboard";
}

export function renderStarting(agents: AgentState[]): string[] {
  const first = agents[0];
  const who = first ? first.displayName : "the first role";
  const state =
    first?.lifecycle === "running" ? `${who} is loading its instructions`
    : `waiting for ${who} to start`;
  return [
    "Starting swarm",
    "",
    `${state}…`,
    "Agents open as soon as it is ready.",
    "Press q to quit and stop the swarm.",
  ];
}

export function renderStopping(): string[] {
  return [
    "Stopping swarm",
    "",
    "Stopping every agent and the swarm's herdr session…",
  ];
}

/** Working: a braille spinner. Waiting: a slower quarter-circle turn. */
export const WORKING_FRAMES = ["⠋", "⠙", "⠹", "⠸", "⠼", "⠴", "⠦", "⠧", "⠇", "⠏"] as const;
export const WAITING_FRAMES = ["◐", "◓", "◑", "◒"] as const;

/** Spinner frames advance this often, in milliseconds. */
export const SPINNER_INTERVAL_MS = 120;
/** The waiting spinner turns once every this many frames: slower, calmer. */
const WAITING_SLOWDOWN = 3;

export function markerGlyph(marker: AgentState["marker"], frame = 0): string {
  switch (marker) {
    case "spinner":
      return WORKING_FRAMES[frame % WORKING_FRAMES.length];
    case "waiting":
      return WAITING_FRAMES[Math.floor(frame / WAITING_SLOWDOWN) % WAITING_FRAMES.length];
    case "dot":
      return "●";
    default:
      return " ";
  }
}

export function statusLabel(status: Status): string {
  switch (status) {
    case "working":
      return "working";
    case "needs-human":
      return "needs you";
    case "awaiting-reply":
      return "waiting for reply";
    case "finished-idle":
      return "finished";
    default:
      return "idle";
  }
}

export interface HandoffEvent {
  at: string;
  label: string;
  task: string | null;
}

export function snapshotEvents(snapshot: AgentState["handoffs"]): HandoffEvent[] {
  const events: HandoffEvent[] = [];
  for (const [state, handoffs] of [
    ["queued", snapshot.queued],
    ["in process", snapshot.inProcess],
    ["completed", snapshot.completed],
  ] as const) {
    for (const handoff of handoffs) pushEvents(events, handoff, state);
  }
  return events;
}

function pushEvents(events: HandoffEvent[], h: HandoffInfo, state: string): void {
  if (h.created_at) events.push({ at: h.created_at, label: `created (${state})`, task: h.task });
  if (h.dequeued_at) events.push({ at: h.dequeued_at, label: "dequeued", task: h.task });
  if (h.completed_at) events.push({ at: h.completed_at, label: "completed", task: h.task });
}

/** Title shown in the top border of the frame. */
export const APP_TITLE = "SwarmForge TUI";

/** Segments of the header line, so each can carry its own emphasis. */
export interface HeaderSegments {
  socket: string;
  poll: string;
  herdr: string;
  /** True when herdr matched no agent, which the UI warns about. */
  herdrDegraded: boolean;
  size: string;
}

export function headerSegments(model: FrameModel): HeaderSegments {
  return {
    socket: model.socket === "" ? "socket: —" : `socket: ${model.socket}`,
    poll: "poll 1s",
    herdr: `herdr: ${model.herdrMatched}/${model.herdrTotal} matched`,
    herdrDegraded: model.herdrMatched === 0,
    size: `${model.terminalSize.cols}x${model.terminalSize.rows}`,
  };
}

export function renderHeader(model: FrameModel): string {
  const s = headerSegments(model);
  return `${APP_TITLE} · ${s.socket} · ${s.poll} · ${s.herdr} · ${s.size}`;
}

/** One entry of the menu bar, already decorated with its brackets. */
export interface MenuEntry {
  item: string;
  text: string;
  disabled: boolean;
  active: boolean;
  isDashboard: boolean;
}

export function menuEntries(
  roles: Role[],
  focus: FocusTarget = "agents",
  menuFocus = 0,
): MenuEntry[] {
  return menuItems(roles).map((item, index) => {
    const disabled = isDisabledMenuItem(item);
    return {
      item,
      text: `${disabled ? "(" : "["}${item.replace(/^lane-(\d+)$/, "lane $1")}${disabled ? ")" : "]"}`,
      disabled,
      active: focus === "menu" && index === menuFocus,
      isDashboard: item === MENU_DASHBOARD,
    };
  });
}

export function renderMenuBar(roles: Role[], focus: FocusTarget = "agents", menuFocus = 0): string {
  return menuEntries(roles, focus, menuFocus)
    .map((entry) => entry.text)
    .join(" ");
}

/** An agent row split so the status glyph can carry its own color. */
export interface AgentRowParts {
  selector: string;
  glyph: string;
  rest: string;
}

export function agentRowParts(agent: AgentState, selected: boolean, frame = 0): AgentRowParts {
  const task = agent.task ?? "";
  const lifecycle =
    agent.lifecycle === null || agent.lifecycle === "running" ? "" : ` (${lifecycleLabel(agent.lifecycle)})`;
  return {
    selector: `${selected ? ">" : " "} `,
    glyph: markerGlyph(agent.marker, frame),
    rest: ` ${agent.role}${lifecycle}${task !== "" ? " " + task : ""}`,
  };
}

export function renderAgentRow(agent: AgentState, selected: boolean, frame = 0): string {
  const parts = agentRowParts(agent, selected, frame);
  return `${parts.selector}${parts.glyph}${parts.rest}`;
}

export function renderAgentsPanel(agents: AgentState[], selection: number, frame = 0): string[] {
  return agents.map((agent, index) => renderAgentRow(agent, index === selection, frame));
}

export type AgentPanelRow =
  | { kind: "lane"; text: string }
  | { kind: "agent"; agentIndex: number; parts: AgentRowParts };

function specifierPhaseLabel(plan: PlanView | null): string {
  if (!plan) return "interview";
  if (plan.status === "approved") return "plan approved";
  if (plan.status === "done") return "plan done";
  return plan.status === "draft" ? "awaiting approval" : "plan status unknown";
}

/** Dense lane headings interleaved with the same selectable role rows. */
export function agentPanelRows(agents: AgentState[], plan: PlanView | null, selection = -1, frame = 0): AgentPanelRow[] {
  const laneTeam = agents.some((agent) => roleLane(agent.role) !== null);
  if (!laneTeam) {
    return agents.map((agent, agentIndex) => ({
      kind: "agent", agentIndex, parts: agentRowParts(agent, agentIndex === selection, frame),
    }));
  }
  const rows: AgentPanelRow[] = [];
  const seen = new Set<number>();
  for (const [agentIndex, agent] of agents.entries()) {
    const lane = roleLane(agent.role);
    if (lane === null) {
      const parts = agentRowParts(agent, agentIndex === selection, frame);
      if (agent.role === "specifier") parts.rest = ` ${agent.role} ${specifierPhaseLabel(plan)}`;
      rows.push({ kind: "agent", agentIndex, parts });
      continue;
    }
    if (!seen.has(lane)) {
      const slice = currentLaneSlice(plan, lane);
      rows.push({ kind: "lane", text: `Lane ${lane}${slice ? ` · ${slice.id}` : ""}` });
      seen.add(lane);
    }
    rows.push({
      kind: "agent",
      agentIndex,
      parts: {
        selector: agentIndex === selection ? "> " : "  ",
        glyph: markerGlyph(agent.marker, frame),
        rest: ` ${agent.role} ${statusLabel(agent.status)}`,
      },
    });
  }
  return rows;
}

/** A detail line plus the semantic role its value carries. */
export interface DetailLine {
  text: string;
  tone: "default" | "muted" | "status";
  status?: Status;
  document?: PlanDocument;
}

export function detailLines(agent: AgentState | null): DetailLine[] {
  if (!agent) return [{ text: "No agent selected", tone: "muted" }];
  const lines: DetailLine[] = [];
  lines.push({ text: `Task: ${agent.task ?? "—"}`, tone: "default" });
  lines.push({ text: `State: ${statusLabel(agent.status)}`, tone: "status", status: agent.status });
  if (agent.lifecycle !== null) lines.push(lifecycleLine(agent.lifecycle));
  if (agent.lifecycle !== null && agent.lifecycle !== "running") {
    // No process, so herdr has nothing to detect; don't report that as a fault.
  } else if (agent.herdrStatus !== null) {
    lines.push({ text: `Herdr: ${agent.herdrStatus}`, tone: "default" });
  } else {
    lines.push({ text: "Herdr: not detected", tone: "muted" });
  }
  if (agent.terminalTitle) {
    lines.push({ text: `Title: ${agent.terminalTitle}`, tone: "default" });
  }
  const ip = agent.handoffs.inProcess[0];
  if (ip) {
    lines.push({ text: "Timestamps:", tone: "default" });
    lines.push({ text: `  created:   ${ip.created_at ?? "—"}`, tone: "muted" });
    lines.push({ text: `  dequeued:  ${ip.dequeued_at ?? "—"}`, tone: "muted" });
    lines.push({ text: `  completed: ${ip.completed_at ?? "—"}`, tone: "muted" });
  }
  const events = snapshotEvents(agent.handoffs);
  if (events.length > 0) {
    lines.push({ text: "Recent events:", tone: "default" });
    for (const event of events.slice(0, 6)) {
      lines.push({
        text: `  ${event.at} ${event.label}${event.task ? " " + event.task : ""}`,
        tone: "muted",
      });
    }
  }
  return lines;
}

function lifecycleLine(lifecycle: NonNullable<AgentState["lifecycle"]>): DetailLine {
  switch (lifecycle) {
    case "running":
      return { text: "Agent: running", tone: "default" };
    case "starting":
      return { text: "Agent: starting", tone: "muted" };
    case "parked":
      return { text: "Agent: parked — starts when work reaches it", tone: "muted" };
    default:
      return { text: "Agent: failed — kept exiting at launch; restart the swarm", tone: "muted" };
  }
}

/** Title of the detail panel for the selected agent. */
export function detailTitle(agent: AgentState | null): string {
  return agent ? `Detail — ${agent.role}` : "Detail";
}

export function renderDetailPane(agent: AgentState | null): string[] {
  if (!agent) return ["No agent selected"];
  return [detailTitle(agent), ...detailLines(agent).map((line) => line.text)];
}

export function renderLegend(frame = 0, laneTeam = false): string {
  const pr = laneTeam ? "" : " · ○ PR pending";
  return `${markerGlyph("spinner", frame)} working · ${markerGlyph("waiting", frame)} waiting · ${markerGlyph("dot")} finished${pr} · blank idle`;
}

export function renderFooter(mode: Mode, hint: string | null, helpOpen: boolean, _detach = ""): string {
  if (hint !== null) return hint;
  if (helpOpen) return "q / Esc close help";
  if (mode === "prefix") return "Tab cycle focus · ? help · q quit · Esc cancel";
  return "↑/↓ select · Enter terminal · p/o docs · h history · Ctrl+k menu · q quit";
}

export function renderError(errorMessage: string): string[] {
  return ["Swarm unavailable", "", errorMessage];
}

export function renderTooSmall(current: TerminalSize, required: TerminalSize): string[] {
  return [
    "Terminal too small",
    "",
    `Current size: ${current.cols}x${current.rows}`,
    `Required size: ${required.cols}x${required.rows}`,
  ];
}

/** Rows of the help overlay, as label/keys pairs. */
export const HELP_ROWS: ReadonlyArray<readonly [string, string]> = [
  ["Motion", "↑/↓ · j/k   select"],
  ["Jump", "Home/End · g/G"],
  ["h", "history of the selected agent"],
  ["p / o", "general plan / active lane slice"],
  ["Attached", "Ctrl+k q back"],
  ["Menu", "←/→ · Enter  select"],
  ["Ctrl+k", "Tab   cycle focus"],
  ["Ctrl+k", "?     help"],
  ["Ctrl+k", "q     quit"],
  ["Esc", "cancel"],
];

export function helpLines(focus: FocusTarget): string[] {
  return [
    `Focus: ${focus}`,
    ...HELP_ROWS.map(([label, keys]) => `${label.padEnd(8)}${keys}`),
    "Close   q · Esc · ?",
  ];
}
