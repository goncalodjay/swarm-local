import { test } from "node:test";
import assert from "node:assert/strict";
import { App, HERDR_STALE_POLLS, STARTUP_TIMEOUT_MS, WAKE_TIMEOUT_MS, type AgentExit, type Alerts, type TuiIO } from "../src/app.ts";
import { findAgentForRole, type HerdrAgent } from "../src/herdr.ts";
import { parseHistory } from "../src/history.ts";
import { currentPlan, type PlanDocument, type PlanView } from "../src/plan.ts";
import { frameModel } from "../src/render.ts";
import { menuItemIndex, menuItems } from "../src/menu.ts";
import type { AttachResult, AttachTarget, HandoffSnapshot, Lifecycle, LogFields, Role, TerminalSize } from "../src/types.ts";

function makeRole(role: string, index: number): Role {
  return {
    role,
    worktreeName: role,
    worktreePath: `/p/.worktrees/${role}`,
    session: `swarmforge-${role}`,
    workspaceId: `w${index + 1}`,
    paneId: `w${index + 1}:p1`,
    displayName: role[0].toUpperCase() + role.slice(1),
    agent: "opencode",
    receiveMode: "task",
  };
}

const ROLES: Role[] = ["specifier", "coder", "reviewer", "architect"].map(makeRole);

function emptySnapshot(): HandoffSnapshot {
  return { queued: [], inProcess: [], completed: [], pendingUserNote: false };
}

class FakeIO implements TuiIO {
  roles: Role[] = ROLES;
  snapshots = new Map<string, HandoffSnapshot>();
  lifecycles: Record<string, Lifecycle> = {};
  herdrAgents: HerdrAgent[] | null = [];
  stopCalls = 0;
  socket = "/tmp/swarmforge/test.sock";
  socketOk = true;
  sessionAlive = true;
  size: TerminalSize = { cols: 120, rows: 40 };
  attaches: Array<{ session: string; pane: string; socket: string }> = [];
  restored = false;
  quitCalled = false;
  logCalls: Array<{ event: string; fields: LogFields }> = [];
  private attachResolvers: Array<(result: AttachResult) => void> = [];

  readRoles(): Role[] {
    return this.roles;
  }

  readSnapshot(role: Role): HandoffSnapshot {
    return this.snapshots.get(role.role) ?? emptySnapshot();
  }

  readLifecycles(): Record<string, Lifecycle> {
    return this.lifecycles;
  }

  queryHerdrAgents(): Promise<HerdrAgent[] | null> {
    return Promise.resolve(this.herdrAgents);
  }

  historyText = "";
  lastAnswers: Record<string, string> = {};
  readGroup() {
    return null;
  }
  plan: PlanView | null = null;
  documents: Record<string, string> = {};
  readPlan(): PlanView | null {
    return this.plan;
  }
  readDocument(document: PlanDocument): string | null {
    return this.documents[document.path] ?? null;
  }
  readHistory() {
    return parseHistory(this.historyText);
  }
  readLastAnswer(role: string): string | null {
    return this.lastAnswers[role] ?? null;
  }

  attachedMarks: (string | null)[] = [];
  markAttached(role: string | null): void {
    this.attachedMarks.push(role);
  }

  lastExit: AgentExit | null = null;
  readLastExit(): AgentExit | null {
    return this.lastExit;
  }

  wakeRequests: string[] = [];
  requestWake(role: string): void {
    this.wakeRequests.push(role);
  }

  stopSwarm(): Promise<void> {
    this.stopCalls += 1;
    return Promise.resolve();
  }

  herdrStatus(role: string, status: HerdrAgent["agent_status"]): void {
    const pane = this.roles.find((r) => r.role === role)?.paneId ?? "w1:p1";
    const workspace = pane.split(":")[0] ?? "w1";
    const others = (this.herdrAgents ?? []).filter((a) => a.pane_id !== pane);
    this.herdrAgents = [...others, {
      agent: "claude", cwd: `/p/.worktrees/${role}`, agent_status: status,
      terminal_title: null, terminal_title_stripped: null, pane_id: pane, tab_id: `${workspace}:t1`, workspace_id: workspace,
    }];
  }

  socketPath(): string {
    return this.socket;
  }

  socketAvailable(): boolean {
    return this.socketOk;
  }

  terminalSize(): TerminalSize {
    return this.size;
  }

  log(event: string, fields: LogFields): void {
    this.logCalls.push({ event, fields });
  }

  attach(target: AttachTarget, socket: string): Promise<AttachResult> {
    this.attaches.push({ session: target.workspaceId, pane: target.paneId, socket });
    return new Promise((resolve) => {
      this.attachResolvers.push(resolve);
    });
  }

  sessionExists(_session: string): Promise<boolean> {
    return Promise.resolve(this.sessionAlive);
  }

