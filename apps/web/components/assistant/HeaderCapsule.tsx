"use client";
// The header capsule (K-737): the alert bell and Ask Kestrel in one pill, with a thin divider. Each
// part is its own button with its own focus ring. The drawer is imported only on the first click, so
// neither this file nor AskButton carries the drawer or the sandbox in a route's first load.
import { useCallback, useEffect, useLayoutEffect, useRef, useState, type ComponentType } from "react";
import { AlertBell } from "@/components/AlertBell";
import { useHoverGlide } from "@/lib/glide";
import { onAsk } from "@/lib/assistant/open";
import { defaultSidebarOpen } from "@/lib/assistant/client/anchor";
import { chatToOpen, dockWide, loadDock, patchDock } from "@/lib/assistant/client/dock";
import { closeDialog } from "@/components/useModal";
import { useAssistantStore } from "./AssistantProvider";
import { AskButton } from "./AskButton";
import { DrawerShell } from "./DrawerShell";
import { ASK_HEADER_COPY } from "@/lib/assistant/header-copy";

const DRAWER_ID = "ask-kestrel-drawer";

type DrawerComponent = ComponentType<{
  id: string;
  onClose: () => void;
  settled?: boolean;
  openedAt?: number;
  initialQuestion?: string;
  fresh?: boolean;
  anchor?: HTMLElement | null;
  restored?: boolean;
  onMinimize?: () => void;
  ask?: { seq: number; question?: string; fresh: boolean };
}>;

// The loaded drawer outlives one header (K-1027): the public site and a workspace each draw their
// own capsule, so a navigation between them must show the open drawer at once, not its shell.
let loadedDrawer: DrawerComponent | null = null;

/** The assistant's own page is the assistant: the panel never comes back on top of it (K-1042). */
const onAssistantPage = () => /^\/assistant(\/|$)/.test(window.location?.pathname ?? "");

