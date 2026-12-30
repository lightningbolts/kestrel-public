// Bulk input: "HB 1234, SB 5678, ESSB 5001" to bill keys (spec section 6, AGENTS.md rule 6).
// Washington prefixes (S, E, 2S, ESSB, E2SHB, ...) are version labels, not part of the key, so
// ESSB 5001 and SB 5001 are the same bill.

export type BillRef = { input: string; billType: string; baseNumber: number };

// Bill types, longest first so "HJRES" wins over "HJR". Washington's version prefixes (E, S, 2S,
// E2S...) come before the type and are not part of the key (rule 6); resolve.ts drops them.
export const BILL_PREFIXES = [
  "HCONRES", "SCONRES", "HJRES", "SJRES", "HRES", "SRES", "HCR", "SCR", "ACR", "HJR", "SJR", "AJR",
  "HJM", "SJM", "SGA", "HB", "SB", "AB", "LB", "HR", "SR", "HM", "SM", "HF", "SF", "S",
];

const WA_TYPES = "HB|SB|HJM|SJM|HJR|SJR|HCR|SCR|HR|SR|HI|SI|SGA";
const WA = new RegExp(`^(?:[2-9]?E)?(?:[2-9]?S)?(${WA_TYPES})(\\d{1,5})$`);
const GENERIC = /^([A-Z]+)(\d{1,5})$/;

/** Split pasted text on commas, semicolons, and new lines. */
export function splitIdentifiers(text: string): string[] {
  return text
    .split(/[,;\n]+/)
    .map((s) => s.trim())
    .filter(Boolean);
}

/** One identifier to a bill key, or null when it does not look like a bill number. */
export function parseIdentifier(input: string, abbr: string): BillRef | null {
  const compact = input.toUpperCase().replace(/[\s.]/g, "");
  const match = (abbr === "wa" ? WA : GENERIC).exec(compact);
  if (!match) return null;
  const [, billType, digits] = match;
  const baseNumber = Number(digits);
  if (!billType || !Number.isInteger(baseNumber) || baseNumber <= 0) return null;
  return { input, billType, baseNumber };
}