  detach(): void {
    for (const resolve of this.attachResolvers) resolve({ code: 0, reason: "" });
    this.attachResolvers = [];
  }

  endSession(message: string): void {
    for (const resolve of this.attachResolvers) resolve({ code: 1, reason: message });
    this.attachResolvers = [];
  }

  endGeneric(code: number): void {
    for (const resolve of this.attachResolvers) resolve({ code, reason: "" });
    this.attachResolvers = [];
  }

  restore(): void {
    this.restored = true;
  }

  quit(): void {
    this.quitCalled = true;
  }
}

test("start lists configured roles in order", () => {
  const io = new FakeIO();
  const app = new App(io);
  app.start();
  assert.deepEqual(app.roles.map((r) => r.role), ["specifier", "coder", "reviewer", "architect"]);
});

test("startup focus is on the agents panel", () => {
  const io = new FakeIO();
  const app = new App(io);
  app.start();
  assert.equal(app.focus, "agents");
});

test("start with no socket shows error view", () => {
  const io = new FakeIO();
  io.socketOk = false;
  const app = new App(io);
  app.start();
  assert.equal(app.view, "error");
});

test("checkSocket returns to the dashboard when the socket recovers", () => {
  const io = new FakeIO();
  io.socketOk = false;
  const app = new App(io);
  app.start();
  io.socketOk = true;
  app.checkSocket();
  assert.equal(app.view, "dashboard");
});

test("start with small terminal shows too-small view", () => {
  const io = new FakeIO();
  io.size = { cols: 60, rows: 20 };
  const app = new App(io);
  app.start();
  assert.equal(app.view, "too-small");
});

test("down/up move selection and clamp at bounds", async () => {
  const io = new FakeIO();
  const app = new App(io);
  app.start();
  await app.press("down");
  assert.equal(app.selection, 1);
  await app.press("down");
  await app.press("down");
  assert.equal(app.selection, 3);
  await app.press("down");
  assert.equal(app.selection, 3);
  await app.press("up");
  assert.equal(app.selection, 2);
  await app.press("up");
  await app.press("up");
  await app.press("up");
  assert.equal(app.selection, 0);
});

test("enter attaches to the selected agent session on the socket", async () => {
  const io = new FakeIO();
  const app = new App(io);
  app.start();
  app.selection = 1;
  app.focus = "agents";
  const attaching = app.press("enter");
  assert.equal(app.view, "attached");
  io.detach();
  await attaching;
  assert.deepEqual(io.attaches, [{ session: "w2", pane: "w2:p1", socket: "/tmp/swarmforge/test.sock" }]);
  assert.equal(app.view, "dashboard");
});

test("an unexpected session end returns to the dashboard with a non-transient error", async () => {
  const io = new FakeIO();
  const app = new App(io);
  app.start();
  app.selection = 1;
  app.focus = "agents";
  const attaching = app.press("enter");
  assert.equal(app.view, "attached");
  io.endSession("server disconnected unexpectedly");
  await attaching;
  assert.equal(app.view, "dashboard");
  assert.equal(app.attachError, "server disconnected unexpectedly");
});

test("enter on a parked agent wakes it and opens its terminal once it runs", async () => {
  const io = new FakeIO();
  io.lifecycles = { specifier: "running", coder: "parked" };
  io.herdrStatus("specifier", "idle");
  const app = new App(io);
  app.start();
  await settle(app);
  app.selection = 1;
  app.focus = "agents";
  await app.press("enter");
  assert.deepEqual(io.wakeRequests, ["coder"]);
  assert.equal(app.view, "dashboard");
  assert.match(app.hint ?? "", /waking coder/);
  assert.deepEqual(io.attaches, []);
  app.selection = 0; // the human may move meanwhile
  io.lifecycles = { specifier: "running", coder: "running" };
  await settle(app);
  assert.equal(app.view, "attached");
  assert.equal(app.selection, 1);
  io.detach();
  await settle(app);
  assert.deepEqual(io.attaches, [{ session: "w2", pane: "w2:p1", socket: "/tmp/swarmforge/test.sock" }]);
  assert.equal(app.waking, null);
});

test("enter again while an agent wakes opens its shell right away", async () => {
  const io = new FakeIO();
  io.lifecycles = { coder: "parked" };
  const app = new App(io);
  app.start();
  app.selection = 1;
  app.focus = "agents";
  await app.press("enter");
  const attaching = app.press("enter");
  assert.equal(app.view, "attached");
  io.detach();
  await attaching;
  assert.equal(io.attaches.length, 1);
  assert.ok(io.logCalls.some((c) => c.event === "attach_start" && c.fields.lifecycle === "parked"));
});

