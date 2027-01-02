import { test } from "node:test";
import assert from "node:assert/strict";
import { createTestRenderer } from "@opentui/core/testing";
import { FrameMount } from "../../src/ui/dashboard.ts";
import { darkTheme, monochromeTheme, selectTheme, statusColor } from "../../src/theme.ts";
import { planLines, type FrameModel } from "../../src/render.ts";
import { currentPlan } from "../../src/plan.ts";
import { agent, agentsForRoles, model, roles } from "../helpers/model.ts";

const WIDTH = 120;
const HEIGHT = 40;

/** Render a model through the real OpenTUI pipeline and return the frame. */
async function frameAt(m: FrameModel, width: number, height: number, theme = darkTheme): Promise<string> {
  const { renderer, renderOnce, captureCharFrame } = await createTestRenderer({ width, height });
  const mount = new FrameMount(renderer, theme);
  try {
    mount.update(m);
    await renderOnce();
    return captureCharFrame();
  } finally {
    mount.destroy();
    renderer.destroy();
  }
}

function frameOf(m: FrameModel, theme = darkTheme): Promise<string> {
  return frameAt(m, WIDTH, HEIGHT, theme);
}

function laneModel(lanes: number, cols = 80, rows = 24): FrameModel {
  const names = ["specifier", ...Array.from({ length: lanes }, (_, index) => [`coder-${index + 1}`, `reviewer-${index + 1}`]).flat()];
  const expandedRoles = names.map((name, index) => ({ ...roles[index % roles.length]!, role: name }));
  const activePlan = currentPlan(JSON.stringify({
    id: "billing", title: "Billing lanes", status: "approved", general_file: "general.md",
    features: Array.from({ length: lanes }, (_, index) => ({
      id: ["api", "ui", "worker"][index]!, lane: index + 1,
      status: index === 0 ? "awaiting_merge" : index === 1 ? "review" : "coding",
    })),
  }), ["01-api.md", "02-ui.md", "03-worker.md"]);
  const agents = expandedRoles.map((role, index) => agent(
    role,
    index === 0 ? "waiting" : role.role === "coder-2" ? "spinner" : role.role.startsWith("coder-") ? "dot" : "blank",
    null,
  ));
  return model("dashboard", agents, 1, {
    roles: expandedRoles,
    activePlan,
    plan: planLines(activePlan),
    terminalSize: { cols, rows },
    focus: "agents",
    recent: [
      { text: "Recent messages (h: full history):", tone: "default" },
      { text: "  12-03 11:00  coder-1 → reviewer-1  billing/api", tone: "default" },
    ],
  });
}

test("dashboard frame draws both panels", async () => {
  const frame = await frameOf(model("dashboard", agentsForRoles(1, "fix-login"), 1));
  assert.ok(frame.includes("Agents"), "agents panel missing");
  assert.ok(frame.includes("Detail — coder"), "detail panel missing");
  assert.ok(frame.includes("┌"), "no box drawing");
  assert.ok(frame.includes("└"), "no box drawing");
});

test("dashboard frame lists menu entries", async () => {
  const frame = await frameOf(model("dashboard", agentsForRoles(1), 1));
  for (const entry of ["[dashboard]", "[specifier]", "[coder]", "[reviewer]", "[architect]", "(logs)", "(costs)"]) {
    assert.ok(frame.includes(entry), `menu bar missing ${entry}`);
  }
});

test("dashboard frame shows the selected agent row and its task", async () => {
  const frame = await frameOf(model("dashboard", agentsForRoles(1, "fix-login"), 1));
  assert.ok(frame.includes("> ⠋ coder fix-login"), "selected row missing");
});

test("dashboard frame shows header and footer", async () => {
  const frame = await frameOf(model("dashboard", agentsForRoles(1), 1));
  assert.ok(frame.includes("SwarmForge TUI"));
  assert.ok(frame.includes("/p/.swarmforge/swarm.sock"));
  assert.ok(frame.includes("↑/↓ select"));
});

test("dashboard frame shows a non-transient attach error banner", async () => {
  const frame = await frameOf(
    model("dashboard", agentsForRoles(1), 1, { attachError: "server disconnected unexpectedly" }),
  );
  assert.ok(frame.includes("server disconnected unexpectedly"));
});

test("help overlay lists the keybindings and current focus", async () => {
  const frame = await frameOf(model("dashboard", agentsForRoles(1), 1, { helpOpen: true }));
  for (const key of ["Ctrl+k", "Tab", "j/k", "g/G"]) {
    assert.ok(frame.includes(key), `help overlay missing ${key}`);
  }
  assert.ok(frame.includes("Focus: menu"));
});

test("help overlay stays inside the terminal", async () => {
  const frame = await frameOf(model("dashboard", agentsForRoles(1), 1, { helpOpen: true }));
  for (const line of frame.split("\n")) {
    assert.ok(line.length <= WIDTH, `line overflows terminal width: ${line.length}`);
  }
});

