"use client";
import { Eyebrow } from "./Eyebrow";
// The side panel (design spec sections 4 and 10, decision 0042). A plain click on a person or
// committee link, or on a row marked data-panel-row, opens that page's summary in a
// 480 px panel from the right instead of leaving the page. A bill link or row opens the full bill
// page in one click, unless the reader chose "Open bills in: Preview" (K-164, decision 0222); then
// it opens the panel too. Cmd-click, Ctrl-click, Shift-click,
// and middle-click are left to the browser, so the full page still opens in a new tab, and every
// link stays a real <a href>.
//
// The open panel is named in the address (?panel=/people/...), pushed as its own history entry,
// so Back closes it and a copied link opens it again. Content comes from the loadPanel server
// function. The panel is a modal dialog: Esc or a click outside closes it, Tab stays inside it,
// and focus returns to the link that opened it.
//
// useSidePanel() is the hook for keyboard row navigation (J, K, and Enter): open(href) shows a
// panel for any link the panel accepts and returns false for one it does not.
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import {
  createContext,
  Suspense,
  useCallback,
  useContext,
  useEffect,
  useId,
  useMemo,
  useRef,
  useState,
  type KeyboardEvent as ReactKeyboardEvent,
  type ReactNode,
} from "react";
import { loadPanel } from "@/lib/actions/panel";
import type { PanelContent } from "@/components/PanelViews";
import { FOCUSABLE, PANEL_PARAM, isPlainClick, panelFromParam, panelPath, panelUrl, trapFocus } from "@/lib/panel";
import { currentBillOpen, isBillPath, opensInPanel } from "@/lib/billOpen";
import { askBeside, BESIDE_QUERY } from "@/lib/assistant/client/dock";
import { chooseBillOpen } from "./BillOpenSwitch";
import { showPageLoading } from "./PageLoading";
import { useRevealRef } from "@/components/Reveal";

type SidePanelApi = {
  /** The path the panel shows, or null when it is closed. */
  current: string | null;
  /** Open `href` in the panel. Returns false when the panel does not show that kind of page. */
  open: (href: string, opener?: HTMLElement | null) => boolean;
  close: () => void;
};

const SidePanelContext = createContext<SidePanelApi | null>(null);

/** The open panel and the functions that open and close it. */
export function useSidePanel(): SidePanelApi {
  const api = useContext(SidePanelContext);
  if (!api) throw new Error("useSidePanel needs SidePanelHost above it (app/layout.tsx).");
  return api;
}

/** The panel, or null where no SidePanelHost is above (a chart drawn in a test or a report). */
export function useOptionalSidePanel(): SidePanelApi | null {
  return useContext(SidePanelContext);
}

/** Marks a history entry the panel pushed, so closing can step back over it. */
const ENTRY = "kestrelPanel";

type Loaded = { path: string; content: PanelContent | null } | { path: string; failed: true };

/** Controls inside a row that keep their own click. */
const ROW_CONTROLS = 'a, button, input, select, textarea, label, summary, form, [role="button"], [role="listbox"], [role="option"]';

function rowLink(target: Element): HTMLAnchorElement | null {
  const row = target.closest("[data-panel-row]");
  if (!row || target.closest(ROW_CONTROLS)) return null;
  return row.querySelector<HTMLAnchorElement>("a[href]");
}

function selecting(): boolean {
  const s = window.getSelection();
  return !!s && !s.isCollapsed && s.toString().trim() !== "";
}