test("an agent that does not wake in time has its shell opened to resume by hand", async () => {
  const io = new FakeIO();
  io.lifecycles = { coder: "parked" };
  const app = new App(io);
  let now = 0;
  app.now = () => now;
  app.start();
  app.selection = 1;
  app.focus = "agents";
  await app.press("enter");
  now = WAKE_TIMEOUT_MS;
  await settle(app);
  assert.equal(app.view, "attached");
  assert.match(app.attachError ?? "", /did not start/);
  io.detach();
});

test("a role with no recorded pane still attaches (the io falls back to the full client)", async () => {
  const io = new FakeIO();
  io.roles = ROLES.map((r, i) => (i === 1 ? { ...r, paneId: "" } : r));
  const app = new App(io);
  app.start();
  app.selection = 1;
  app.focus = "agents";
  const attaching = app.press("enter");
  io.detach();
  await attaching;
  assert.deepEqual(io.attaches, [{ session: "w2", pane: "", socket: "/tmp/swarmforge/test.sock" }]);
});

test("enter on a running agent still attaches when others are parked", async () => {
  const io = new FakeIO();
  io.lifecycles = { specifier: "parked", coder: "running" };
  const app = new App(io);
  app.start();
  app.selection = 1;
  app.focus = "agents";
  const attaching = app.press("enter");
  assert.equal(app.view, "attached");
  io.detach();
  await attaching;
  assert.deepEqual(io.attaches, [{ session: "w2", pane: "w2:p1", socket: "/tmp/swarmforge/test.sock" }]);
});

test("a starting agent opens at once and a failed one is woken first", async () => {
  for (const lifecycle of ["starting", "failed"] as const) {
    const io = new FakeIO();
    io.lifecycles = { coder: lifecycle };
    const app = new App(io);
    app.start();
    app.selection = 1;
    app.focus = "agents";
    const attaching = app.press("enter");
    io.detach();
    await attaching;
    assert.equal(io.attaches.length, lifecycle === "starting" ? 1 : 0, lifecycle);
    assert.deepEqual(io.wakeRequests, lifecycle === "failed" ? ["coder"] : [], lifecycle);
    assert.equal(app.attachError, null);
  }
});

test("a clean detach clears a previous attach error", async () => {
  const io = new FakeIO();
  const app = new App(io);
  app.start();
  app.selection = 1;
  app.focus = "agents";
  let attaching = app.press("enter");
  io.endSession("server disconnected unexpectedly");
  await attaching;
  assert.equal(app.attachError, "server disconnected unexpectedly");
  attaching = app.press("enter");
  io.detach();
  await attaching;
  assert.equal(app.attachError, null);
});

test("start logs a tui_start event", () => {
  const io = new FakeIO();
  const app = new App(io);
  app.start();
  assert.ok(io.logCalls.some((c) => c.event === "tui_start"));
});

test("attach logs attach_start and attach_end events", async () => {
  const io = new FakeIO();
  const app = new App(io);
  app.start();
  io.logCalls = [];
  app.selection = 1;
  app.focus = "agents";
  const attaching = app.press("enter");
  io.endSession("server disconnected unexpectedly");
  await attaching;
  const attachStart = io.logCalls.find((c) => c.event === "attach_start");
  const attachEnd = io.logCalls.find((c) => c.event === "attach_end");
  assert.ok(attachStart, "missing attach_start");
  assert.equal(attachStart.fields.workspaceId, "w2");
  assert.equal(attachStart.fields.socket, "/tmp/swarmforge/test.sock");
  assert.ok(attachEnd, "missing attach_end");
  assert.equal(attachEnd.fields.reason, "server disconnected unexpectedly");
  assert.equal(attachEnd.fields.code, 1);
});

test("attach_end with a clean detach logs an empty reason", async () => {
  const io = new FakeIO();
  const app = new App(io);
  app.start();
  io.logCalls = [];
  app.selection = 1;
  app.focus = "agents";
  const attaching = app.press("enter");
  io.detach();
  await attaching;
  const attachEnd = io.logCalls.find((c) => c.event === "attach_end");
  assert.ok(attachEnd, "missing attach_end");
  assert.equal(attachEnd.fields.reason, "");
});

test("generic non-zero exit with missing session logs the session root cause", async () => {
  const io = new FakeIO();
  io.sessionAlive = false;
  const app = new App(io);
  app.start();
  io.logCalls = [];
  app.selection = 1;
  app.focus = "agents";
  const attaching = app.press("enter");
  io.endGeneric(1);
  await attaching;
  const attachEnd = io.logCalls.find((c) => c.event === "attach_end");
  assert.ok(attachEnd, "missing attach_end");
  assert.equal(attachEnd.fields.reason, "herdr workspace w2 no longer exists");
  assert.equal(attachEnd.fields.socket_available, true);
  assert.equal(attachEnd.fields.session_alive, false);
});

