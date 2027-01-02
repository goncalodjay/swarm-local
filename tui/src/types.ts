export interface Role {
  role: string;
  worktreeName: string;
  worktreePath: string;
  session: string;
  workspaceId: string;
  /** herdr pane that hosts the role's agent ("" in swarms that predate it). */
  paneId: string;
  displayName: string;
  agent: string;
  receiveMode: string;
}

/** What `attach` needs to open one role's terminal. */
export interface AttachTarget {
  workspaceId: string;
  paneId: string;
}

/**
 * - working        the agent is busy (herdr sees it working, or it is booting)
 * - needs-human    blocked on a permission/question prompt, or a user note
 * - awaiting-reply the human-facing role sits at its prompt waiting for you
 * - finished-idle  done with its last handoff
 * - idle           nothing to show
 */
export type Status = "working" | "finished-idle" | "needs-human" | "awaiting-reply" | "idle";

/**
 * Whether a role's agent process exists, as the swarm's scheduler records it
 * in .swarmforge/agents.json. Roles are launched when work reaches them and
 * parked (process stopped) when idle, so most roles are parked most of the
 * time. `null` means the swarm predates on-demand agents: treat as running.
 */
export type Lifecycle = "running" | "starting" | "parked" | "failed";
/** `spinner` and `waiting` are animated; see `markerGlyph`. */
export type Marker = "spinner" | "waiting" | "dot" | "blank";

export interface HandoffInfo {
  task: string | null;
  type: string | null;
  created_at: string | null;
  dequeued_at: string | null;
  completed_at: string | null;
}

export interface HandoffSnapshot {
  queued: HandoffInfo[];
  inProcess: HandoffInfo[];
  completed: HandoffInfo[];
  pendingUserNote: boolean;
}

export interface AgentState {
  role: string;
  displayName: string;
  session: string;
  workspaceId: string;
  paneId: string;
  status: Status;
  marker: Marker;
  task: string | null;
  handoffs: HandoffSnapshot;
  herdrStatus: HerdrStatus | null;
  terminalTitle: string | null;
  lifecycle: Lifecycle | null;
}

export type HerdrStatus = "working" | "idle" | "blocked" | "done" | "unknown";

export type AppView = "dashboard" | "error" | "too-small" | "attached";

export type Mode = "normal" | "prefix";

export type FocusTarget = "agents" | "detail" | "menu";

export interface AttachResult {
  code: number | null;
  reason: string;
}

export interface AttachDiagnosis {
  reason: string;
  socketAvailable: boolean | null;
  sessionAlive: boolean | null;
}

export type LogFields = Record<string, string | number | boolean | null>;

export type Key =
  | "up"
  | "down"
  | "left"
  | "right"
  | "j"
  | "k"
  | "home"
  | "end"
  | "g"
  | "G"
  | "enter"
  | "quit"
  | "esc"
  | "tab"
  | "ctrl+k"
  | "h"
  | "p"
  | "o"
  | "?";

export interface TerminalSize {
  cols: number;
  rows: number;
}