export function SidePanelHost({ children }: { children: ReactNode }) {
  const [path, setPath] = useState<string | null>(null);
  const [loaded, setLoaded] = useState<Loaded | null>(null);
  const [hint, setHint] = useState<string | null>(null);
  const opener = useRef<HTMLElement | null>(null);
  const cache = useRef(new Map<string, PanelContent | null>());
  const pathRef = useRef<string | null>(null);
  pathRef.current = path;
  const router = useRouter();

  const open = useCallback((href: string, from?: HTMLElement | null) => {
    const next = panelPath(href, window.location.origin);
    if (!next) return false;
    if (!pathRef.current) {
      opener.current = from ?? (document.activeElement instanceof HTMLElement ? document.activeElement : null);
    }
    setHint(from?.textContent?.trim() || null);
    const url = panelUrl(window.location.href, next);
    // A link followed inside the open panel replaces its entry, so one Back always closes it.
    const ours = pathRef.current && (window.history.state as Record<string, unknown> | null)?.[ENTRY];
    if (ours) window.history.replaceState({ [ENTRY]: true }, "", url);
    else window.history.pushState({ [ENTRY]: true }, "", url);
    setPath(next);
    return true;
  }, []);

  const close = useCallback(() => {
    if (!pathRef.current) return;
    if ((window.history.state as Record<string, unknown> | null)?.[ENTRY]) {
      window.history.back();
    } else {
      // Opened from a copied link: there is no entry of ours to step back over.
      window.history.replaceState(null, "", panelUrl(window.location.href, null));
    }
    setPath(null);
  }, []);

  // Clicks anywhere on the page: a plain click on a panel link or row opens the panel. This runs
  // in the capture phase, before Next.js's own <Link> handler, which skips a prevented click.
  useEffect(() => {
    function onClick(e: MouseEvent) {
      const target = e.target instanceof Element ? e.target : null;
      if (!target) return;
      const row = rowLink(target);
      if (row && (e.metaKey || e.ctrlKey) && e.button === 0 && !selecting()) {
        // Cmd-click on a row opens the full page in a new tab, like Cmd-click on its link.
        e.preventDefault();
        window.open(row.href, "_blank", "noopener");
        return;
      }
      if (!isPlainClick(e)) return;
      const a = row ?? target.closest<HTMLAnchorElement>("a[href]");
      if (!a || a.closest("[data-no-panel]")) return;
      if ((a.target && a.target !== "_self") || a.hasAttribute("download")) return;
      if (row && selecting()) return;
      const next = panelPath(a.href, window.location.origin);
      if (!next || next === window.location.pathname) return;
      if (!opensInPanel(next, currentBillOpen())) {
        // A bill in full-page mode: a link navigates as usual; a row click follows its link.
        if (row) {
          e.preventDefault();
          showPageLoading(next);
          router.push(next);
        }
        return;
      }
      e.preventDefault();
      open(next, a);
    }
    function onAuxClick(e: MouseEvent) {
      // Middle-click on a row: the full page in a new tab. Middle-click on a link is the browser's.
      const target = e.target instanceof Element ? e.target : null;
      const row = target && e.button === 1 ? rowLink(target) : null;
      if (!row) return;
      e.preventDefault();
      window.open(row.href, "_blank", "noopener");
    }
    document.addEventListener("click", onClick, true);
    document.addEventListener("auxclick", onAuxClick);
    return () => {
      document.removeEventListener("click", onClick, true);
      document.removeEventListener("auxclick", onAuxClick);
    };
  }, [open, router]);

  // Load the content for the open path, once per path per page view.
  useEffect(() => {
    if (!path) return;
    if (cache.current.has(path)) {
      setLoaded({ path, content: cache.current.get(path)! });
      return;
    }
    let live = true;
    setLoaded(null);
    loadPanel(path).then(
      (content) => {
        cache.current.set(path, content);
        if (live) setLoaded({ path, content });
      },
      () => {
        if (live) setLoaded({ path, failed: true });
      },
    );
    return () => {
      live = false;
    };
  }, [path]);

  // Closing hands focus back to the link or row that opened the panel.
  const wasOpen = useRef(false);
  useEffect(() => {
    document.documentElement.classList.toggle("panel-open", !!path);
    if (path) {
      wasOpen.current = true;
      return;
    }
    if (!wasOpen.current) return;
    wasOpen.current = false;
    setHint(null);
    const back = opener.current;
    opener.current = null;
    if (back?.isConnected) back.focus({ preventScroll: true });
  }, [path]);

  const api = useMemo(() => ({ current: path, open, close }), [path, open, close]);
  const content = loaded && loaded.path === path ? loaded : null;

  return (
    <SidePanelContext.Provider value={api}>
      {children}
      <Suspense fallback={null}>
        <PanelAddress onChange={setPath} />
      </Suspense>
      {path ? (
        <SidePanelFrame
          href={path}
          title={
            !content
              ? (hint ?? "Loading")
              : "failed" in content
                ? "Could not load"
                : content.content
                  ? content.content.title
                  : "Record unavailable"
          }
          eyebrow={content && "content" in content && content.content ? content.content.eyebrow : null}
          onClose={close}
        >
          {!content ? (
            <PanelLoading />
          ) : "failed" in content ? (
            <p className="note">
              The panel could not load.{" "}
              <Link href={path} data-no-panel>
                Open the full page
              </Link>{" "}
              instead.
            </p>
          ) : content.content ? (
            content.content.body
          ) : (
            <p className="note">This record is not available. It may have been removed, or it is not shared with you.</p>
          )}
        </SidePanelFrame>
      ) : null}
    </SidePanelContext.Provider>
  );
}

/** Keeps the open panel in step with the address: Back, Forward, a copied link, or a navigation. */
function PanelAddress({ onChange }: { onChange: (path: string | null) => void }) {
  const params = useSearchParams();
  const value = panelFromParam(params?.get(PANEL_PARAM));
  useEffect(() => {
    onChange(value);
  }, [value, onChange]);
  return null;
}

function PanelLoading() {
  // Armed for the shared reveal, so the summary cross-fades in over these lines (K-476).
  const reveal = useRevealRef();
  return (
    <div ref={reveal} aria-busy="true" aria-label="Loading" data-skeleton="">
      <div className="sk sk-line" />
      <div className="sk sk-line panel-sk-short" />
      <div className="sk sk-line mt-5" />
      <div className="sk sk-line" />
      <div className="sk sk-line panel-sk-short" />
    </div>
  );
}