test("opening a role whose agent died says how it ended and where to look", async () => {
  const io = new FakeIO();
  io.sessionAlive = false;
  io.lastExit = { code: 1, at: "2026-12-20T20:59:25-0300" };
  const app = new App(io);
  app.start();
  app.selection = 1;
  app.focus = "agents";
  const attaching = app.press("enter");
  io.endGeneric(1);
  await attaching;
  assert.match(app.attachError ?? "", /agent ended \(exit code 1, 2026-12-20T20:59:25-0300\)/);
  assert.match(app.attachError ?? "", /run \.\/swarm again.*-agent\.log/);
  assert.doesNotMatch(app.attachError ?? "", /allow_nested/);
});

test("generic non-zero exit with unavailable socket logs the socket root cause", async () => {
  const io = new FakeIO();
  const app = new App(io);
  app.start();
  io.socketOk = false;
  io.logCalls = [];
  app.selection = 1;
  app.focus = "agents";
  const attaching = app.press("enter");
  io.endGeneric(1);
  await attaching;
  const attachEnd = io.logCalls.find((c) => c.event === "attach_end");
  assert.ok(attachEnd, "missing attach_end");
  assert.equal(attachEnd.fields.reason, "herdr session /tmp/swarmforge/test.sock is unavailable");
  assert.equal(attachEnd.fields.socket_available, false);
  assert.equal(attachEnd.fields.session_alive, false);
});

test("generic non-zero exit with alive session logs the client exit status", async () => {
  const io = new FakeIO();
  const app = new App(io);
  app.start();
  io.logCalls = [];
  app.selection = 1;
  app.focus = "agents";
  const attaching = app.press("enter");
  io.endGeneric(1);
  await attaching;
  const attachEnd = io.logCalls.find((c) => c.event === "attach_end");
  assert.ok(attachEnd, "missing attach_end");
  assert.equal(attachEnd.fields.reason, "herdr client exited with status 1");
  assert.equal(attachEnd.fields.socket_available, true);
  assert.equal(attachEnd.fields.session_alive, true);
});

test("esc clears a persistent attach error", async () => {
  const io = new FakeIO();
  const app = new App(io);
  app.start();
  app.attachError = "server disconnected unexpectedly";
  await app.press("esc");
  assert.equal(app.attachError, null);
});

test("attach start clears a previous attach error", async () => {
  const io = new FakeIO();
  const app = new App(io);
  app.start();
  app.selection = 1;
  app.focus = "agents";
  app.attachError = "server disconnected unexpectedly";
  const attaching = app.attachSelected();
  assert.equal(app.attachError, null);
  io.detach();
  await attaching;
  assert.equal(app.attachError, null);
});

test("poll logs a socket_check event on the transition to unavailable", () => {
  const io = new FakeIO();
  const app = new App(io);
  app.start();
  io.logCalls = [];
  io.socketOk = false;
  app.poll();
  assert.ok(
    io.logCalls.some((c) => c.event === "socket_check" && c.fields.status === "unavailable"),
    "missing socket_check unavailable",
  );
});

test("poll refreshes a newly landed in-process handoff", () => {
  const io = new FakeIO();
  io.snapshots.set("coder", {
    queued: [],
    inProcess: [{ task: "fix-login", type: "git_handoff", created_at: "x", dequeued_at: "y", completed_at: null }],
    completed: [],
    pendingUserNote: false,
  });
  const app = new App(io);
  app.start();
  assert.equal(app.agents[1].status, "working");
  assert.equal(app.agents[1].task, "fix-login");
});

test("poll detects lost socket while running", () => {
  const io = new FakeIO();
  const app = new App(io);
  app.start();
  assert.equal(app.view, "dashboard");
  io.socketOk = false;
  app.poll();
  assert.equal(app.view, "error");
});

test("poll recovers to dashboard when size becomes valid", () => {
  const io = new FakeIO();
  io.size = { cols: 60, rows: 20 };
  const app = new App(io);
  app.start();
  assert.equal(app.view, "too-small");
  io.size = { cols: 120, rows: 40 };
  app.poll();
  assert.equal(app.view, "dashboard");
});

test("quit restores the terminal and quits", async () => {
  const io = new FakeIO();
  const app = new App(io);
  app.start();
  await app.press("quit");
  assert.equal(io.restored, true);
  assert.equal(io.quitCalled, true);
});

test("quit stops the whole swarm before exiting", async () => {
  const io = new FakeIO();
  const app = new App(io);
  app.start();
  await app.press("ctrl+k");
  await app.press("quit");
  assert.equal(io.stopCalls, 1);
  assert.equal(io.quitCalled, true);
  assert.ok(io.logCalls.some((c) => c.event === "swarm_stop"));
  await app.press("quit");
  assert.equal(io.stopCalls, 1, "a second quit while stopping does nothing");
});

