// The browser side of live sync (K-438, decision 0496), without React so a test can drive it.
// A tab keeps one WebSocket to its workspace's object. A notice from another tab, or another
// member, asks for one refresh: the page re-reads through its normal authorized paths
// (router.refresh in a transition, which keeps scroll, focus, typed input and open menus), and
// nothing from the socket is ever shown. Notices in a burst make one refresh (300 ms). A hidden tab
// waits until it is shown. On a reconnect, tab focus or `online`, one refresh catches up whatever
// was missed. Without WebSocket the page works as it did before.
import { type NoticeKind, parseNotice, TAB_HEADER } from "./notice";

export const COALESCE_MS = 300;
/** A refresh waits while a dialog is open, and looks again this often. */
export const HOLD_MS = 500;
export const BACKOFF_MS = [1000, 2000, 4000, 8000, 15_000, 30_000] as const;
/** Failures in a row, with no open between them, before the tab stops trying until focus. */
export const MAX_FAILURES = 10;
/** Focus and visibility fire together on a tab switch; a wake within this gap adds no refresh. */
export const WAKE_GAP_MS = 2000;

export type SocketLike = {
  onopen: ((ev: unknown) => void) | null;
  onmessage: ((ev: { data: unknown }) => void) | null;
  onclose: ((ev: unknown) => void) | null;
  onerror: ((ev: unknown) => void) | null;
  close(code?: number, reason?: string): void;
};

// Only page-local notices can be skipped. Everything else may change the shared frame.
function affectsPage(kind: NoticeKind, pathname: string): boolean {
  const match = /^\/w\/[^/]+(?:\/([^/]+))?/.exec(pathname);
  if (!match) return true;
  const section = match[1];
  if (kind === "lobbying") return section === "lobbying";
  if (kind === "report") return section === "reports";
  if (kind === "conflict") return section === "conflicts" || section === "bills";
  return true;
}

export type LiveOptions = {
  pathname?: () => string;
  url: string;
  tabId: string;
  /** Re-read the page (router.refresh in a transition). */
  refresh: () => void;
  WebSocket: new (url: string) => SocketLike;
  /** True while the tab is hidden: the refresh waits for the next wake. */
  hidden?: () => boolean;
  /** True while a dialog is open: the refresh waits until it closes. */
  blocked?: () => boolean;
  now?: () => number;
  random?: () => number;
  setTimeout?: (fn: () => void, ms: number) => unknown;
  clearTimeout?: (id: unknown) => void;
};

export class LiveClient {
  private socket: SocketLike | null = null;
  private stopped = true;
  private opened = false;
  private failures = 0;
  private reconnectTimer: unknown = null;
  private refreshTimer: unknown = null;
  /** A notice came while the tab was hidden: refresh on the next wake. */
  private stale = false;
  private lastWake = -Infinity;
  private readonly o: Required<LiveOptions>;

  constructor(options: LiveOptions) {
    this.o = {
      pathname: () => "",
      hidden: () => false,
      blocked: () => false,
      now: () => Date.now(),
      random: Math.random,
      setTimeout: (fn, ms) => globalThis.setTimeout(fn, ms),
      clearTimeout: (id) => globalThis.clearTimeout(id as ReturnType<typeof setTimeout>),
      ...options,
    };
  }

  start(): void {
    if (!this.stopped) return;
    this.stopped = false;
    this.connect();
  }

  stop(): void {
    this.stopped = true;
    this.o.clearTimeout(this.reconnectTimer);
    this.o.clearTimeout(this.refreshTimer);
    this.reconnectTimer = this.refreshTimer = null;
    const s = this.socket;
    this.socket = null;
    if (s) {
      s.onclose = s.onmessage = s.onerror = s.onopen = null;
      try {
        s.close(1000, "left");
      } catch {
        // Already closed.
      }
    }
  }

  /** Tab focus, shown again, or back online: one refresh, and a socket again if it dropped. */
  wake(): void {
    if (this.stopped) return;
    const t = this.o.now();
    const recent = t - this.lastWake < WAKE_GAP_MS;
    this.lastWake = t;
    if (!this.socket) {
      this.failures = 0;
      this.o.clearTimeout(this.reconnectTimer);
      this.reconnectTimer = null;
      this.connect();
    }
    if (!recent || this.stale) this.schedule();
  }

