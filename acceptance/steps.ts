import assert from "node:assert/strict";
import { existsSync, readFileSync, rmSync } from "node:fs";
import path from "node:path";
import {
  cleanupWorld,
  createWorld,
  startSwarm,
  writeInProcessHandoff,
  writeCompletedHandoff,
  writeUserNote,
  captureFrame,
  findAgentRow,
  parseAgentRow,
  markerForName,
  logLines,
  installedBundlePath,
  writeSwarmLocalBundle,
  removeSwarmLocalBundle,
  runSwarmInitInstall,
  createInstalledBundle,
  launchMarkerPath,
  markerWritingBundle,
  runInstalledTui,
  type World,
} from "./world.ts";
import type { StepHandlerDef } from "./runtime.ts";
import { menuItemIndex, menuItems } from "../tui/src/menu.ts";
import type { Key } from "../tui/src/types.ts";

type Handler = StepHandlerDef<World>;

function agentsPanelRoles(world: World): string[] {
  const configured = new Set(world.app.roles.map((r) => r.role));
  const roles: string[] = [];
  for (const line of world.frame) {
    const row = parseAgentRow(line);
    if (row && configured.has(row.role)) roles.push(row.role);
  }
  return roles;
}

async function refreshAndCapture(world: World): Promise<void> {
  world.app.refreshAgents();
  await captureFrame(world);
}

function roleRowText(world: World, role: string): string {
  const row = findAgentRow(world, role);
  return `${row.selected ? ">" : " "} ${row.marker} ${row.role}${row.task ? " " + row.task : ""}`;
}

