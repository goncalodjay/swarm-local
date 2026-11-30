import type { AgentState, HerdrStatus, HandoffSnapshot, Lifecycle, Marker, Role, Status } from "./types.ts";
import { mapHerdrStatusToTui } from "./herdr.ts";

/** herdr states in which an agent sits at its prompt doing nothing. */
const AT_PROMPT = new Set<HerdrStatus>(["idle", "done"]);

/**
 * `humanFacing` marks the role that talks to the human (the first one, the
 * specifier). When its agent is running and herdr sees it at its prompt with
 * no task in progress, it is waiting for the human's reply. Other roles never
 * wait on the human that way: an idle one is simply parked shortly after.
 */
export function computeStatus(
  snapshot: HandoffSnapshot,
  herdr: HerdrStatus | null,
  lifecycle: Lifecycle | null = null,
  humanFacing = false,
): Status {
  if (herdr === "working") return "working";
  if (herdr === "blocked") return "needs-human";
  if (lifecycle === "starting") return "working";
  if (herdr === "done" && snapshot.completed.length > 0) return "finished-idle";
  if (snapshot.inProcess.length > 0) return "working";
  if (snapshot.pendingUserNote) return "needs-human";
  if (humanFacing && lifecycle !== "parked" && lifecycle !== "failed" && herdr !== null && AT_PROMPT.has(herdr)) {
    return "awaiting-reply";
  }
  if (snapshot.completed.length > 0) return "finished-idle";
  return "idle";
}

export function statusToMarker(status: Status): Marker {
  switch (status) {
    case "working":
      return "spinner";
    case "needs-human":
    case "awaiting-reply":
      return "waiting";
    case "finished-idle":
      return "dot";
    default:
      return "blank";
  }
}

/** True for markers drawn as an animation, so the UI keeps redrawing. */
export function isAnimatedMarker(marker: Marker): boolean {
  return marker === "spinner" || marker === "waiting";
}

export function currentTask(snapshot: HandoffSnapshot): string | null {
  return snapshot.inProcess[0]?.task ?? null;
}

export function agentState(
  role: Role,
  snapshot: HandoffSnapshot,
  herdr: HerdrStatus | null = null,
  terminalTitle: string | null = null,
  lifecycle: Lifecycle | null = null,
  humanFacing = false,
): AgentState {
  const status = computeStatus(snapshot, herdr, lifecycle, humanFacing);
  return {
    role: role.role,
    displayName: role.displayName,
    session: role.session,
    workspaceId: role.workspaceId,
    paneId: role.paneId,
    status,
    marker: statusToMarker(status),
    task: currentTask(snapshot),
    handoffs: snapshot,
    herdrStatus: herdr,
    terminalTitle,
    lifecycle,
  };
}

export function lifecycleLabel(lifecycle: Lifecycle): string {
  switch (lifecycle) {
    case "running":
      return "running";
    case "starting":
      return "starting";
    case "parked":
      return "parked";
    default:
      return "failed";
  }
}

export function mapHerdrStatus(herdr: HerdrStatus | null): Status | null {
  return herdr ? mapHerdrStatusToTui(herdr) : null;
}