  /** True while a socket is open or opening. */
  get connected(): boolean {
    return this.socket !== null;
  }

  private connect(): void {
    let s: SocketLike;
    try {
      s = new this.o.WebSocket(this.o.url);
    } catch {
      this.dropped();
      return;
    }
    this.socket = s;
    s.onopen = () => {
      this.failures = 0;
      // A socket that opens again may have missed notices while it was down: catch up once.
      if (this.opened) this.schedule();
      this.opened = true;
    };
    s.onmessage = (ev) => this.message(ev.data);
    s.onclose = () => {
      if (this.socket !== s) return;
      this.socket = null;
      this.dropped();
    };
    s.onerror = () => undefined;
  }

  private dropped(): void {
    if (this.stopped) return;
    this.failures += 1;
    if (this.failures > MAX_FAILURES) return;
    const base = BACKOFF_MS[Math.min(this.failures - 1, BACKOFF_MS.length - 1)]!;
    const delay = Math.round(base * (0.5 + this.o.random() / 2));
    this.reconnectTimer = this.o.setTimeout(() => {
      this.reconnectTimer = null;
      if (!this.stopped && !this.socket) this.connect();
    }, delay);
  }

  private message(data: unknown): void {
    if (typeof data !== "string") return;
    const n = parseNotice(data);
    // This tab's own change already showed when its action answered (decision 0493).
    if (!n || n.actorTab === this.o.tabId || !affectsPage(n.kind, this.o.pathname())) return;
    this.schedule();
  }

  private schedule(): void {
    if (this.refreshTimer !== null || this.stopped) return;
    this.refreshTimer = this.o.setTimeout(() => this.run(), COALESCE_MS);
  }

  private run(): void {
    this.refreshTimer = null;
    if (this.stopped) return;
    if (this.o.hidden()) {
      this.stale = true;
      return;
    }
    if (this.o.blocked()) {
      this.refreshTimer = this.o.setTimeout(() => this.run(), HOLD_MS);
      return;
    }
    this.stale = false;
    this.o.refresh();
  }
}

function hasActionHeader(headers: HeadersInit | undefined): boolean {
  if (!headers) return false;
  if (headers instanceof Headers) return headers.has("next-action");
  if (Array.isArray(headers)) return headers.some(([k]) => k.toLowerCase() === "next-action");
  return Object.keys(headers).some((k) => k.toLowerCase() === "next-action");
}

function withTab(headers: HeadersInit | undefined, tabId: string): HeadersInit {
  const h = new Headers(headers);
  h.set(TAB_HEADER, tabId);
  return h;
}

const PATCHED = Symbol.for("kestrel.live.tabHeader");

/**
 * Every server action request from this tab carries the tab's id, so the notice it causes names
 * this tab and this tab skips it. Wraps `fetch` once; other requests pass through untouched.
 */
export function installTabHeader(target: { fetch: typeof fetch }, tabId: string): void {
  const current = target.fetch as typeof fetch & { [PATCHED]?: true };
  if (current[PATCHED]) return;
  const original = current.bind(target);
  const patched = ((input: RequestInfo | URL, init?: RequestInit) => {
    if (init && hasActionHeader(init.headers)) return original(input, { ...init, headers: withTab(init.headers, tabId) });
    if (!init && input instanceof Request && input.headers.has("next-action")) {
      const req = new Request(input, { headers: withTab(input.headers, tabId) });
      return original(req);
    }
    return original(input, init);
  }) as typeof fetch & { [PATCHED]?: true };
  patched[PATCHED] = true;
  target.fetch = patched;
}

let tab: string | null = null;

/** This tab's id, made once per page load. */
export function tabId(): string {
  if (!tab) {
    const c = globalThis.crypto as Crypto | undefined;
    tab = c?.randomUUID ? c.randomUUID() : `t${Math.random().toString(36).slice(2)}${Date.now().toString(36)}`;
  }
  return tab;
}
