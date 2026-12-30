// The rows of a long list that fold on a phone (K-931, decision 0832). A list marks each row past
// its first ones with data-later; components/PhoneRows.tsx hides them on a phone until asked.

/** Rows a long list shows on a phone before "Show all". */
export const PHONE_ROWS = 10;
/** The workspace dashboard stacks a dozen lists on one page, so each shows fewer. */
export const DASHBOARD_ROWS = 3;

/** The attribute for the row at `index` (from 0): set on every row past the first `show`. */
export function later(index: number, show: number = PHONE_ROWS): { "data-later"?: "" } {
  return index >= show ? { "data-later": "" } : {};
}
