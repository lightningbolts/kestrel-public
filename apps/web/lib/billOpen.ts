// How a click on a bill opens it (K-164, decision 0222): the full page, or the preview in the side
// panel. Kept free of React so the tests can check the rules directly. The full page is the
// default. The choice lives in a cookie this browser's scripts read at click time; for a signed-in
// reader it is also saved on app.users.bill_open and copied back into the cookie by the workspace.
import { matchPanel } from "./panel";

export type BillOpen = "page" | "panel";

export const BILL_OPEN_DEFAULT: BillOpen = "page";

/** Readable by scripts (not httpOnly): only the click handler in the browser uses it. */
export const BILL_OPEN_COOKIE = "kestrel-bill-open";

/** Fired on window when the choice changes, so every switch and the key help stay in step. */
export const BILL_OPEN_EVENT = "kestrel:bill-open";

const YEAR = 60 * 60 * 24 * 365;

export const BILL_OPEN_CHOICES: { value: BillOpen; label: string }[] = [
  { value: "page", label: "Full page" },
  { value: "panel", label: "Preview" },
];

/** A stored or posted value as a choice; anything else is the default. */
export function parseBillOpen(value: unknown): BillOpen {
  return value === "panel" ? "panel" : BILL_OPEN_DEFAULT;
}

/** The choice in a `document.cookie` string. */
export function billOpenFromCookies(cookies: string | null | undefined): BillOpen {
  for (const part of (cookies ?? "").split(";")) {
    const eq = part.indexOf("=");
    if (eq < 0) continue;
    if (part.slice(0, eq).trim() === BILL_OPEN_COOKIE) return parseBillOpen(part.slice(eq + 1).trim());
  }
  return BILL_OPEN_DEFAULT;
}

/** The `document.cookie` assignment that saves `value` in this browser for a year. */
export function billOpenCookie(value: BillOpen, secure: boolean): string {
  return `${BILL_OPEN_COOKIE}=${value}; Path=/; Max-Age=${YEAR}; SameSite=Lax${secure ? "; Secure" : ""}`;
}

/** True for a path the panel shows as a bill: a public bill page or a workspace bill page. */
export function isBillPath(path: string): boolean {
  const kind = matchPanel(path)?.kind;
  return kind === "bill" || kind === "workspaceBill";
}

/**
 * Whether a plain click on a link to `path` opens the side panel. People and committees always
 * do; a bill does only when the reader chose the preview.
 */
export function opensInPanel(path: string, mode: BillOpen): boolean {
  if (!matchPanel(path)) return false;
  return isBillPath(path) ? mode === "panel" : true;
}

/** The choice in this browser, read fresh each time. The default outside a browser. */
export function currentBillOpen(): BillOpen {
  return typeof document === "undefined" ? BILL_OPEN_DEFAULT : billOpenFromCookies(document.cookie);
}

/** Save the choice in this browser's cookie and tell every switch on the page. */
export function storeBillOpen(value: BillOpen): void {
  document.cookie = billOpenCookie(value, window.location.protocol === "https:");
  window.dispatchEvent(new CustomEvent(BILL_OPEN_EVENT, { detail: value }));
}
