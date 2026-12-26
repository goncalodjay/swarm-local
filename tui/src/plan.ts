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
