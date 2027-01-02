/**
 * The feature group being built, read from `.swarmforge/plan/plan.json`.
 * A feature without a `group` is a group of one; plans that use no groups show
 * nothing.
 */

export interface GroupView {
  name: string;
  merged: number;
  members: { id: string; status: string }[];
}

export type PlanDocument =
  | { kind: "general"; path: string }
  | { kind: "slice"; path: string; sliceId: string };

export interface PlanSlice {
  id: string;
  title: string;
  status: string;
  lane: number | null;
  prRecorded: boolean;
  prClosed: boolean;
  document: PlanDocument | null;
}

export interface PlanView {
  id: string;
  title: string;
  status: string;
  general: PlanDocument;
  slices: PlanSlice[];
}

/** The active plan and the generated Markdown belonging to each slice. */
export function currentPlan(text: string, featureFiles: string[]): PlanView | null {
  let raw: Record<string, unknown>;
  try {
    raw = JSON.parse(text) as Record<string, unknown>;
  } catch {
    return null;
  }
  if (!raw || typeof raw !== "object" || typeof raw.id !== "string") return null;
  const features = Array.isArray(raw.features) ? raw.features : [];
  const width = Math.max(2, String(features.length).length);
  const slices: PlanSlice[] = [];
  for (const [index, value] of features.entries()) {
    if (!value || typeof value !== "object") continue;
    const feature = value as Record<string, unknown>;
    if (typeof feature.id !== "string") continue;
    const id = feature.id;
    const prefix = String(index + 1).padStart(width, "0");
    const file = featureFiles.find((name) => name === `${prefix}-${id}.md` || name === `${id}.md`);
    slices.push({
      id,
      title: typeof feature.title === "string" ? feature.title : id,
      status: typeof feature.status === "string" ? feature.status : "?",
      lane: typeof feature.lane === "number" && Number.isInteger(feature.lane) && feature.lane > 0 ? feature.lane : null,
      prRecorded: typeof feature.pr_url === "string" && feature.pr_url !== "",
      prClosed: typeof feature.pr_closed_at === "string" && feature.pr_closed_at !== "",
      document: file ? { kind: "slice", path: `features/${file}`, sliceId: id } : null,
    });
  }
  return {
    id: raw.id,
    title: typeof raw.title === "string" ? raw.title : raw.id,
    status: typeof raw.status === "string" ? raw.status : "?",
    general: { kind: "general", path: typeof raw.general_file === "string" ? raw.general_file : "general.md" },
    slices,
  };
}

/** Numbered lane suffix, or null for the existing unnumbered teams. */
export function roleLane(role: string): number | null {
  const match = /^(?:coder|reviewer)-([1-9]\d*)$/.exec(role);
  return match ? Number(match[1]) : null;
}

export function currentLaneSlice(plan: PlanView | null, lane: number): PlanSlice | null {
  return plan?.slices.find((slice) => slice.lane === lane && (
    slice.status === "coding" || slice.status === "review" ||
    (slice.status === "awaiting_merge" && !slice.prRecorded)
  )) ?? null;
}

/** The group in progress (else the first unfinished one), or null. */
export function currentGroup(text: string): GroupView | null {
  let features: unknown;
  try {
    features = (JSON.parse(text) as { features?: unknown } | null)?.features;
  } catch {
    return null;
  }
  if (!Array.isArray(features)) return null;
  const units: { group: string; members: GroupView["members"] }[] = [];
  for (const raw of features as Record<string, unknown>[]) {
    if (!raw || typeof raw.id !== "string") continue;
    const group = typeof raw.group === "string" ? raw.group : "";
    const member = { id: raw.id, status: typeof raw.status === "string" ? raw.status : "?" };
    const last = units[units.length - 1];
    if (group && last?.group === group) last.members.push(member);
    else units.push({ group, members: [member] });
  }
  if (!units.some((u) => u.group)) return null;
  const unit =
    units.find((u) => u.members.some((m) => m.status !== "pending" && m.status !== "merged")) ??
    units.find((u) => u.members.some((m) => m.status !== "merged"));
  if (!unit) return null;
  return {
    name: unit.group || unit.members[0].id,
    merged: unit.members.filter((m) => m.status === "merged").length,
    members: unit.members,
  };
}