async function settle(app: App): Promise<void> {
  app.poll();
  await new Promise((resolve) => setTimeout(resolve, 0));
}

test("a starting swarm blocks every key but quit until the specifier is ready", async () => {
  const io = new FakeIO();
  io.lifecycles = { specifier: "starting", coder: "parked" };
  const app = new App(io);
  app.start();
  assert.equal(app.starting, true);
  assert.equal(frameModel(app).view, "starting");

  await app.press("down");
  await app.press("enter");
  assert.equal(app.selection, 0);
  assert.deepEqual(io.attaches, []);

  io.lifecycles = { specifier: "running", coder: "parked" };
  io.herdrStatus("specifier", "working");
  await settle(app);
  assert.equal(app.starting, true, "still loading its instructions");

  io.herdrStatus("specifier", "idle");
  await settle(app);
  assert.equal(app.starting, false);
  assert.equal(frameModel(app).view, "dashboard");
  assert.ok(io.logCalls.some((c) => c.event === "swarm_ready"));
});

test("a specifier blocked on a question to the human counts as ready", async () => {
  const io = new FakeIO();
  io.lifecycles = { specifier: "running" };
  io.herdrStatus("specifier", "blocked");
  const app = new App(io);
  app.start();
  await settle(app);
  assert.equal(app.starting, false);
});

test("the startup gate opens after a timeout when herdr cannot see the agent", async () => {
  const io = new FakeIO();
  io.lifecycles = { specifier: "running" };
  const app = new App(io);
  let now = 1_000;
  app.now = () => now;
  app.start();
  assert.equal(app.starting, true);
  now += STARTUP_TIMEOUT_MS - 1;
  await settle(app);
  assert.equal(app.starting, true);
  now += 2;
  await settle(app);
  assert.equal(app.starting, false);
});

test("a failed specifier opens the dashboard instead of waiting forever", () => {
  const io = new FakeIO();
  io.lifecycles = { specifier: "failed" };
  const app = new App(io);
  app.start();
  assert.equal(app.starting, false);
});

test("quit while starting still stops the swarm", async () => {
  const io = new FakeIO();
  io.lifecycles = { specifier: "starting" };
  const app = new App(io);
  app.start();
  await app.press("quit");
  assert.equal(io.stopCalls, 1);
  assert.equal(io.quitCalled, true);
});

test("reattaching mid-feature with the specifier parked is not gated", () => {
  const io = new FakeIO();
  io.lifecycles = { specifier: "parked", coder: "running" };
  const app = new App(io);
  app.start();
  assert.equal(app.starting, false);
});

test("a swarm without agents.json is never gated", () => {
  const io = new FakeIO();
  const app = new App(io);
  app.start();
  assert.equal(app.starting, false);
});

test("ctrl+k enters prefix mode and esc cancels it", async () => {
  const io = new FakeIO();
  const app = new App(io);
  app.start();
  await app.press("ctrl+k");
  assert.equal(app.mode, "prefix");
  await app.press("esc");
  assert.equal(app.mode, "normal");
});

test("unmapped key cancels prefix mode silently", async () => {
  const io = new FakeIO();
  const app = new App(io);
  app.start();
  await app.press("ctrl+k");
  await app.press("j");
  assert.equal(app.mode, "normal");
  assert.equal(app.selection, 0);
});

test("tab in prefix mode cycles focus through the panels", async () => {
  const io = new FakeIO();
  const app = new App(io);
  app.start();
  assert.equal(app.focus, "agents");
  await app.press("ctrl+k");
  await app.press("tab");
  assert.equal(app.focus, "detail");
  await app.press("ctrl+k");
  await app.press("tab");
  assert.equal(app.focus, "menu");
  await app.press("ctrl+k");
  await app.press("tab");
  assert.equal(app.focus, "agents");
});

test("vim motions move selection regardless of focus", async () => {
  const io = new FakeIO();
  const app = new App(io);
  app.start();
  app.focus = "menu";
  await app.press("j");
  assert.equal(app.selection, 1);
  await app.press("k");
  assert.equal(app.selection, 0);
});

test("home and end jump to the first and last agent", async () => {
  const io = new FakeIO();
  const app = new App(io);
  app.start();
  await app.press("end");
  assert.equal(app.selection, 3);
  await app.press("g");
  assert.equal(app.selection, 0);
  await app.press("G");
  assert.equal(app.selection, 3);
  await app.press("home");
  assert.equal(app.selection, 0);
});