/** The panel itself: a labelled modal dialog with "Open full page" and a close button. */
export function SidePanelFrame({
  href,
  title,
  eyebrow,
  onClose,
  children,
}: {
  href: string;
  title: string;
  eyebrow?: ReactNode | ReactNode[];
  onClose: () => void;
  children: ReactNode;
}) {
  const titleId = useId();
  const ref = useRef<HTMLDivElement>(null);

  // Focus moves into the panel when it opens, and back in if anything outside takes it.
  useEffect(() => {
    const panel = ref.current;
    if (!panel) return;
    if (!panel.contains(document.activeElement)) panel.focus({ preventScroll: true });
    function onFocusIn(e: FocusEvent) {
      // The docked Ask Kestrel dialog sits beside the panel and keeps its own focus (K-1027), where
      // both fit; narrower, the panel is modal over it.
      const ask = askBeside();
      if (ask && e.target instanceof Node && ask.contains(e.target)) return;
      if (panel && e.target instanceof Node && !panel.contains(e.target)) panel.focus({ preventScroll: true });
    }
    function onKey(e: KeyboardEvent) {
      if (e.key === "Escape" && !e.defaultPrevented) {
        e.preventDefault();
        onClose();
      }
    }
    // Beside the docked dialog, Tab goes round both: the dialog's controls, then the panel's.
    function onTab(e: KeyboardEvent) {
      const ask = askBeside();
      if (e.key !== "Tab" || !ask || !panel) return;
      const visible = (root: HTMLElement) => [...root.querySelectorAll<HTMLElement>(FOCUSABLE)].filter(
        (el) => !el.closest("[hidden], [inert]") && el.getClientRects().length > 0);
      const items = [...visible(ask), ...visible(panel)];
      const at = items.indexOf(document.activeElement as HTMLElement);
      if (!items.length || (at < 0 && !panel.contains(document.activeElement) && !ask.contains(document.activeElement))) return;
      // One ring: the browser's own order would leave the dialog (last in the page) for the address bar.
      const next = at < 0 ? (e.shiftKey ? items.length - 1 : 0) : (at + (e.shiftKey ? -1 : 1) + items.length) % items.length;
      e.preventDefault();
      items[next]!.focus();
    }
    document.addEventListener("focusin", onFocusIn);
    document.addEventListener("keydown", onKey);
    document.addEventListener("keydown", onTab, true);
    return () => {
      document.removeEventListener("focusin", onFocusIn);
      document.removeEventListener("keydown", onKey);
      document.removeEventListener("keydown", onTab, true);
    };
  }, [onClose, href]);

  // Beside the docked dialog the panel is not modal: the dialog next to it stays usable (K-1027).
  const [beside, setBeside] = useState(false);
  useEffect(() => {
    const check = () => setBeside(askBeside() !== null);
    check();
    const watch = typeof MutationObserver === "undefined" ? null : new MutationObserver(check);
    watch?.observe(document.body, { childList: true });
    const media = typeof window.matchMedia === "function" ? window.matchMedia(BESIDE_QUERY) : null;
    media?.addEventListener?.("change", check);
    return () => {
      watch?.disconnect();
      media?.removeEventListener?.("change", check);
    };
  }, []);

  function onKeyDown(e: ReactKeyboardEvent<HTMLDivElement>) {
    if (e.key !== "Tab" || !ref.current || e.defaultPrevented) return;
    const items = [...ref.current.querySelectorAll<HTMLElement>(FOCUSABLE)].filter(
      (el) => !el.closest("[hidden]") && el.getClientRects().length > 0,
    );
    const next = trapFocus(items.length, items.indexOf(document.activeElement as HTMLElement), e.shiftKey);
    if (next === null) return;
    e.preventDefault();
    (next < 0 ? ref.current : items[next]!).focus();
  }

  return (
    <div className="panel-layer">
      <div className="panel-scrim" aria-hidden="true" onClick={onClose} />
      <div
        ref={ref}
        className="side-panel"
        role="dialog"
        aria-modal={beside ? undefined : "true"}
        aria-labelledby={titleId}
        tabIndex={-1}
        onKeyDown={onKeyDown}
      >
        <div className="panel-head">
          <div className="panel-bar">
            <Link href={href} data-no-panel className="btn panel-full">
              Open full page
            </Link>
            {isBillPath(href) ? (
              <Link
                href={href}
                data-no-panel
                className="note panel-skip"
                onClick={(e) => {
                  // The full page opens either way; a plain click also turns the preview off.
                  if (isPlainClick(e)) chooseBillOpen("page");
                }}
              >
                Always open bills as a full page
              </Link>
            ) : null}
            <button type="button" className="panel-close" aria-label="Close panel" onClick={onClose}>
              <svg viewBox="0 0 16 16" width="16" height="16" aria-hidden="true">
                <path d="M3.5 3.5l9 9m0-9l-9 9" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" />
              </svg>
            </button>
          </div>
          <Eyebrow parts={eyebrow} />
          <h2 id={titleId}>{title}</h2>
        </div>
        <div className="panel-body">{children}</div>
      </div>
    </div>
  );
}
