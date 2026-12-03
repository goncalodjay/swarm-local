import { spawn } from "node:child_process";
import { startObservation } from "@langfuse/tracing";
import { child } from "./logger.ts";
import { isTracingConfigured } from "./instrumentation.ts";

const log = child("herdr");

export type HerdrStatus = "working" | "idle" | "blocked" | "done" | "unknown";

export interface HerdrAgent {
  agent: string;
  cwd: string;
  agent_status: HerdrStatus;
  terminal_title: string | null;
  terminal_title_stripped: string | null;
  pane_id: string;
  tab_id: string;
  workspace_id: string;
}

interface HerdrListResponse {
  result?: { agents?: HerdrAgent[] };
}

// `herdr agent list` reads every pane: on a loaded 8GB laptop it can take
// well over a second, and a timeout used to look like "no agents at all".
const DEFAULT_TIMEOUT_MS = 2500;

/** The agents herdr sees, or null when the query failed (timeout, no server,
 * bad output): a failure must not read as "every agent is idle". */
async function queryHerdrAgentsInternal(session: string, timeoutMs: number): Promise<HerdrAgent[] | null> {
  return new Promise((resolve) => {
    let proc: ReturnType<typeof spawn>;
    try {
      proc = spawn("herdr", ["--session", session, "agent", "list"], { stdio: ["ignore", "pipe", "pipe"] });
    } catch (err) {
      log.warn({ event: "herdr_spawn_failed", err: errMessage(err) }, "cannot spawn herdr");
      resolve(null);
      return;
    }
    let stdout = "";
    let settled = false;
    const finish = (agents: HerdrAgent[] | null): void => {
      if (settled) return;
      settled = true;
      resolve(agents);
    };
    const timer = setTimeout(() => {
      try { proc.kill(); } catch { /* swallow */ }
      log.warn({ event: "herdr_query_timeout", timeoutMs }, "herdr query timeout");
      finish(null);
    }, timeoutMs);
    proc.stdout.on("data", (chunk: Buffer) => {
      stdout += chunk.toString("utf8");
    });
    proc.stderr.on("data", (chunk: Buffer) => {
      log.debug({ event: "herdr_stderr", chunk: chunk.toString("utf8").slice(0, 200) }, "herdr stderr");
    });
    proc.on("error", (err) => {
      clearTimeout(timer);
      log.warn({ event: "herdr_spawn_error", err: errMessage(err) }, "herdr spawn error");
      finish(null);
    });
    proc.on("exit", (code) => {
      clearTimeout(timer);
      if (code !== 0) {
        log.debug({ event: "herdr_exit_nonzero", code }, "herdr exited non-zero");
        return finish(null);
      }
      try {
        const parsed = JSON.parse(stdout) as HerdrListResponse;
        const agents = parsed.result?.agents ?? [];
        log.debug({ event: "herdr_query_ok", count: agents.length }, "herdr query ok");
        finish(agents);
      } catch (err) {
        log.warn({ event: "herdr_parse_failed", err: errMessage(err) }, "cannot parse herdr json");
        finish(null);
      }
    });
  });
}

export async function queryHerdrAgents(session: string, timeoutMs = DEFAULT_TIMEOUT_MS): Promise<HerdrAgent[] | null> {
  if (!isTracingConfigured()) {
    return queryHerdrAgentsInternal(session, timeoutMs);
  }
  const span = startObservation(
    "herdr.query_agents",
    { input: { herdr_session: session, timeout_ms: timeoutMs } },
    { asType: "tool" },
  );
  try {
    const agents = await queryHerdrAgentsInternal(session, timeoutMs);
    span.update({ output: agents ? { count: agents.length, statuses: agents.map(a => a.agent_status) } : { failed: true } });
    return agents;
  } catch (err) {
    span.update({ output: { error: errMessage(err) }, level: "ERROR" });
    throw err;
  } finally {
    span.end();
  }
}

export function findAgentForCwd(agents: HerdrAgent[], cwd: string): HerdrAgent | null {
  return agents.find((a) => a.cwd === cwd) ?? null;
}

/**
 * The agent running in a role's pane. The pane is the role's identity: two
 * roles can share a folder (both on master) and a role's folder can be off
 * (a broken worktree), so the folder is only a fallback for a role whose
 * pane id is unknown.
 */
export function findAgentForRole(
  agents: HerdrAgent[],
  role: { paneId: string; worktreePath: string },
): HerdrAgent | null {
  if (role.paneId) return agents.find((a) => a.pane_id === role.paneId) ?? null;
  return findAgentForCwd(agents, role.worktreePath);
}

export function mapHerdrStatusToTui(status: HerdrStatus): "working" | "needs-human" | "finished-idle" | "idle" {
  switch (status) {
    case "working": return "working";
    case "blocked": return "needs-human";
    case "done": return "finished-idle";
    case "idle":
    case "unknown":
    default:
      return "idle";
  }
}

function errMessage(err: unknown): string {
  return err instanceof Error ? err.message : String(err);
}