export function HeaderCapsule({ unread, user }: { unread?: number; user?: string }) {
  const store = useAssistantStore();
  useLayoutEffect(() => { if (user) store.hydrate(window.sessionStorage, user); }, [store, user]);
  const [open, setOpen] = useState(false);
  const [loading, setLoading] = useState(false);
  const [viaShell, setViaShell] = useState(false);
  const [initialQuestion, setInitialQuestion] = useState<string | undefined>(undefined);
  const [fresh, setFresh] = useState(false);
  const [Drawer, setDrawer] = useState<DrawerComponent | null>(() => loadedDrawer);
  // The dialog came back after a navigation or a reload: no growth, no focus taken (K-1027).
  const [restored, setRestored] = useState(false);
  // At 768 px and below the chat can wait in a small bar at the bottom (K-1027).
  const [minimized, setMinimized] = useState(false);
  // Each Ask from the page or the search dialog while the drawer is open (K-1027 review).
  const [askEvent, setAskEvent] = useState<{ seq: number; question?: string; fresh: boolean }>({ seq: 0, fresh: false });
  const ask = useRef<HTMLButtonElement>(null);
  // When the panel started to grow, so the loaded drawer finishes the shell's animation (K-827).
  const openedAt = useRef(0);
  // One shade slides between the bell and Ask, as in the segmented control (K-802).
  const capsule = useRef<HTMLDivElement>(null);
  useHoverGlide(capsule, ".ask-capsule .bell-button, .ask-button");
  // Docked beside the page the sidebar starts closed (K-1027 review), in the shell as in the drawer.
  const [sideOpen] = useState(() => defaultSidebarOpen() && !dockWide());

  const close = useCallback(() => {
    patchDock({ open: false, minimized: false });
    setRestored(false);
    setOpen(false);
    setLoading(false);
    setViaShell(false);
    setInitialQuestion(undefined);
    setFresh(false);
    // The dialog unmounts on this render (after its closing animation), so focus can return to the
    // button after it commits.
    if (typeof window !== "undefined") window.requestAnimationFrame(() => ask.current?.focus({ preventScroll: true }));
  }, []);

  /** The header button and Mod+K close an open dialog with its own closing motion. */
  const requestClose = useCallback(() => {
    const node = typeof document === "undefined" ? null : document.getElementById(DRAWER_ID);
    closeDialog(node instanceof HTMLDialogElement ? node : null, close);
  }, [close]);

  /** Keep the chat in the bar: the sheet closes, and the bar opens it again as it was. */
  const minimize = useCallback(() => {
    close();
    patchDock({ minimized: true });
    setMinimized(true);
  }, [close]);

  const openDrawer = useCallback(
    (question?: string, startFresh = false, restore = false) => {
      if (!question && !startFresh && onAssistantPage()) {
        const field = document.querySelector<HTMLTextAreaElement>(".ask-full .ask-composer textarea");
        if (field) return field.focus();
      }
      if (user) store.hydrate(window.sessionStorage, user);
      const returning = restore || minimized;
      setMinimized(false);
      setRestored(restore);
      patchDock({ open: true, minimized: false });
      store.currentId = chatToOpen({ returning, question, unreadId: store.all().find((chat) => chat.unread)?.id ?? null, currentId: store.currentId });
      setInitialQuestion(question);
      setFresh(startFresh);
      // A restored dialog is already in place: no growth to continue (K-1027).
      if (!open) openedAt.current = restore ? 0 : performance.now();
      setOpen(true);
      if (Drawer) return;
      // The shell shows in the same commit as the click, so the panel slides in while the chunk loads.
      setLoading(true);
      setViaShell(true);
      import("./Drawer")
        .then((module) => {
          loadedDrawer = module.Drawer;
          setDrawer(() => module.Drawer);
          setLoading(false);
        })
        .catch(() => {
          setLoading(false);
          setOpen(false);
        });
    },
    [Drawer, open, store, user, minimized],
  );

  // The dialog stays open across navigation and a reload in this tab (K-1027). A narrow screen
  // shows the bar instead of opening the sheet by itself.
  useLayoutEffect(() => {
    // Kept as it was, so the next page that is not the assistant's shows it again.
    if (onAssistantPage()) return;
    const saved = loadDock();
    if (!saved || (!saved.open && !saved.minimized)) return;
    if (saved.chat && store.get(saved.chat)) store.currentId = store.get(saved.chat)!.id;
    if (saved.minimized || !dockWide()) {
      setMinimized(true);
      patchDock({ open: false, minimized: true });
      return;
    }
    openDrawer(undefined, false, true);
    // Once, on mount: a later render is this header's own state.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // The search dialog and the bills page open this same drawer with "Ask Kestrel: ..." (K-765).
  // An open drawer takes each later Ask itself; it read the first one when it mounted (K-1027 review).
  useEffect(() => onAsk((question, startFresh) => {
    if (open && Drawer) setAskEvent((before) => ({ seq: before.seq + 1, question, fresh: Boolean(startFresh) }));
    else openDrawer(question, startFresh);
  }), [openDrawer, open, Drawer]);

  // Mod+K toggles the dialog from anywhere on the page, even before the drawer's chunk has loaded
  // (K-798). Kept inline and dependency-free so no route's first load grows past this few hundred
  // bytes; the drawer's own listener handles every other shortcut once it is mounted.
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      const target = event.target as HTMLElement | null;
      if (target?.isContentEditable || target?.tagName === "INPUT" || target?.tagName === "TEXTAREA") return;
      const mac = /mac|iphone|ipad|ipod/i.test(navigator.platform);
      const mod = mac ? event.metaKey : event.ctrlKey;
      if (!mod || (mac ? event.ctrlKey : event.metaKey) || event.altKey || event.shiftKey || event.key.toLowerCase() !== "k") return;
      event.preventDefault();
      if (open) requestClose();
      else openDrawer();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [requestClose, open, openDrawer]);

  const minimizedTitle = minimized ? store.status() : "idle";

  return (
    <>
      <div className="ask-capsule" data-ask-capsule="" ref={capsule}>
        {unread !== undefined ? (
          <div className="ask-capsule-cell">
            <AlertBell unread={unread} user={user} />
          </div>
        ) : null}
        <div className="ask-capsule-cell">
          {/* A toggle (K-1027): the docked dialog stays open while the page is used, so its own
              button closes it too. */}
          <AskButton status={store.status()} onClick={() => (open ? requestClose() : openDrawer())} open={open} controls={DRAWER_ID} buttonRef={ask} />
        </div>
      </div>
      {open && Drawer ? (
        <Drawer id={DRAWER_ID} onClose={close} settled={viaShell} openedAt={openedAt.current} initialQuestion={initialQuestion} fresh={fresh} anchor={ask.current} restored={restored} onMinimize={minimize} ask={askEvent} />
      ) : null}
      {open && !Drawer && loading ? (
        <DrawerShell id={DRAWER_ID} onClose={close} sideOpen={sideOpen} anchor={ask.current} restored={restored} />
      ) : null}
      {minimized && !open ? (
        <div className="ask-mini" role="region" aria-label={ASK_HEADER_COPY.title}>
          <button type="button" className="ask-mini-open" onClick={() => openDrawer()} aria-label={ASK_HEADER_COPY.reopen}>
            {minimizedTitle === "working" ? <svg className="ask-spinner" width="16" height="16" viewBox="0 0 16 16" aria-hidden="true"><path d="M8 2a6 6 0 1 1-6 6" fill="none" stroke="currentColor" strokeWidth="1.5" /></svg>
              : <span className={minimizedTitle === "ready" ? "ask-ready-dot" : "ask-mini-dot"} aria-hidden="true" />}
            <span>{ASK_HEADER_COPY.title}</span>
          </button>
          <button type="button" className="ask-mini-close" aria-label={ASK_HEADER_COPY.close_label} onClick={() => { patchDock({ minimized: false }); setMinimized(false); }}>
            <svg viewBox="0 0 16 16" width={16} height={16} fill="none" stroke="currentColor" strokeWidth={1.6} strokeLinecap="round" aria-hidden="true"><path d="m4 4 8 8M12 4l-8 8" /></svg>
          </button>
        </div>
      ) : null}
    </>
  );
}
