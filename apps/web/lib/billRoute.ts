// The shape check for a bill address, /bills/<state>/<session>/<bill> (decision 0396). Every bill
// route runs it before any read, so a made-up address is a 404 that costs no database call.
/**
 * A session identifier as the sources write it: "2025-2026", "119", "2025", "2023S1", or one with
 * words ("2024 Special Session 1"). Letters, digits, spaces, and . _ ( ) ' - %, at most 80 long; the
 * % lets a space arrive still escaped.
 */
const SESSION = /^[\p{L}\p{N}][\p{L}\p{N} ._()'%-]{0,79}$/u;
/** "hb-1234", "abx1-2": the bill type (letters, then any digits of a special session), a hyphen, the base number (parseBillSlug, rule 6; Illinois numbers run to 7 digits). */
const BILL = /^[a-z][a-z0-9]{0,19}-\d{1,9}$/i;

/**
 * A legislature's two-letter abbreviation, as core.jurisdictions.abbr stores it ("wa", "us"). The
 * shape, not the list in STATE_NAMES: the table is the list, and billIdByKey checks the same shape.
 */
const STATE = /^[a-z]{2}$/i;

/**
 * The session as the address names it, with its escaping undone. A session with spaces
 * ("20252026 Special Session 1", California) reaches the page still escaped
 * ("20252026%20Special%20Session%201"), and the bill lookup matches the stored identifier exactly,
 * so without this every such bill was a 404 (K-329). A malformed escape stays as it came.
 */
export function sessionParam(raw: string): string {
  if (!raw.includes("%")) return raw;
  try {
    return decodeURIComponent(raw);
  } catch {
    return raw;
  }
}

/** True when the state, session, and bill have the stored shapes. */
export function isBillRoute(state: string, session: string, id: string): boolean {
  return STATE.test(state) && SESSION.test(session) && BILL.test(id);
}