test("error view reports the swarm as unavailable", async () => {
  const frame = await frameOf(model("error", [], 0, { errorMessage: "The swarm socket is unavailable." }));
  assert.ok(frame.includes("Swarm unavailable"));
  assert.ok(frame.includes("socket"));
});

test("starting view explains the wait and how to quit", async () => {
  const frame = await frameOf(model("starting", [agent(roles[0], "blank", null)], 0));
  assert.ok(frame.includes("Starting swarm"));
  assert.ok(frame.includes("Specifier"));
  assert.ok(frame.includes("Press q to quit and stop the swarm."));
});

test("stopping view says the swarm is being stopped", async () => {
  const frame = await frameOf(model("stopping", [], 0));
  assert.ok(frame.includes("Stopping swarm"));
});

test("too-small view reports current and required sizes", async () => {
  const frame = await frameOf(
    model("too-small", [], 0, { terminalSize: { cols: 60, rows: 20 } }),
  );
  assert.ok(frame.includes("60x20"));
  assert.ok(frame.includes("80x24"));
});

test("frame never scrolls past the terminal height", async () => {
  const frame = await frameOf(model("dashboard", agentsForRoles(1, "fix-login"), 1));
  assert.ok(frame.split("\n").length <= HEIGHT + 1, "frame taller than the terminal");
});

test("frame renders at the minimum supported terminal size", async () => {
  const { renderer, renderOnce, captureCharFrame } = await createTestRenderer({ width: 80, height: 24 });
  const mount = new FrameMount(renderer, darkTheme);
  try {
    mount.update(model("dashboard", agentsForRoles(1, "fix-login"), 1, {
      terminalSize: { cols: 80, rows: 24 },
    }));
    await renderOnce();
    const frame = captureCharFrame();
    assert.ok(frame.includes("Agents"));
    assert.ok(frame.includes("Detail — coder"));
    for (const line of frame.split("\n")) {
      assert.ok(line.length <= 80, `line overflows 80 columns: ${line.length}`);
    }
  } finally {
    mount.destroy();
    renderer.destroy();
  }
});

test("remounting a frame replaces the previous one", async () => {
  const { renderer, renderOnce, captureCharFrame } = await createTestRenderer({ width: WIDTH, height: HEIGHT });
  const mount = new FrameMount(renderer, darkTheme);
  try {
    mount.update(model("dashboard", agentsForRoles(1, "fix-login"), 1));
    await renderOnce();
    mount.update(model("dashboard", agentsForRoles(3, "ship-it"), 3));
    await renderOnce();
    const frame = captureCharFrame();
    assert.ok(frame.includes("Detail — architect"), "detail did not follow the selection");
    assert.ok(!frame.includes("fix-login"), "stale frame content survived the remount");
  } finally {
    mount.destroy();
    renderer.destroy();
  }
});

test("the monochrome theme still renders a usable frame", async () => {
  const frame = await frameOf(model("dashboard", agentsForRoles(1, "fix-login"), 1), monochromeTheme);
  assert.ok(frame.includes("> ⠋ coder fix-login"), "status must survive without color");
  assert.ok(frame.includes("[dashboard]"));
});

test("needs-human agents are legible without color", async () => {
  const blocked = [agent(roles[2]!, "waiting", "auth")];
  const frame = await frameOf(model("dashboard", blocked, 0), monochromeTheme);
  assert.ok(frame.includes("◐ reviewer"), "waiting marker must not rely on color");
  assert.ok(frame.includes("needs you"), "status label must be spelled out");
});

test("the spinners advance with the animation frame", async () => {
  const frame = await frameOf(model("dashboard", agentsForRoles(1, "fix-login"), 1, { spinnerFrame: 2 }));
  assert.ok(frame.includes("> ⠹ coder fix-login"), "working spinner must animate");
});

test("the accent is a light violet", () => {
  assert.equal(darkTheme.accentPrimary, "#b9a3f5");
  assert.equal(darkTheme.borderFocus, darkTheme.accentPrimary);
});

test("NO_COLOR selects the monochrome theme", () => {
  assert.equal(selectTheme({}), darkTheme);
  assert.equal(selectTheme({ NO_COLOR: "" }), monochromeTheme);
  assert.equal(selectTheme({ NO_COLOR: "1" }), monochromeTheme);
});

test("statusColor maps every status to a theme token", () => {
  assert.equal(statusColor(darkTheme, "working"), darkTheme.statusWarning);
  assert.equal(statusColor(darkTheme, "needs-human"), darkTheme.statusError);
  assert.equal(statusColor(darkTheme, "finished-idle"), darkTheme.statusSuccess);
  assert.equal(statusColor(darkTheme, "idle"), darkTheme.fgMuted);
});

test("a long socket path never eats the header separators", async () => {
  const frame = await frameOf(
    model("dashboard", agentsForRoles(1), 1, {
      socket: "/tmp/a-very-long-swarmforge-socket-path-that-overflows-the-header/swarm.sock",
    }),
  );
  const header = frame.split("\n")[0] ?? "";
  assert.ok(header.includes("SwarmForge TUI · socket:"), `separator lost: ${header}`);
  assert.ok(header.includes(" · poll 1s"), `separator lost: ${header}`);
  assert.ok(header.includes(" · herdr:"), `separator lost: ${header}`);
});