test("left/right navigate the menu and wrap", async () => {
  const io = new FakeIO();
  const app = new App(io);
  app.start();
  app.focus = "menu";
  await app.press("right");
  assert.equal(app.menuFocus, 1);
  await app.press("left");
  assert.equal(app.menuFocus, 0);
  await app.press("left");
  assert.equal(app.menuFocus, menuItems(app.roles).length - 1);
});

test("left/right are ignored outside the menu focus", async () => {
  const io = new FakeIO();
  const app = new App(io);
  app.start();
  app.focus = "agents";
  await app.press("right");
  assert.equal(app.menuFocus, 0);
});

test("enter on a disabled menu item shows the not-implemented hint", async () => {
  const io = new FakeIO();
  const app = new App(io);
  app.start();
  app.focus = "menu";
  app.menuFocus = menuItemIndex(menuItems(app.roles), "logs");
  await app.press("enter");
  assert.equal(app.hint, "logs: not implemented");
});

test("enter on a role menu item moves focus to agents and selects it", async () => {
  const io = new FakeIO();
  const app = new App(io);
  app.start();
  app.focus = "menu";
  app.menuFocus = menuItemIndex(menuItems(app.roles), "coder");
  await app.press("enter");
  assert.equal(app.focus, "agents");
  assert.equal(app.selection, 1);
});

test("enter on a compact lane menu item drills into its coder", async () => {
  const io = new FakeIO();
  io.roles = ["specifier", "coder-1", "reviewer-1", "coder-2", "reviewer-2"].map(makeRole);
  const app = new App(io);
  app.start();
  app.focus = "menu";
  app.menuFocus = menuItemIndex(menuItems(app.roles), "lane-2");
  await app.press("enter");
  assert.equal(app.focus, "agents");
  assert.equal(app.agents[app.selection]?.role, "coder-2");
});

test("the footer hint is transient and clears on the next key", async () => {
  const io = new FakeIO();
  const app = new App(io);
  app.start();
  app.focus = "menu";
  app.menuFocus = menuItemIndex(menuItems(app.roles), "costs");
  await app.press("enter");
  assert.equal(app.hint, "costs: not implemented");
  await app.press("down");
  assert.equal(app.hint, null);
});

test("ctrl+k then ? opens the help overlay and q closes it", async () => {
  const io = new FakeIO();
  const app = new App(io);
  app.start();
  await app.press("ctrl+k");
  await app.press("?");
  assert.equal(app.helpOpen, true);
  await app.press("quit");
  assert.equal(app.helpOpen, false);
});

test("a key that is not a help key leaves the overlay open", async () => {
  const io = new FakeIO();
  const app = new App(io);
  app.start();
  await app.press("ctrl+k");
  await app.press("?");
  await app.press("j");
  assert.equal(app.helpOpen, true);
  assert.equal(app.selection, 0);
});

test("the dashboard animates only while some agent is working or waiting", async () => {
  const io = new FakeIO();
  io.lifecycles = { specifier: "parked", coder: "parked", reviewer: "parked", architect: "parked" };
  const app = new App(io);
  app.start();
  assert.equal(app.animating, false);
  io.lifecycles = { ...io.lifecycles, coder: "running" };
  io.herdrStatus("coder", "working");
  await settle(app);
  assert.equal(app.animating, true);
  const before = app.spinnerFrame;
  app.tick();
  assert.equal(app.spinnerFrame, before + 1);
});


class RecordingAlerts implements Alerts {
  calls: string[] = [];
  needsHuman(role: string): void { this.calls.push(`needs:${role}`); }
  finished(role: string): void { this.calls.push(`done:${role}`); }
}

async function pollOnce(app: App): Promise<void> {
  app.poll();
  await new Promise((resolve) => setImmediate(resolve));
}

function alertingApp(remind = 120_000): { io: FakeIO; app: App; alerts: RecordingAlerts; clock: { t: number } } {
  const io = new FakeIO();
  const alerts = new RecordingAlerts();
  const app = new App(io, alerts, remind);
  const clock = { t: 0 };
  app.now = () => clock.t;
  app.start();
  return { io, app, alerts, clock };
}

test("an agent seen blocked is announced even if it was never seen working", async () => {
  const { io, app, alerts } = alertingApp();
  io.herdrStatus("architect", "blocked");
  await pollOnce(app);
  assert.deepEqual(alerts.calls, ["needs:architect"]);
});

test("a blocked agent is reminded every remind interval, and only then", async () => {
  const { io, app, alerts, clock } = alertingApp(120_000);
  io.herdrStatus("coder", "blocked");
  await pollOnce(app);
  clock.t = 60_000;
  await pollOnce(app);
  assert.deepEqual(alerts.calls, ["needs:coder"]);
  clock.t = 120_000;
  await pollOnce(app);
  assert.deepEqual(alerts.calls, ["needs:coder", "needs:coder"]);
});

