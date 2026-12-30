// A floor roll call's words in a list (K-596, K-1031, decision 0768): its result, and the label of a
// nomination vote with no record. Shared by one legislature's list and every legislature's (K-1044).
import type { FloorVoteRow } from "@/lib/data/public";
import { NOMINATION_MOTION } from "@/lib/data/floorVotes";
import { shownTally } from "@/lib/votes";

/**
 * A row's result as words: Passed, Adopted, Failed, or Not adopted for a bill; for an appointment
 * confirmation, which has no stored passage result, Confirmed or Not confirmed from its counts
 * (K-596, decision 0624).
 */
export function resultWords(v: FloorVoteRow): { text: string; ok: boolean } | null {
  // A vote to confirm, on an appointment or nomination record or on a nomination with no record,
  // says Confirmed; a cloture or procedural vote on one keeps its own words (decision 0768).
  const confirmation =
    (v.appointment || isNomination(v)) && !["cloture", "procedural", "amendment"].includes(v.motionKind);
  if (v.result && confirmation) {
    return v.result === "pass" ? { text: "Confirmed", ok: true } : { text: "Not confirmed", ok: false };
  }
  if (v.result) {
    const amendment = v.motionKind === "amendment";
    return v.result === "pass"
      ? { text: amendment ? "Adopted" : "Passed", ok: true }
      : { text: amendment ? "Not adopted" : "Failed", ok: false };
  }
  if (!confirmation) return null;
  const count = shownTally(v);
  // Level votes with no stored result say nothing: a presiding officer's tie-break is not in the count
  // (K-1031).
  if (count.aye === count.nay) return null;
  return count.aye > count.nay ? { text: "Confirmed", ok: true } : { text: "Not confirmed", ok: false };
}

/** A Congress nomination vote, which has no record behind it (decision 0768). */
export function isNomination(v: FloorVoteRow): boolean {
  return !v.billPath && NOMINATION_MOTION.test(v.motion);
}

/** The nomination a vote with no record is on, from its motion: "PN1078", or none. */
export function nominationNumber(motion: string): string | null {
  return motion.match(/\bPN ?\d+(?:-\d+)?/i)?.[0] ?? null;
}
