// Bill stages (core.bills.stage). The first eight are the pips on the stage bar, in order.
export const PIP_STAGES = [
  "introduced",
  "in_committee",
  "passed_committee",
  "passed_origin",
  "in_second_chamber",
  "passed_both",
  "to_executive",
  "enacted",
] as const;

export const END_STAGES = ["vetoed", "dead"] as const;

export type Stage = (typeof PIP_STAGES)[number] | (typeof END_STAGES)[number];

export const STAGE_LABELS: Record<Stage, string> = {
  introduced: "Introduced",
  in_committee: "In committee",
  passed_committee: "Passed committee",
  passed_origin: "Passed origin chamber",
  in_second_chamber: "In second chamber",
  passed_both: "Passed both chambers",
  to_executive: "To the governor",
  enacted: "Enacted",
  vetoed: "Vetoed",
  dead: "Dead",
};

/** True for a stored stage code the labels know. */
export function isStage(s: string | null | undefined): s is Stage {
  return typeof s === "string" && Object.hasOwn(STAGE_LABELS, s);
}

/**
 * A stage's label in one legislature. Congress sends bills to the President and D.C. to the
 * Mayor. In a one-chamber legislature (`sole`, its one chamber's name) passage there is final
 * (the normalizer stores it as passed_both), so that stage reads "Passed the Council" and never
 * "both chambers" (decision 0406). A simple resolution's own chamber's passage is adoption, so
 * its passed_origin step reads "Adopted" (K-603, decision 0631).
 */
export function stageLabel(stage: Stage, abbr?: string, sole?: string | null, simpleResolution = false): string {
  if (simpleResolution && stage === "passed_origin") return "Adopted";
  if (stage === "to_executive" && abbr === "us") return "To the President";
  if (stage === "to_executive" && abbr === "dc") return "To the Mayor";
  if (stage === "passed_both" && sole) return `Passed the ${sole}`;
  return STAGE_LABELS[stage];
}

/** Stages a one-chamber legislature never stores: a bill there has no second chamber to reach. */
export const TWO_CHAMBER_STAGES: readonly Stage[] = ["passed_origin", "in_second_chamber"];

/** A simple (one-chamber) resolution's whole path: introduced, then adopted (K-603). */
export const RESOLUTION_STAGES: readonly Stage[] = ["introduced", "passed_origin"];

/**
 * True for a simple resolution, which is final once its own chamber adopts it. The Open Civic Data
 * classifications in `core.bills.classification` are "resolution" for one chamber's own measure;
 * joint and concurrent resolutions carry their own values and keep the full bill path.
 */
export function isSimpleResolution(classification: readonly string[] | null | undefined): boolean {
  if (!classification) return false;
  const has = (value: string) => classification.includes(value);
  return (has("resolution") || has("simple resolution")) && !has("joint resolution") && !has("concurrent resolution");
}

/** True once a simple resolution has been adopted, or a final stage was stored for it. */
export function isAdoptedResolution(stage: string | null | undefined): boolean {
  return stage === "passed_origin" || stage === "passed_both" || stage === "enacted";
}

/** The stage list for a legislature: without the two-chamber stages when it has one chamber. */
export function stagesFor(sole: string | null | undefined, simpleResolution = false): readonly Stage[] {
  if (simpleResolution) return RESOLUTION_STAGES;
  return sole ? PIP_STAGES.filter((s) => !TWO_CHAMBER_STAGES.includes(s)) : PIP_STAGES;
}

/**
 * The name of a legislature's only chamber ("Council", "Legislature"), or null when it has two.
 * Joint committees are not a chamber.
 */
export function soleChamber(chambers: readonly { kind: string; name: string }[]): string | null {
  const legislative = chambers.filter((c) => c.kind !== "joint");
  return legislative.length === 1 ? legislative[0]!.name : null;
}

/**
 * Pips filled for a stage. A vetoed bill reached the executive. A dead bill fills up to the
 * stage it died in, when the stage history says so (`lastLive`), and none otherwise.
 */
export function pipsFilled(stage: Stage, lastLive?: Stage | null, simpleResolution = false): number {
  let filled: number;
  if (stage === "vetoed") filled = PIP_STAGES.indexOf("to_executive") + 1;
  else if (stage === "dead") {
    filled =
      lastLive && lastLive !== "dead" && lastLive !== "vetoed"
        ? PIP_STAGES.indexOf(lastLive) + 1
        : 0;
  } else filled = PIP_STAGES.indexOf(stage) + 1;
  // A simple resolution has two steps: adopted once its own chamber passed it, and one before
  // that for every stage short of passage (K-603).
  if (!simpleResolution) return filled;
  return filled > PIP_STAGES.indexOf("passed_origin") ? RESOLUTION_STAGES.length : filled > 0 ? 1 : 0;
}

/** A bill that can no longer move: enacted, vetoed, or dead. */
export const FINAL_STAGES: readonly string[] = ["enacted", "vetoed", "dead"];

export function isFinal(stage: string | null | undefined): boolean {
  return stage != null && FINAL_STAGES.includes(stage);
}
