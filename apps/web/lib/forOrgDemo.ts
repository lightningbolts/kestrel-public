// The hands-on demo on /for-organizations (K-940, decision 0841): a visitor sets a position on a real
// public bill and sees the alert and the client line a workspace would write from it. Pure. The bill
// is read from `core` by the page (rule 10: no mock data); nothing here is saved anywhere.
import { GRADES, GRADE_LABELS, type Grade } from "@kestrel/schema/positions";

export type DemoBill = {
  identifier: string;
  title: string;
  /** The legislature's name, such as Washington. */
  place: string;
  /** The stage as the site says it, such as "Passed the House". */
  status: string;
  /** The newest action's text, and its date as the page prints dates. */
  lastAction: string;
  lastActionOn: string;
  /** When Kestrel last read the bill, as the page prints it. */
  asOf: string;
  /** The bill's public page. */
  href: string;
};

export const DEMO_GRADES: readonly Grade[] = GRADES;
export const DEMO_DEFAULT: Grade = "support";

/** What the client line says of the position, in the voice of a firm writing to its client. */
const CLIENT_STANCE: Record<Grade, string> = {
  strong_support: "supports this bill and is working to pass it",
  support: "supports this bill",
  support_if_amended: "supports this bill if it is amended",
  neutral: "takes no position on this bill",
  concerns: "has concerns about this bill and has taken no side",
  oppose_unless_amended: "opposes this bill unless it is amended",
  oppose: "opposes this bill",
  strong_oppose: "opposes this bill and is working to stop it",
  monitor: "is being kept informed of this bill, with no position yet",
};

const sentence = (s: string) => (/[.!?]$/.test(s.trim()) ? s.trim() : `${s.trim()}.`);

/** A stage inside a sentence: "Passed the House" reads "passed the House". */
const inline = (s: string) => s.charAt(0).toLowerCase() + s.slice(1);

/** The email alert a member would get when the bill moves, and the line to send a client. */
export function demoLines(bill: DemoBill, grade: Grade): { alert: string; client: string } {
  return {
    alert: `${bill.identifier} moved: ${sentence(bill.lastAction)} Status is now ${inline(bill.status)}. Your position: ${GRADE_LABELS[grade]}.`,
    client: `${bill.identifier}, ${bill.title}. Our client ${CLIENT_STANCE[grade]}. Currently ${inline(bill.status)}; ${bill.lastAction.trim().replace(/\.$/, "")} (${bill.lastActionOn}).`,
  };
}
