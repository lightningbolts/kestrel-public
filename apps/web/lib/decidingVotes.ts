// Which floor votes decide a bill (K-1031, decision 0902). A bill's newest floor roll call can be an
// amendment or a procedural motion, and it belongs to one chamber, so it never stands for the bill.

/** Passage, concurrence in the other chamber's changes, and a veto override. */
export const DECIDING_KINDS: readonly string[] = ["passage", "concurrence", "override"];

export const isDeciding = (motionKind: string): boolean => DECIDING_KINDS.includes(motionKind);
