// The side panel's rules (design spec sections 4 and 10, decision 0042), kept free of React so the
// tests can check them directly. components/SidePanel.tsx applies them.

/** The query parameter that names the open panel, so Back closes it and a copied link reopens it. */
export const PANEL_PARAM = "panel";

const UUID = "[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}";

/** The pages a panel can show. Each has a loader in lib/actions/panel.tsx. */
export const PANEL_ROUTES = {
  person: new RegExp(`^/people/(${UUID})$`, "i"),
  committee: new RegExp(`^/committees/(${UUID})$`, "i"),
  bill: /^\/bills\/([a-z]{2})\/([0-9a-z-]{1,20})\/([a-z]{1,8}-\d{1,6})$/i,
  workspaceBill: new RegExp(`^/w/([a-z0-9-]{1,64})/bills/(${UUID})$`, "i"),
} as const;

export type PanelKind = keyof typeof PANEL_ROUTES;

/** Which panel a path opens, with its route parameters, or null. */
export function matchPanel(path: string): { kind: PanelKind; params: string[] } | null {
  for (const kind of Object.keys(PANEL_ROUTES) as PanelKind[]) {
    const m = PANEL_ROUTES[kind].exec(path);
    if (m) return { kind, params: m.slice(1) };
  }
  return null;
}

/**
 * The path a link opens in the panel, or null when it should navigate as usual. Only same-site
 * links to a person, a committee, or a bill qualify, and only the plain page: a link with a query
 * or a fragment points into a page (a pager, a jump to a section), so it keeps its usual meaning.
 */
export function panelPath(href: string, origin: string): string | null {
  let url: URL;
  try {
    url = new URL(href, origin);
  } catch {
    return null;
  }
  if (url.origin !== origin || url.search || url.hash) return null;
  return matchPanel(url.pathname) ? url.pathname : null;
}

/** The value of the panel parameter when it names a page a panel can show, or null. */
export function panelFromParam(value: string | null | undefined): string | null {
  return value && matchPanel(value) ? value : null;
}

export type ClickLike = {
  button: number;
  metaKey: boolean;
  ctrlKey: boolean;
  shiftKey: boolean;
  altKey: boolean;
  defaultPrevented: boolean;
};

/**
 * A plain left click with no modifier. Cmd-click, Ctrl-click, Shift-click, Alt-click, and
 * middle-click belong to the browser (new tab, new window, download), so they open the full page.
 */
export function isPlainClick(e: ClickLike): boolean {
  return e.button === 0 && !e.metaKey && !e.ctrlKey && !e.shiftKey && !e.altKey && !e.defaultPrevented;
}

/** The current address with the panel parameter set to `path`, or removed when `path` is null. */
export function panelUrl(current: string, path: string | null): string {
  const url = new URL(current);
  if (path) url.searchParams.set(PANEL_PARAM, path);
  else url.searchParams.delete(PANEL_PARAM);
  const search = url.searchParams.toString();
  return `${url.pathname}${search ? `?${search}` : ""}${url.hash}`;
}

/**
 * Where Tab or Shift-Tab moves focus inside the open panel, given `count` focusable controls and
 * the index of the focused one (-1 when focus is outside the panel). Null lets the browser move
 * focus as usual; -1 keeps it on the panel itself, which has no controls to move to.
 */
export function trapFocus(count: number, active: number, shift: boolean): number | null {
  if (count === 0) return -1;
  if (active < 0) return shift ? count - 1 : 0;
  if (shift && active === 0) return count - 1;
  if (!shift && active === count - 1) return 0;
  return null;
}

/** Elements Tab can reach inside the panel. */
export const FOCUSABLE =
  'a[href], button:not([disabled]), input:not([disabled]):not([type="hidden"]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])';