test("the detail panel shows recent messages and h opens the history in place of the panels", async () => {
  const m = model("dashboard", agentsForRoles(1, "login"), 1);
  m.recent = [{ text: "Recent messages (h: full history):", tone: "default" }, { text: "  12-03 10:30  coder → reviewer  login", tone: "default" }];
  let frame = await frameOf(m);
  assert.ok(frame.includes("Recent messages (h: full history):"));
  assert.ok(frame.includes("coder → reviewer  login"));
  m.historyView = { role: "coder", scroll: 1, lines: ["Last answer from coder:", "", "  terminé", "", "Messages (1), newest first:"] };
  frame = await frameOf(m);
  assert.ok(frame.includes("History — coder"));
  assert.ok(frame.includes("terminé"));
  assert.ok(!frame.includes("Last answer from coder:"), "scrolled past the first line");
  assert.ok(!frame.includes("Detail — coder"));
});

test("one to three expanded lanes stay dense and navigable at 80 columns", async () => {
  for (const lanes of [1, 2, 3]) {
    const frame = await frameAt(laneModel(lanes), 80, 24);
    assert.ok(frame.includes(`Lane ${lanes} ·`), `lane ${lanes} heading missing`);
    assert.ok(frame.includes(`[lane ${lanes}]`), `compact lane ${lanes} menu missing`);
    assert.ok(!frame.includes("[coder-1]"), "expanded roles overflow the menu");
    assert.ok(frame.includes("PR not open"), "unpublished PR state missing");
    assert.ok(frame.includes("Plan billing · approved"), "active plan missing");
    assert.ok(frame.includes("Recent messages"), "recent messages should follow the active plan");
    for (const line of frame.split("\n")) {
      assert.ok(line.length <= 80, `line overflows ${lanes} lane narrow frame: ${line.length}`);
    }
  }
});

test("the complete Markdown viewport renders the scrolled tail", async () => {
  const m = laneModel(2);
  m.documentView = {
    title: "01-api.md",
    lines: Array.from({ length: 80 }, (_, index) => index === 0 ? "# API" : `slice ${index + 1}`),
    scroll: 79,
  };
  const frame = await frameAt(m, 80, 24);
  assert.ok(frame.includes("Plan — 01-api.md"));
  assert.ok(frame.includes("slice 80"));
  assert.ok(!frame.includes("Detail — coder-1"));
});

test("narrow lane chrome truncates metadata and keeps the full specifier phase", async () => {
  const frame = await frameAt(laneModel(2), 80, 24);
  assert.ok(frame.includes("specifier plan approved"));
  assert.ok(frame.includes("Herdr: not detected"));
  assert.ok(!frame.split("\n").some((line) => line.trim() === "worktree)"));
  assert.ok(!frame.split("\n").some((line) => line.trim() === "billing/api"));
  assert.ok(frame.includes("p/o docs"));
});

test("awaiting approval stays readable at 80 columns while the specifier works", async () => {
  const m = laneModel(2);
  m.agents[0] = agent(m.roles[0]!, "spinner", null);
  m.activePlan = currentPlan(JSON.stringify({
    id: "billing", title: "Billing lanes", status: "draft", general_file: "general.md",
    features: [{ id: "api", status: "pending" }],
  }), ["01-api.md"]);
  m.plan = planLines(m.activePlan);
  const frame = await frameAt(m, 80, 24);
  assert.ok(frame.includes("specifier awaiting approval"));
  assert.ok(frame.includes("Plan billing · awaiting approval"));
});

test("plan metadata cannot emit terminal controls or extra rows", async () => {
  const m = laneModel(1);
  m.plan = [{ text: "Plan bad\u001b[2J\nInjected", tone: "default" }];
  const frame = await frameAt(m, 80, 24);
  assert.ok(!frame.includes("\u001b"));
  assert.ok(frame.includes("Plan bad[2JInjected"));
});

test("clicking general and slice Markdown emits the matching read-only document actions", async () => {
  const { renderer, renderOnce, captureCharFrame, mockMouse } = await createTestRenderer({ width: 80, height: 24 });
  const actions: Array<{ type: string; document?: { path: string } }> = [];
  const mount = new FrameMount(renderer, darkTheme, (action) => actions.push(action));
  try {
    mount.update(laneModel(2));
    await renderOnce();
    const lines = captureCharFrame().split("\n");
    for (const label of ["general.md", "2/ui · review"]) {
      const y = lines.findIndex((line) => line.includes(label));
      const x = lines[y]?.indexOf(label) ?? -1;
      assert.ok(y >= 0 && x >= 0, `${label} row not rendered`);
      await mockMouse.click(x, y);
    }
    assert.deepEqual(actions, [
      { type: "open-document", document: { kind: "general", path: "general.md" } },
      { type: "open-document", document: { kind: "slice", path: "features/02-ui.md", sliceId: "ui" } },
    ]);
  } finally {
    mount.destroy();
    renderer.destroy();
  }
});
