// Which version and vote the bill page opens on. The page and its shared entry (bundle.ts) must pick
// the same ones, or the entry holds a read the page never asks for.

import { isDeciding } from "@/lib/decidingVotes";

export function newestWithText<T extends { hasText: boolean }>(versions: readonly T[]): T | null {
  return versions.findLast((v) => v.hasText) ?? null;
}

/**
 * The floor roll call whose seats the page draws: the newest on passage, concurrence, or an override,
 * or the newest of any kind on a bill with none (K-1031, decision 0902). `votes` is newest first.
 */
export function latestFloorRollCall<T extends { recordKind: string; committeeName: string | null; motionKind: string }>(votes: readonly T[]): T | null {
  const floor = votes.filter((v) => v.recordKind === "roll_call" && !v.committeeName);
  return floor.find((v) => isDeciding(v.motionKind)) ?? floor[0] ?? null;
}