test("a reminder interval of 0 alerts only once", async () => {
  const { io, app, alerts, clock } = alertingApp(0);
  io.herdrStatus("coder", "blocked");
  await pollOnce(app);
  clock.t = 10_000_000;
  await pollOnce(app);
  assert.deepEqual(alerts.calls, ["needs:coder"]);
});

test("an agent that is unblocked and blocked again is announced again", async () => {
  const { io, app, alerts } = alertingApp();
  io.herdrStatus("reviewer", "blocked");
  await pollOnce(app);
  io.herdrStatus("reviewer", "working");
  await pollOnce(app);
  io.herdrStatus("reviewer", "blocked");
  await pollOnce(app);
  assert.deepEqual(alerts.calls, ["needs:reviewer", "needs:reviewer"]);
});

test("a working agent that goes idle plays the finished sound", async () => {
  const { io, app, alerts } = alertingApp();
  io.herdrStatus("coder", "working");
  await pollOnce(app);
  io.herdrStatus("coder", "idle");
  await pollOnce(app);
  assert.deepEqual(alerts.calls, ["done:coder"]);
});

test("alerts keep coming while the human is inside another agent's terminal", async () => {
  const { io, app, alerts } = alertingApp();
  app.view = "attached";
  io.herdrStatus("architect", "blocked");
  await pollOnce(app);
  assert.deepEqual(alerts.calls, ["needs:architect"]);
});

test("a failed herdr query keeps the last statuses for a few polls", async () => {
  const { io, app } = alertingApp();
  io.herdrStatus("coder", "working");
  await pollOnce(app);
  io.herdrAgents = null;
  for (let i = 0; i < HERDR_STALE_POLLS; i++) {
    await pollOnce(app);
    assert.equal(app.agents[1]?.herdrStatus, "working", `poll ${i}`);
  }
  await pollOnce(app);
  assert.equal(app.agents[1]?.herdrStatus, null);
});

test("statuses follow the role's pane, not its folder", () => {
  const agent = (pane: string, cwd: string, status: HerdrAgent["agent_status"]): HerdrAgent => ({
    agent: "claude", cwd, agent_status: status, terminal_title: null, terminal_title_stripped: null,
    pane_id: pane, tab_id: "t", workspace_id: "w",
  });
  // Two roles on master share a folder; a broken worktree reports another one.
  const agents = [agent("w1:p1", "/p", "idle"), agent("w4:p1", "/p", "blocked")];
  assert.equal(findAgentForRole(agents, { paneId: "w4:p1", worktreePath: "/p/.worktrees/architect" })?.agent_status, "blocked");
  assert.equal(findAgentForRole(agents, { paneId: "w9:p1", worktreePath: "/p" }), null);
  assert.equal(findAgentForRole(agents, { paneId: "", worktreePath: "/p" })?.pane_id, "w1:p1");
});

test("herdr notifications go to the swarm's own session", async () => {
  const { notificationArgs } = await import("../src/sound.ts");
  assert.deepEqual(
    notificationArgs("request", "swarm-tui", "coder needs you", "swarmforge-abc").slice(0, 4),
    ["--session", "swarmforge-abc", "notification", "show"],
  );
  assert.equal(notificationArgs("done", "t", "b", "")[0], "notification");
});

test("h opens the selected agent's history, scrolls, and h or Esc close it", async () => {
  const io = new FakeIO();
  io.historyText = Array.from({ length: 40 }, (_, i) =>
    JSON.stringify({ at: `2026-12-03T10:${String(i).padStart(2, "0")}:00Z`, from: "coder", to: ["reviewer"], type: "git_handoff", task: `t${i}`, body: "## Cambios\n- x" }),
  ).join("\n");
  io.lastAnswers = { coder: "terminé" };
  const app = new App(io);
  app.start();
  await settle(app);
  app.selection = 1;
  app.focus = "agents";
  assert.match(frameModel(app).recent[0]?.text ?? "", /Recent messages/);
  await app.press("h");
  assert.equal(app.historyView?.role, "coder");
  assert.equal(frameModel(app).historyView?.lines[0], "Last answer from coder:");
  await app.press("j");
  await app.press("j");
  assert.equal(app.historyView?.scroll, 2);
  await app.press("k");
  assert.equal(app.historyView?.scroll, 1);
  await app.press("G");
  assert.ok((app.historyView?.scroll ?? 0) > 1);
  await app.press("enter"); // ignored while the history is open
  assert.deepEqual(io.attaches, []);
  await app.press("h");
  assert.equal(app.historyView, null);
  await app.press("h");
  await app.press("esc");
  assert.equal(app.historyView, null);
  assert.equal(app.selection, 1);
});

