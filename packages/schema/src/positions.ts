// Graded positions on a bill (decision 0141, K-88; decision 0143). One module holds the scale and
// every rule that reads it, so the editor, the marks, K-62's conflict check, the K-79 and K-80
// bot commands, and the official comment flow cannot drift apart. The Python alert and report
// text reads the same list from services/ingest/src/kestrel_ingest/positions.py, and a test on
// each side checks its list against the CHECK constraint on app.positions in schema.sql.

/** The fixed scale, strongest support first. Workspaces may not rename the steps. */
export const GRADES = [
  "strong_support",
  "support",
  "support_if_amended",
  "neutral",
  "concerns",
  "oppose_unless_amended",
  "oppose",
  "strong_oppose",
  "monitor",
] as const;
export type Grade = (typeof GRADES)[number];

/** The two conditional grades, which carry a condition in words and an optional draft link. */
export const CONDITIONAL_GRADES = ["support_if_amended", "oppose_unless_amended"] as const;

/** The grade a missing position reads as: an item on a list with no position set is watched. */
export const DEFAULT_GRADE: Grade = "monitor";

export const GRADE_LABELS: Record<Grade, string> = {
  strong_support: "Strong support",
  support: "Support",
  support_if_amended: "Support if amended",
  neutral: "Neutral",
  concerns: "Concerns",
  oppose_unless_amended: "Oppose unless amended",
  oppose: "Oppose",
  strong_oppose: "Strong oppose",
  monitor: "Monitor",
};

/** One line of help per grade, for the editor's menu. */
export const GRADE_HELP: Record<Grade, string> = {
  strong_support: "A priority: the workspace works to pass it",
  support: "The workspace backs this bill",
  support_if_amended: "Backs it once the text changes",
  neutral: "Takes no side",
  concerns: "Has concerns, but takes no side",
  oppose_unless_amended: "Works against it unless the text changes",
  oppose: "The workspace works against this bill",
  strong_oppose: "A priority: the workspace works to stop it",
  monitor: "Watch it, no position yet",
};

export function isGrade(value: unknown): value is Grade {
  return typeof value === "string" && (GRADES as readonly string[]).includes(value);
}

export function isConditional(grade: Grade): boolean {
  return (CONDITIONAL_GRADES as readonly string[]).includes(grade);
}

/** A stored value from before K-88 as a grade: `amend` became support if amended (0141). */
export function fromLegacy(value: string): Grade | null {
  if (value === "amend") return "support_if_amended";
  return isGrade(value) ? value : null;
}

export function gradeLabel(value: string): string {
  const grade = fromLegacy(value);
  return grade ? GRADE_LABELS[grade] : value;
}

/** The label in running text, as in the toast "Position set to support if amended". */
export function gradePhrase(value: string): string {
  return gradeLabel(value).toLowerCase();
}

/** Which side a grade is on. Neutral, concerns, and monitor take no side. */
export function sideOf(grade: Grade): "support" | "oppose" | null {
  switch (grade) {
    case "strong_support":
    case "support":
    case "support_if_amended":
      return "support";
    case "oppose_unless_amended":
    case "oppose":
    case "strong_oppose":
      return "oppose";
    default:
      return null;
  }
}

/**
 * The K-62 conflict rule (decision 0141, item 5): any support grade, including support if
 * amended, against any oppose grade, including oppose unless amended. Neutral, concerns, and
 * monitor never conflict. K-62 applies it to two clients' positions on the same or a linked bill.
 */
export function isConflict(a: Grade, b: Grade): boolean {
  const x = sideOf(a);
  const y = sideOf(b);
  return x !== null && y !== null && x !== y;
}

/** How dark a mark is: 3 for the strong grades, 1 for the conditional ones, 0 for no side. */
export function shadeOf(grade: Grade): 0 | 1 | 2 | 3 {
  if (grade === "strong_support" || grade === "strong_oppose") return 3;
  if (grade === "support" || grade === "oppose") return 2;
  if (isConditional(grade)) return 1;
  return 0;
}

// The words a reply may use for each grade, besides its label. Every key is already normalized
// (lower case, single spaces, no punctuation).
const ALIASES: Record<string, Grade> = {
  "strongly support": "strong_support",
  "support strongly": "strong_support",
  "support with amendments": "support_if_amended",
  "support with amendment": "support_if_amended",
  amend: "support_if_amended",
  concern: "concerns",
  "oppose without amendments": "oppose_unless_amended",
  "oppose without amendment": "oppose_unless_amended",
  "oppose unless amendment": "oppose_unless_amended",
  "strongly oppose": "strong_oppose",
  "oppose strongly": "strong_oppose",
  watch: "monitor",
  watching: "monitor",
};

function normalize(words: string): string {
  return words
    .toLowerCase()
    .replace(/[_-]+/g, " ")
    .replace(/[^a-z ]+/g, " ")
    .replace(/\s+/g, " ")
    .trim();
}

/** A grade from free words ("support if amended", "Strongly oppose", "oppose-unless-amended"). */
export function gradeFromWords(words: string): Grade | null {
  const w = normalize(words);
  if (!w) return null;
  for (const g of GRADES) if (normalize(GRADE_LABELS[g]) === w || normalize(g) === w) return g;
  return ALIASES[w] ?? null;
}

export type PositionCommand = { grade: Grade; client: string | null; reason: string | null };

/**
 * The bot command grammar for K-79 and K-80 (decision 0143). One line of a reply:
 *
 *   Position: <grade> [for <client>] [because <reason> | - <reason> | ; <reason>]
 *
 * "Position" may also be written "Pos" or "Stance"; the colon is optional; case does not matter.
 * Returns null for a line that is not a position command or names no grade on the scale, so the
 * bot can answer "could not read this" instead of guessing.
 */
export function parsePositionCommand(line: string): PositionCommand | null {
  const m = /^\s*(?:position|pos|stance)\s*:?\s+(.+?)\s*$/i.exec(line);
  if (!m) return null;
  let rest = m[1]!;
  let reason: string | null = null;
  const why = /\s*(?:\bbecause\b|\s-\s|;)\s*(.*)$/i.exec(rest);
  if (why) {
    reason = why[1]!.trim() || null;
    rest = rest.slice(0, why.index);
  }
  let client: string | null = null;
  const forClient = /\s+for\s+(.+)$/i.exec(rest);
  if (forClient) {
    client = forClient[1]!.trim() || null;
    rest = rest.slice(0, forClient.index);
  }
  const grade = gradeFromWords(rest);
  return grade ? { grade, client, reason } : null;
}

/** A command's echo in a bot reply, as in decision 0141: "Position: support if amended". */
export function commandText(cmd: Pick<PositionCommand, "grade" | "client">): string {
  return `Position: ${gradePhrase(cmd.grade)}${cmd.client ? ` for ${cmd.client}` : ""}`;
}

/** The stances the official comment flow offers (design spec section 9, "Have your say"). */
export type CommentStance = "support" | "oppose" | "other";

/**
 * The stance the official comment flow preselects for a position (decision 0141, item 6): the
 * support grades preselect support, the oppose grades oppose, neutral and concerns Other.
 * Monitor, or no position, preselects nothing.
 */
export function commentStance(grade: Grade | null): CommentStance | null {
  if (grade === null || grade === "monitor") return null;
  return sideOf(grade) ?? "other";
}