function logFieldValue(line: string, field: string): string | null {
  const match = new RegExp(`(?:^|\\s)${field}="((?:\\\\.|[^"])*)"|(?:^|\\s)${field}=(\\S+)`).exec(line);
  if (!match) return null;
  const raw = match[1] ?? match[2];
  return raw.replace(/\\"/g, '"').replace(/\\\\/g, "\\");
}

function attachEndLines(world: World, session: string): string[] {
  return logLines(world).filter((line) => line.includes("attach_end") && line.includes(`session=${session}`));
}

export function createHandlers(): Handler[] {
  const handlers: Handler[] = [];

  handlers.push({
    pattern: /^a running swarm with the configured roles$/,
    run: async (world) => {
      startSwarm(world);
      world.app.start();
    },
  });

  handlers.push({
    pattern: /^the TUI starts$/,
    run: async (world) => {
      world.app.start();
      await captureFrame(world);
    },
  });

  handlers.push({
    pattern: /^the TUI renders the agents panel$/,
    run: refreshAndCapture,
  });

  handlers.push({
    pattern: /^the TUI renders the detail pane$/,
    run: refreshAndCapture,
  });

  handlers.push({
    pattern: /^the TUI renders$/,
    run: refreshAndCapture,
  });

  handlers.push({
    pattern: /^the TUI is showing the dashboard$/,
    run: async (world) => {
      world.app.start();
      assert.equal(world.app.view, "dashboard");
      await captureFrame(world);
    },
  });

  handlers.push({
    pattern: /^the TUI renders the dashboard$/,
    run: async (world) => {
      assert.equal(world.app.view, "dashboard");
      await captureFrame(world);
    },
  });

  handlers.push({
    pattern: /^the TUI shows the terminal-too-small screen$/,
    run: async (world) => {
      assert.equal(world.app.view, "too-small");
      await captureFrame(world);
    },
  });

  handlers.push({
    pattern: /^the agents panel lists the configured roles in order$/,
    run: async (world) => {
      const expected = world.app.roles.map((r) => r.role);
      assert.deepEqual(agentsPanelRoles(world), expected);
    },
  });

  handlers.push({
    pattern: /^the menu bar shows entries for dashboard, each role, logs and costs$/,
    run: async (world) => {
      for (const entry of ["[dashboard]", "[specifier]", "[coder]", "[reviewer]", "[architect]", "(logs)", "(costs)"]) {
        assert.ok(world.rendered.includes(entry), `menu bar missing ${entry}`);
      }
    },
  });

  handlers.push({
    pattern: /^the logs and costs entries are shown as disabled$/,
    run: async (world) => {
      assert.ok(world.rendered.includes("(logs)"));
      assert.ok(world.rendered.includes("(costs)"));
    },
  });

  handlers.push({
    pattern: /^the footer shows the available keybindings$/,
    run: async (world) => {
      assert.ok(world.rendered.includes("↑/↓ select"));
    },
  });

  handlers.push({
    pattern: /^the agent (\S+) has the handoff state (one handoff in process)$/,
    run: async (world, _step, _example, [role]) => {
      writeInProcessHandoff(world, role, "task");
    },
  });

  handlers.push({
    pattern: /^the agent (\S+) has the handoff state (completed tasks and nothing pending)$/,
    run: async (world, _step, _example, [role]) => {
      writeCompletedHandoff(world, role, "done");
    },
  });

  handlers.push({
    pattern: /^the agent (\S+) has the handoff state (nothing completed and nothing pending)$/,
    run: async () => {},
  });

  handlers.push({
    pattern: /^the agent (\S+) has the handoff state (a pending note to the user)$/,
    run: async (world, _step, _example, [role]) => {
      writeUserNote(world, role);
    },
  });

  handlers.push({
    pattern: /^the agent (\S+) has an in-process handoff for task (\S+)$/,
    run: async (world, _step, _example, [role, task]) => {
      writeInProcessHandoff(world, role, task);
    },
  });

  handlers.push({
    pattern: /^the (\S+) row shows the (\S+) marker$/,
    run: async (world, _step, _example, [role, marker]) => {
      const row = findAgentRow(world, role);
      assert.equal(row.marker, markerForName(marker), `marker for ${role}`);
    },
  });

  handlers.push({
    pattern: /^the detail pane shows the task (\S+)$/,
    run: async (world, _step, _example, [task]) => {
      assert.ok(world.rendered.includes(`Task: ${task}`), `detail pane missing task ${task}`);
    },
  });

  handlers.push({
    pattern: /^the detail pane shows the current state$/,
    run: async (world) => {
      assert.ok(world.rendered.includes("State:"), "detail pane missing current state");
    },
  });

  handlers.push({
    pattern: /^the detail pane shows the handoff timestamps$/,
    run: async (world) => {
      assert.ok(world.rendered.includes("Timestamps:"), "detail pane missing timestamps");
    },
  });

  handlers.push({
    pattern: /^the detail pane shows the recent handoff events$/,
    run: async (world) => {
      assert.ok(world.rendered.includes("Recent events:"), "detail pane missing recent events");
    },
  });

  handlers.push({
    pattern: /^the coder row shows the task name (\S+)$/,
    run: async (world, _step, _example, [task]) => {
      assert.ok(roleRowText(world, "coder").includes(task));
    },
  });

  handlers.push({
    pattern: /^the coder row shows a blank status$/,
    run: async (world) => {
      const row = findAgentRow(world, "coder");
      assert.equal(row.marker, " ");
    },
  });

  handlers.push({
    pattern: /^the selection is on (\S+)$/,
    run: async (world, _step, _example, [role]) => {
      world.app.refreshAgents();
      const index = world.app.agents.findIndex((a) => a.role === role);
      assert.ok(index >= 0, `unknown role ${role}`);
      world.app.selection = index;
      world.app.focus = "agents";
      await captureFrame(world);
    },
  });

  handlers.push({
    pattern: /^the selection moves to (\S+)$/,
    run: async (world, _step, _example, [role]) => {
      const agent = world.app.agents[world.app.selection];
      assert.ok(agent, "no selected agent");
      assert.equal(agent.role, role);
    },
  });

  handlers.push({
    pattern: /^I press (down|up)$/,
    run: async (world, _step, _example, [key]) => {
      await world.app.press(key as "down" | "up");
      await captureFrame(world);
    },
  });

  handlers.push({
    pattern: /^I press enter$/,
    run: async (world) => {
      await world.app.press("enter");
      await captureFrame(world);
    },
  });

  handlers.push({
    pattern: /^I press ctrl\+k$/,
    run: async (world) => {
      await world.app.press("ctrl+k");
      await captureFrame(world);
    },
  });

  handlers.push({
    pattern: /^I press esc$/,
    run: async (world) => {
      await world.app.press("esc");
      await captureFrame(world);
    },
  });

  handlers.push({
    pattern: /^I press tab (\d+) times$/,
    run: async (world, _step, _example, [times]) => {
      for (let i = 0; i < Number(times); i++) await world.app.press("tab");
      await captureFrame(world);
    },
  });

  handlers.push({
    pattern: /^I press (j|k|Home|End|g|G)$/,
    run: async (world, _step, _example, [key]) => {
      const mapping: Record<string, Key> = { j: "j", k: "k", Home: "home", End: "end", g: "g", G: "G" };
      await world.app.press(mapping[key]);
      await captureFrame(world);
    },
  });

  handlers.push({
    pattern: /^I press (left|right)$/,
    run: async (world, _step, _example, [key]) => {
      await world.app.press(key as "left" | "right");
      await captureFrame(world);
    },
  });

  handlers.push({
    pattern: /^I press \?$/,
    run: async (world) => {
      await world.app.press("?");
      await captureFrame(world);
    },
  });

  handlers.push({
    pattern: /^the focus is on (agents|detail|menu)$/,
    run: async (world, step, _example, [panel]) => {
      const focus = panel as "agents" | "detail" | "menu";
      if (step.keyword.trim() === "Then") {
        assert.equal(world.app.focus, focus);
      } else {
        world.app.focus = focus;
        await captureFrame(world);
      }
    },
  });

  handlers.push({
    pattern: /^the menu focus is on (dashboard|specifier|coder|reviewer|architect|logs|costs)$/,
    run: async (world, step, _example, [item]) => {
      const index = menuItemIndex(menuItems(world.app.roles), item);
      if (step.keyword.trim() === "Then") {
        assert.equal(world.app.menuFocus, index, `menu focus should be ${item}`);
      } else {
        world.app.menuFocus = index;
        await captureFrame(world);
      }
    },
  });

  handlers.push({
    pattern: /^the footer shows "([^"]+)"$/,
    run: async (world, _step, _example, [text]) => {
      assert.ok(world.rendered.includes(text), `footer missing ${text}`);
    },
  });

  handlers.push({
    pattern: /^a hint "([^"]+): not implemented" is shown in the footer$/,
    run: async (world, _step, _example, [item]) => {
      assert.ok(world.rendered.includes(`${item}: not implemented`), `hint missing ${item}`);
    },
  });

  handlers.push({
    pattern: /^the help overlay is shown$/,
    run: async (world) => {
      assert.equal(world.app.helpOpen, true);
      await captureFrame(world);
    },
  });

  handlers.push({
    pattern: /^the help overlay is closed$/,
    run: async (world) => {
      assert.equal(world.app.helpOpen, false);
      await captureFrame(world);
    },
  });

  handlers.push({
    pattern: /^the help overlay shows "([^"]+)"$/,
    run: async (world, _step, _example, [key]) => {
      assert.ok(world.helpOverlay.includes(key), `help overlay missing ${key}`);
    },
  });

  handlers.push({
    pattern: /^I press q$/,
    run: async (world) => {
      await world.app.press("quit");
      await captureFrame(world);
    },
  });

  handlers.push({
    pattern: /^the terminal attaches to the tmux session (\S+) on the swarm socket$/,
    run: async (world, _step, _example, [session]) => {
      assert.equal(world.attachCalls.length, 1);
      assert.equal(world.attachCalls[0].session, session);
      assert.equal(world.attachCalls[0].socket, world.socket);
    },
  });

  handlers.push({
    pattern: /^the TUI is attached to the tmux session (\S+)$/,
    run: async (world, _step, _example, [session]) => {
      world.app.refreshAgents();
      const index = world.app.agents.findIndex((a) => a.session === session);
      assert.ok(index >= 0, `no session ${session}`);
      world.app.selection = index;
      world.autoDetach = false;
      world.pendingAttach = world.app.attachSelected();
    },
  });

  handlers.push({
    pattern: /^the tmux client detaches$/,
    run: async (world) => {
      assert.ok(world.pendingAttach, "no pending attach");
      const pendingAttach = world.pendingAttach;
      world.detach();
      await pendingAttach;
      world.pendingAttach = null;
      await captureFrame(world);
    },
  });

  handlers.push({
    pattern: /^the tmux session (\S+) ends with the message "([^"]+)"$/,
    run: async (world, _step, _example, [_session, message]) => {
      assert.ok(world.pendingAttach, "no pending attach");
      const pendingAttach = world.pendingAttach;
      world.endSession(message);
      await pendingAttach;
      world.pendingAttach = null;
      await captureFrame(world);
    },
  });

  handlers.push({
    pattern: /^the tmux client exits with code (\d+) and empty stderr and the (.+)$/,
    run: async (world, _step, _example, [code, condition]) => {
      assert.ok(world.pendingAttach, "no pending attach");
      if (condition === "session no longer exists") world.sessionAlive = false;
      if (condition === "swarm socket is unavailable") world.socketOk = false;
      const pendingAttach = world.pendingAttach;
      world.resolveAttach({ code: Number(code), reason: "" });
      await pendingAttach;
      world.pendingAttach = null;
      await captureFrame(world);
    },
  });

  handlers.push({
    pattern: /^an error message shows "([^"]+)"$/,
    run: async (world, _step, _example, [message]) => {
      assert.ok(world.rendered.includes(message), `frame missing error message ${message}`);
    },
  });

  handlers.push({
    pattern: /^the file (\S+) exists$/,
    run: async (world, _step, _example, [file]) => {
      const expected = path.isAbsolute(file) ? file : path.join(world.root, file);
      assert.ok(existsSync(expected), `expected file ${expected} to exist`);
    },
  });

  handlers.push({
    pattern: /^the log contains a tui_start event$/,
    run: async (world) => {
      assert.ok(logLines(world).some((line) => line.includes("tui_start")), "log missing tui_start event");
    },
  });

  handlers.push({
    pattern: /^the log contains an attach_start event for session (\S+)$/,
    run: async (world, _step, _example, [session]) => {
      assert.ok(
        logLines(world).some((line) => line.includes("attach_start") && line.includes(`session=${session}`)),
        `log missing attach_start for ${session}`,
      );
    },
  });

  handlers.push({
    pattern: /^the log contains an attach_end event for session (\S+) with reason ""$/,
    run: async (world, _step, _example, [session]) => {
      assert.ok(
        logLines(world).some(
          (line) => line.includes("attach_end") && line.includes(`session=${session}`) && line.includes("reason=") && !line.includes('reason="'),
        ),
        `log missing attach_end with empty reason for ${session}`,
      );
    },
  });

  handlers.push({
    pattern: /^the log contains an attach_end event for session (\S+) with reason "([^"]+)"$/,
    run: async (world, _step, _example, [session, message]) => {
      assert.ok(
        logLines(world).some((line) => line.includes("attach_end") && line.includes(`session=${session}`) && line.includes(`reason="${message}"`)),
        `log missing attach_end with reason ${message} for ${session}`,
      );
    },
  });

  handlers.push({
    pattern: /^the log contains an attach_end event for session (\S+) with reason matching "([^"]+)"$/,
    run: async (world, _step, _example, [session, pattern]) => {
      const re = new RegExp(pattern);
      assert.ok(
        attachEndLines(world, session).some((line) => {
          const reason = logFieldValue(line, "reason");
          return reason !== null && re.test(reason);
        }),
        `log missing attach_end with reason matching ${pattern} for ${session}`,
      );
    },
  });

  handlers.push({
    pattern: /^the log contains an attach_end event for session (\S+) with field (\w+)="([^"]+)"$/,
    run: async (world, _step, _example, [session, field, expected]) => {
      assert.ok(
        attachEndLines(world, session).some((line) => logFieldValue(line, field) === expected),
        `log missing attach_end with field ${field}="${expected}" for ${session}`,
      );
    },
  });

  handlers.push({
    pattern: /^the log contains a socket_check event reporting unavailable$/,
    run: async (world) => {
      assert.ok(
        logLines(world).some((line) => line.includes("socket_check") && line.includes("unavailable")),
        "log missing socket_check unavailable event",
      );
    },
  });

  handlers.push({
    pattern: /^the dashboard shows the error "([^"]+)"$/,
    run: async (world, _step, _example, [message]) => {
      assert.ok(world.rendered.includes(message), `dashboard missing error ${message}`);
    },
  });

  handlers.push({
    pattern: /^the error banner remains after the next poll$/,
    run: async (world) => {
      assert.ok(world.app.attachError, "no attach error to keep");
      world.app.poll();
      await captureFrame(world);
      assert.ok(world.rendered.includes(world.app.attachError as string), "error banner lost after poll");
    },
  });

  handlers.push({
    pattern: /^an attach error "([^"]+)" is displayed$/,
    run: async (world, _step, _example, [message]) => {
      world.app.attachError = message;
      await captureFrame(world);
    },
  });

  handlers.push({
    pattern: /^the dashboard does not show the error "([^"]+)"$/,
    run: async (world, _step, _example, [message]) => {
      assert.ok(!world.rendered.includes(message), `dashboard still shows error ${message}`);
    },
  });

  handlers.push({
    pattern: /^the TUI exits$/,
    run: async (world) => {
      assert.ok(world.quitCalls > 0);
    },
  });

  handlers.push({
    pattern: /^the terminal is restored to its previous state$/,
    run: async (world) => {
      assert.ok(world.restoreCalls > 0);
    },
  });

  handlers.push({
    pattern: /^the status poll interval is 1 second$/,
    run: async () => {},
  });

  handlers.push({
    pattern: /^the agent coder is idle$/,
    run: refreshAndCapture,
  });

  handlers.push({
    pattern: /^a handoff for task (\S+) lands in the coder in-process inbox$/,
    run: async (world, _step, _example, [task]) => {
      writeInProcessHandoff(world, "coder", task);
    },
  });

  handlers.push({
    pattern: /^the next status poll renders the coder row with a spinner and the task (\S+)$/,
    run: async (world, _step, _example, [task]) => {
      world.app.poll();
      await captureFrame(world);
      const row = findAgentRow(world, "coder");
      assert.equal(row.marker, markerForName("spinner"));
      assert.ok(roleRowText(world, "coder").includes(task));
    },
  });

  handlers.push({
    pattern: /^the swarm socket does not exist$/,
    run: async (world) => {
      world.socketOk = false;
    },
  });

  handlers.push({
    pattern: /^the swarm socket becomes unreadable$/,
    run: async (world) => {
      world.socketOk = false;
      world.app.poll();
      await captureFrame(world);
    },
  });

  handlers.push({
    pattern: /^an error screen reports that the swarm is unavailable$/,
    run: async (world) => {
      assert.equal(world.app.view, "error");
      assert.ok(world.rendered.includes("Swarm unavailable"));
    },
  });

  handlers.push({
    pattern: /^the TUI does not crash$/,
    run: refreshAndCapture,
  });

  handlers.push({
    pattern: /^the terminal size is (\d+) columns by (\d+) rows$/,
    run: async (world, _step, _example, [cols, rows]) => {
      world.size = { cols: Number(cols), rows: Number(rows) };
      world.app.poll();
      await captureFrame(world);
    },
  });

  handlers.push({
    pattern: /^a terminal-too-small screen shows the current size (\d+)x(\d+) and the required size 80x24$/,
    run: async (world, _step, _example, [cols, rows]) => {
      assert.equal(world.app.view, "too-small");
      assert.ok(world.rendered.includes(`${cols}x${rows}`));
      assert.ok(world.rendered.includes("80x24"));
    },
  });

  handlers.push({
    pattern: /^the terminal is resized to (\d+) columns by (\d+) rows$/,
    run: async (world, _step, _example, [cols, rows]) => {
      world.size = { cols: Number(cols), rows: Number(rows) };
      world.app.poll();
      await captureFrame(world);
    },
  });

  handlers.push({
    pattern: /^the state files for the agent coder are missing or malformed$/,
    run: async (world) => {
      const coder = world.app.roles.find((r) => r.role === "coder");
      assert.ok(coder, "coder role not configured");
      const inbox = path.join(coder.worktreePath, ".swarmforge", "handoffs", "inbox");
      rmSync(inbox, { recursive: true, force: true });
    },
  });

  handlers.push({
    pattern: /^a project directory without SwarmForge installed$/,
    run: async () => {},
  });

  handlers.push({
    pattern: /^the swarm-local TUI bundle exists at tui\/dist\/swarm-tui\.js$/,
    run: async (world) => {
      writeSwarmLocalBundle(world, markerWritingBundle(world));
    },
  });

  handlers.push({
    pattern: /^the swarm-local TUI bundle does not exist$/,
    run: async (world) => {
      removeSwarmLocalBundle(world);
    },
  });

  handlers.push({
    pattern: /^SwarmForge is initialized in the project directory$/,
    run: async (world) => {
      runSwarmInitInstall(world);
    },
  });

  handlers.push({
    pattern: /^I run swarm-init in the project directory$/,
    run: async (world) => {
      runSwarmInitInstall(world);
    },
  });

  handlers.push({
    pattern: /^I run \.\/swarm tui$/,
    run: async (world) => {
      await runInstalledTui(world);
    },
  });

  handlers.push({
    pattern: /^the file \.swarmforge\/tui\/swarm-tui\.js exists in the project directory$/,
    run: async (world) => {
      assert.ok(existsSync(installedBundlePath(world)), "installed TUI bundle missing");
    },
  });

  handlers.push({
    pattern: /^the installed TUI bundle is executed$/,
    run: async (world) => {
      assert.equal(world.launchExitCode, 0, "launcher should exit 0");
      assert.ok(existsSync(launchMarkerPath(world)), "installed bundle was not executed");
    },
  });

  handlers.push({
    pattern: /^swarm-init fails$/,
    run: async (world) => {
      assert.ok(world.installOutcome, "expected an install outcome");
      assert.notEqual(world.installOutcome?.status, "installed");
    },
  });

  handlers.push({
    pattern: /^the error reports that the TUI bundle is missing$/,
    run: async (world) => {
      assert.equal(world.installOutcome?.status, "bundle_missing");
    },
  });

  handlers.push({
    pattern: /^a TUI bundle already exists at \.swarmforge\/tui\/swarm-tui\.js$/,
    run: async (world) => {
      createInstalledBundle(world, "pre-existing-bundle-content");
    },
  });

  handlers.push({
    pattern: /^the existing TUI bundle remains unchanged$/,
    run: async (world) => {
      const target = installedBundlePath(world);
      assert.ok(existsSync(target), "installed TUI bundle missing");
      assert.equal(readFileSync(target, "utf8"), "pre-existing-bundle-content");
    },
  });

  return handlers;
}

export function makeWorld(): World {
  return createWorld();
}

export function disposeWorld(world: World): void {
  cleanupWorld(world);
}