test("while the human is in a terminal the TUI keeps telling the scheduler, and clears it on leaving", async () => {
  const io = new FakeIO();
  const app = new App(io);
  app.start();
  app.selection = 0;
  app.focus = "agents";
  const attaching = app.press("enter");
  assert.deepEqual(io.attachedMarks, ["specifier"]);
  app.poll();
  app.poll();
  assert.deepEqual(io.attachedMarks, ["specifier", "specifier", "specifier"]);
  io.detach();
  await attaching;
  assert.equal(io.attachedMarks.at(-1), null);
  assert.equal(app.attachedRole, null);
  const before = io.attachedMarks.length;
  app.poll();
  assert.equal(io.attachedMarks.length, before);
});

function planFixture(io: FakeIO): void {
  io.roles = ["specifier", "coder-1", "reviewer-1"].map(makeRole);
  io.plan = currentPlan(JSON.stringify({
    id: "billing", title: "Billing", status: "approved", general_file: "general.md",
    features: [{ id: "api", lane: 1, status: "review" }],
  }), ["01-api.md"]);
  io.documents = {
    "general.md": Array.from({ length: 80 }, (_, index) => `general ${index + 1}`).join("\n"),
    "features/01-api.md": Array.from({ length: 60 }, (_, index) => `slice ${index + 1}`).join("\n"),
  };
}

test("p and o open complete plan Markdown, scroll, and close without quitting", async () => {
  const io = new FakeIO();
  planFixture(io);
  const app = new App(io);
  app.start();
  app.selection = 1;

  await app.press("p");
  assert.equal(app.documentView?.title, "general.md");
  assert.equal(frameModel(app).documentView?.lines.length, 80);
  assert.equal(frameModel(app).documentView?.lines.at(-1), "general 80");
  await app.press("j");
  assert.equal(app.documentView?.scroll, 1);
  await app.press("G");
  assert.ok((app.documentView?.scroll ?? 0) > 1);
  await app.press("home");
  assert.equal(app.documentView?.scroll, 0);
  await app.press("esc");
  assert.equal(app.documentView, null);

  await app.press("o");
  assert.equal(app.documentView?.title, "01-api.md");
  assert.equal(frameModel(app).documentView?.lines.length, 60);
  assert.equal(frameModel(app).documentView?.lines.at(-1), "slice 60");
  await app.press("quit");
  assert.equal(app.documentView, null);
  assert.equal(io.quitCalled, false);
});

test("o follows a reused lane and does not reopen its old PR slice when the lane is free", async () => {
  const io = new FakeIO();
  planFixture(io);
  const old = { id: "api", lane: 1, status: "awaiting_merge", pr_url: "https://example.test/pr/1" };
  const next = { id: "ui", lane: 1, status: "awaiting_merge" };
  function setPlan(features: object[]) {
    io.plan = currentPlan(JSON.stringify({
      id: "billing", title: "Billing", status: "approved", general_file: "general.md", features,
    }), ["01-api.md", "02-ui.md"]);
  }
  io.documents["features/02-ui.md"] = "# UI\n\nFull Markdown";
  setPlan([old, next]);
  const app = new App(io);
  app.start();
  app.selection = 2;

  await app.press("o");
  assert.equal(app.documentView?.title, "02-ui.md");
  assert.deepEqual(frameModel(app).documentView?.lines, ["# UI", "", "Full Markdown"]);
  await app.press("esc");

  setPlan([old, { ...next, pr_url: "https://example.test/pr/2" }]);
  app.refreshAgents();
  await app.press("o");
  assert.equal(app.documentView, null);
  assert.equal(app.hint, "No generated slice for the selected role");
});

test("Markdown cannot inject terminal controls", async () => {
  const io = new FakeIO();
  planFixture(io);
  io.documents["general.md"] = "# General\u001b[2J\r\nline\u0007\u001b]0;bad\u0007";
  const app = new App(io);
  app.start();

  await app.press("p");
  const lines = frameModel(app).documentView?.lines ?? [];
  assert.equal(lines.length, 2);
  assert.ok(lines.every((line) => !/[\u0000-\u001f\u007f-\u009f]/.test(line)));
  assert.ok(lines[1]?.includes("line"));
});

test("long Markdown wraps before scroll bounds so its tail stays reachable", async () => {
  const io = new FakeIO();
  planFixture(io);
  io.size = { cols: 80, rows: 24 };
  io.documents["general.md"] = `${"word ".repeat(40)}last`;
  const app = new App(io);
  app.start();

  await app.press("p");
  const wrapped = frameModel(app).documentView?.lines ?? [];
  assert.ok(wrapped.length > 2);
  assert.ok(wrapped.every((line) => line.length <= 74));
  await app.press("G");
  const view = frameModel(app).documentView!;
  const visible = view.lines.slice(view.scroll, view.scroll + 16);
  assert.ok(visible.some((line) => line.includes("last")));
});
