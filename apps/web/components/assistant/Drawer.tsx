"use client";
import { ChatWriter } from "@/lib/assistant/client/history";
import { launchTurn } from "@/lib/assistant/client/run";
// The Ask Kestrel drawer (K-737, plan 3.4). It is a lazy chunk, loaded by HeaderCapsule on the
// first click, so no route's first load carries it. The drawer is a native modal dialog: a side
// drawer at 768 px and wider, a full-height sheet at 767 px and below. It locks the page scroll and
// returns it exactly, traps focus, and returns focus to the Ask button when it closes.
//
// A turn runs on the reader's own key through POST /api/assistant/turn. The drawer keeps the
// conversation in memory for this open page only; K-743 adds the saved chat list later.
//
// Motion reuses the site's own curve and patterns: the panel slides in over 260 ms and its scrim
// fades with it; Esc, the backdrop, Close, and a downward sheet drag all play the reverse until
// `animationend` (with a 400 ms fallback, useModal.ts) before the drawer unmounts.
import {
  useCallback,
  useEffect,
  useId,
  useRef,
  useState,
  type CSSProperties,
  type KeyboardEvent as ReactKeyboardEvent,
  type PointerEvent as ReactPointerEvent,
} from "react";
import { createPortal } from "react-dom";
import { DOCK_QUERY, dockWide, loadDock, patchDock } from "@/lib/assistant/client/dock";
import { NARROW_WIDTH } from "@/lib/assistant/client/resize";
import {
  headingMark,
  isPrivatePath,
  NO_PAGE,
  readPage,
  samePage,
  sendContext,
  staleHeading,
  type HeadingMark,
  type PageContext,
  type PageReading,
} from "@/lib/assistant/client/pageContext";
import { useAssistantStore } from "./AssistantProvider";
import type { PageSubject } from "@/lib/assistant/client/suggestion";
import { ResizeHandles, useDialogSize } from "./ResizeHandles";
import { getKey, type SavedKey } from "@/lib/ai/client/keys";
import { hasSignInCookie, readOnDevice } from "@/components/ai/panel/prefs";
import { FOCUSABLE, trapFocus } from "@/lib/panel";
import { closeDialog, useModal } from "@/components/useModal";
import { suggestionFromDocument, pageSubject } from "@/lib/assistant/client/suggestion";
import { ASK_COPY, fill } from "@/lib/assistant/client/copy";
import { browserDraftStore } from "@/lib/assistant/client/draft";
import { chatFileName, chatMarkdown, downloadChatFile } from "@/lib/assistant/client/export";
import { handleShortcut, isMacPlatform, isTypingTarget } from "@/lib/assistant/client/shortcuts";
import {
  editPlan,
  editSubmitPlan,
  regeneratePlan,
} from "@/lib/assistant/client/turnActions";
import { probeOnDevice, type OnDeviceAvailability } from "@/lib/assistant/client/onDeviceProbe";
import { PICKER_COPY } from "@/lib/assistant/client/picker-copy";
import { PROVIDER_NAMES } from "@/components/ai/panel/state";
import { fullViewHref, sourcesFrom } from "@/lib/assistant/client/view";
import { confirmProposalItem, undoConfirmedItem } from "@/lib/assistant/client/proposalConfirm";
import {
  createThreadList,
  dropLastPair,
  EMPTY_THREAD_LIST,
  loadThreadSearch,
  SessionEndedError,
  storedTitle,
  threadOrder,
  chatTitle,
  workspaceFields,
  type ThreadList,
  type ThreadListState,
  type ThreadSearchResult,
} from "@/lib/assistant/client/history";
import { defaultSidebarOpen, prefersReducedMotion, useAskAnchor } from "@/lib/assistant/client/anchor";
import { DrawerView, type DrawerState, type ModelChoice, type TurnView } from "./DrawerView";

export type DrawerProps = {
  onChatChange?: (id: string) => void;
  fullPage?: boolean;
  initialThreadId?: string;
  context?: { page: string; subject: PageSubject | null };
  id: string;
  onClose: () => void;
  /** The first-open shell already slid in, so the drawer takes its place without a second slide. */
  settled?: boolean;
  /** performance.now() when the panel began to grow from the Ask button (K-827). */
  openedAt?: number;
  /** The question chosen in the search dialog (K-765): put in the input for the reader to send. */
  initialQuestion?: string;
  /** Start a new chat about the page on screen instead of the open chat (K-920, decision 0821). */
  fresh?: boolean;
  /** The header's Ask button: the dialog grows from its corner and follows it on resize (K-795). */
  anchor?: HTMLElement | null;
  /**
   * The dialog was open on the page before and comes back after a navigation or a reload (K-1027):
   * it keeps its chat, scroll and sidebar, takes no focus and loads nothing it already had.
   */
  restored?: boolean;
  /** At 768 px and below, keep the chat in a small bar instead of closing it (K-1027). */
  onMinimize?: () => void;
  /**
   * A page's Ask button or the search dialog asked again while the drawer is open (K-1027 review):
   * each new `seq` puts its question in, in a new chat when `fresh`.
   */
  ask?: { seq: number; question?: string; fresh: boolean };
};

type Drag = { id: number; from: number; dy: number; at: number };

function initialViewer(): { signedIn: boolean; saved: SavedKey | null; onDevice: boolean } {
  if (typeof window === "undefined") return { signedIn: false, saved: null, onDevice: false };
  return {
    signedIn: hasSignInCookie(document.cookie),
    saved: getKey(),
    // The account's on-device switch (K-766); a saved key still wins, byte for byte as before.
    onDevice: readOnDevice(),
  };
}

/**
 * The saved-chats list outlives a drawer that unmounts while it stays open (the public site and a
 * workspace have their own headers), so a navigation between them reads the list again from memory
 * instead of the network (K-1027). A drawer the reader opens starts a fresh one.
 */
let keptList: { list: ThreadList; state: ThreadListState; sink: (state: ThreadListState) => void } | null = null;

function threadListFor(restored: boolean) {
  if (restored && keptList) return keptList;
  const kept = { list: null as unknown as ThreadList, state: EMPTY_THREAD_LIST, sink: (() => {}) as (state: ThreadListState) => void };
  kept.list = createThreadList(fetch, (state) => {
    kept.state = state;
    kept.sink(state);
  });
  keptList = kept;
  return kept;
}

/** The element Tab reaches after `from` in the page, outside the dialog, or null at the end. */
function nextFocusable(from: Element, dialog: Element): HTMLElement | null {
  for (const el of document.querySelectorAll<HTMLElement>(FOCUSABLE)) {
    if (dialog.contains(el) || el.closest("[inert]") || el.getClientRects().length === 0) continue;
    // A closed menu's items can be laid out but hidden; they cannot take focus.
    if (typeof el.checkVisibility === "function" && !el.checkVisibility({ visibilityProperty: true })) continue;
    if (from.compareDocumentPosition(el) & Node.DOCUMENT_POSITION_FOLLOWING && !from.contains(el)) return el;
  }
  return null;
}

/** The docked dialog renders at the end of the body, above the page's own stacking contexts. */
function portalTarget(): HTMLElement | null {
  if (typeof window === "undefined" || typeof HTMLElement === "undefined" || typeof document === "undefined") return null;
  return document.body instanceof HTMLElement ? document.body : null;
}

/** The page now, as the About line and a question read it. */
function pageNow(): PageReading {
  if (typeof window === "undefined" || typeof document === "undefined") return { path: "", address: "", subject: null };
  return readPage(document, window.location);
}

/**
 * The page a regenerated answer may name (K-1027 review): the question's own, while that is public
 * or its About line is on screen now; otherwise none, and the new answer says it was asked without
 * a page.
 */
export function regenerateContext(original: PageContext | undefined, now: PageContext): PageContext {
  if (!original) return now;
  const path = original.page?.split("?")[0] ?? "";
  if (!original.page || !isPrivatePath(path)) return original;
  return now.page === original.page && samePage(now.subject, original.subject) ? original : NO_PAGE;
}

function pageAddress(): string {
  if (typeof window === "undefined") return "";
  return `${window.location.pathname}${window.location.search}`;
}

/** The workspace fields of a /w/[ws] page, read from the frame's data attributes; none elsewhere. */
function pageWorkspace() {
  if (typeof window === "undefined" || typeof document === "undefined") {
    return { workspaceId: null, clientId: null };
  }
  return workspaceFields(window.location.pathname, (name) => {
    const frame = document.querySelector<HTMLElement>("[data-workspace-id]");
    return frame?.getAttribute(name === "workspaceId" ? "data-workspace-id" : "data-client-id") ?? null;
  });
}

/** The Ask Kestrel drawer, mounted only while it is open. */
/** The open animation's length, as `ask-drawer-in` in controls.css. */
const DRAWER_GROW_MS = 260;

export function Drawer({ id, onClose, settled: settledProp = false, openedAt = 0, initialQuestion, fresh = false, anchor = null, fullPage = false, initialThreadId, context, onChatChange, restored = false, onMinimize, ask }: DrawerProps) {
  // Above 768 px the dialog docks: non-modal, no scrim, no scroll lock, no focus trap (K-1027).
  const [docked, setDocked] = useState(() => !fullPage && dockWide());
  useEffect(() => {
    if (fullPage || typeof window.matchMedia !== "function") return;
    const media = window.matchMedia(DOCK_QUERY);
    const change = () => setDocked(media.matches);
    media.addEventListener?.("change", change);
    return () => media.removeEventListener?.("change", change);
  }, [fullPage]);
  const dialog = useModal(onClose, !docked);
  // A restored dialog is already in its place, as one that replaced the shell is.
  const settled = settledProp || restored;
  const [saved] = useState(() => (restored ? loadDock() : null));
  const anchored = useAskAnchor(anchor, true);
  const [viewer] = useState(initialViewer);
  const [phase, setState] = useState<DrawerState>(() => {
    if (!viewer.signedIn) return "signed_out";
    if (viewer.saved || viewer.onDevice) return "ready";
    // No key and no switch: the probe decides, and the composer waits without a wall (K-769).
    return "probing";
  });
  const [probe, setProbe] = useState<OnDeviceAvailability | null>(null);
  // The reader's model choice survives the drawer moving between the public and workspace headers
  // (K-1027 review): an on-device choice never quietly turns back into their provider key.
  const [modelChoice, setModelChoice] = useState<ModelChoice>(() =>
    saved?.model === "on_device" || (saved?.model === "key" && viewer.saved) ? saved.model : viewer.saved ? "key" : "on_device");
  useEffect(() => {
    if (!fullPage) patchDock({ model: modelChoice });
  }, [fullPage, modelChoice]);
  // The composer's drafts for this browser, one per chat, or none when storage is unavailable.
  const [drafts] = useState(browserDraftStore);
  const store = useAssistantStore();
  const [chatId, setChatId] = useState(() => {
    const existing = initialThreadId ? store.get(initialThreadId) : !fullPage && !fresh && store.currentId ? store.get(store.currentId) : null;
    if (existing) return existing.id;
    const created = store.create(context?.subject ?? (fullPage || typeof document === "undefined" ? null : pageSubject(document, window.location.pathname)), context?.page ?? (fullPage ? null : pageAddress()), false);
    created.question = initialQuestion ?? drafts.read(null);
    if (fresh) created.prompt = initialQuestion;
    return created.id;
  });
  const chat = store.get(chatId)!;
  const state = chat.phase ?? phase;
  const turns = chat.turns;
  const question = chat.question;
  const setQuestion = useCallback((value: string) => store.patch(chatId, { question: value }), [chatId, store]);
  // The About line (K-1027 review). It belongs to the dialog and the page on screen, never to a chat:
  // a chat opened from the sidebar shows the current page, not the one it was last used on. In the
  // full view the page came in its address, from a line the reader saw in the dialog.
  const [shown, setShown] = useState<PageReading>(() =>
    fullPage ? { path: (context?.page ?? "").split("?")[0] ?? "", address: context?.page ?? "", subject: context?.subject ?? null } : pageNow());
  const subject = shown.subject;
  const [suggestion, setSuggestion] = useState(() => fullPage || typeof document === "undefined" ? null : suggestionFromDocument(document, window.location.pathname));
  useEffect(() => store.watch(chatId), [store, chatId]);
  // A page's question that was opened before and left as it was holds nothing of the reader's.
  useEffect(() => {
    if (!fresh) return;
    for (const old of store.all()) {
      if (old.id !== chatId && old.prompt !== undefined && old.question === old.prompt && !old.turns.length && !old.threadId) store.remove(old.id);
    }
    // Once, on mount: `chatId` is the new chat then.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  const selection = useRef(0);
  useEffect(() => {
    if (!initialThreadId) return;
    const request = ++selection.current;
    void store.open(initialThreadId).then((next) => {
      if (selection.current !== request) return;
      if (!next.turns.some((turn) => turn.running)) store.patch(next.id, context ?? { page: null, subject: null });
      setChatId(next.id);
    }).catch(() => { if (selection.current === request) setState("internal"); });
  }, [store, initialThreadId, context]);
  const [subjectRemoved, setSubjectRemoved] = useState(false);
  const [origin] = useState(() => (typeof window === "undefined" ? "" : window.location.origin));
  const [lastQuestion, setLastQuestion] = useState<string | null>(null);
  // The phone overlay starts closed whenever the viewport crosses the breakpoint.
  // Docked beside the page the sidebar starts closed, so the conversation keeps the narrow width.
  const [listShown, setListShown] = useState(() => saved?.side ?? (docked ? false : defaultSidebarOpen()));
  const [sidebarClosing, setSidebarClosing] = useState(false);
  const [phone, setPhone] = useState(() => !defaultSidebarOpen());
  useEffect(() => {
    const media = window.matchMedia?.("(min-width: 768px)");
    function resize(event: MediaQueryListEvent) {
      setPhone(!event.matches);
      setListShown(event.matches && !dockWide());
      setSidebarClosing(false);
    }
    media?.addEventListener?.("change", resize);
    return () => media?.removeEventListener?.("change", resize);
  }, []);
  const activeThreadId = chat.threadId;
  // The browser's one "new" draft belongs to the chat the reader began, so a page's question keeps
  // its own and never replaces it.
  const draftId = activeThreadId ?? (chat.prompt === undefined ? null : chat.id);
  useEffect(() => {
    if (fullPage && activeThreadId && initialThreadId === chatId) onChatChange?.(activeThreadId);
  }, [fullPage, activeThreadId, initialThreadId, chatId, onChatChange]);
  // Edit mode and the draft Esc restores survive a remount between headers too (K-1027 review).
  const [editing, setEditing] = useState(() => !!saved?.editing && saved.chat === chatId);
  const [helpOpen, setHelpOpen] = useState(false);
  const [kept] = useState(() => threadListFor(restored));
  const threadList = kept.list;
  const [list, setList] = useState<ThreadListState>(kept.state);
  useEffect(() => {
    kept.sink = setList;
    setList(kept.state);
    return () => {
      if (kept.sink === setList) kept.sink = () => {};
    };
  }, [kept]);
  const writer = store.writer(chatId, (threadId) => new ChatWriter(threadId));
  const drag = useRef<Drag | null>(null);
  // The unsent composer text, the chat it belongs to, and the draft Esc restores (K-798).
  const questionRef = useRef(question);
  const threadRef = useRef<string | null>(draftId);
  const editRestore = useRef(saved?.editing && saved.chat === chatId ? saved.restore : "");
  questionRef.current = question;
  threadRef.current = draftId;
  const busy = store.running(chatId) || turns.some((turn) => turn.running);
  // A confirmed session loss (a 401 that survived the one retry) hides the cached conversations and
  // search results and requires signing in again before private data is shown again (K-887 review).
  const sessionEnded = list.status === "session";
  const signedIn = viewer.signedIn && !sessionEnded;
  // Cancel the running turn once the session is gone, so no answer lands while signed out.
  useEffect(() => {
    if (sessionEnded) store.stop(chatId);
  }, [sessionEnded, store, chatId]);
  const signIn = pageAddress();
  const signInHref = signIn ? `/sign-in?redirect_url=${encodeURIComponent(signIn)}` : "/sign-in";
  const fallbackId = useId();
  const drawerId = id || fallbackId;

  // The page keeps its place while the drawer is open and comes back to it exactly on close. The
  // dialog is fixed, so opening it moves neither the page nor the footer.
  useEffect(() => {
    if (fullPage || docked || typeof window === "undefined") return;
    const root = document.documentElement;
    const top = window.scrollY;
    const left = window.scrollX;
    const before = root.style.overflow;
    root.style.overflow = "hidden";
    root.classList.add("ask-drawer-open");
    return () => {
      root.style.overflow = before;
      root.classList.remove("ask-drawer-open");
      window.scrollTo(left, top);
    };
  }, [fullPage, docked]);

  // The dialog follows the page (K-1027): after each navigation the chat takes the new page's
  // subject from its markup, as on open (decision 0750), and the reader may leave it off again. A
  // question already sent keeps the page it was asked on (run.ts captures it). The heading of a page
  // that streams in after the address changes is read once it arrives, for up to four seconds.
  // The address is watched from the page itself (Next's router swaps the page's markup), so the
  // drawer needs no router hook and its tests no router.
  const [where, setWhere] = useState(() => (typeof window === "undefined" ? "" : pageAddress()));
  useEffect(() => {
    if (fullPage || typeof MutationObserver === "undefined" || typeof window.requestAnimationFrame !== "function") return;
    let frame = 0;
    const check = () => {
      cancelAnimationFrame(frame);
      frame = requestAnimationFrame(() => setWhere(pageAddress()));
    };
    const watch = new MutationObserver(check);
    watch.observe(document.body, { childList: true, subtree: true });
    window.addEventListener("popstate", check);
    return () => {
      cancelAnimationFrame(frame);
      watch.disconnect();
      window.removeEventListener("popstate", check);
    };
  }, [fullPage]);
  // A heading read while the address has moved on but the markup is still the last page's belongs to
  // that page: no line is drawn until the new page's own heading is there (or four seconds pass).
  const mark = useRef<HeadingMark | null>(null);
  const shownRef = useRef(shown);
  shownRef.current = shown;
  useEffect(() => {
    if (fullPage || typeof document === "undefined" || typeof window === "undefined") return;
    const apply = (force: boolean) => {
      const now = pageNow();
      const seen = headingMark(document, now.path);
      setSuggestion(suggestionFromDocument(document, now.path));
      if (!force && staleHeading(mark.current, seen)) {
        setShown((before) => (before.address === now.address && !before.subject ? before : { ...now, subject: null }));
        return false;
      }
      mark.current = seen;
      const before = shownRef.current;
      if (before.address !== now.address) setSubjectRemoved(false);
      if (before.address !== now.address || !samePage(before.subject, now.subject)) setShown(now);
      return now.subject !== null;
    };
    if (apply(false) || typeof MutationObserver === "undefined") return;
    const watch = new MutationObserver(() => { if (apply(false)) watch.disconnect(); });
    watch.observe(document.body, { childList: true, subtree: true, characterData: true });
    const stop = setTimeout(() => {
      watch.disconnect();
      apply(true);
    }, 4000);
    return () => {
      watch.disconnect();
      clearTimeout(stop);
    };
  }, [where, fullPage]);

  /**
   * What a question sent now may carry: the About line's page only while the line is drawn for the
   * page on screen (pageContext.ts). Read at the moment of the reader's action, before any wait.
   */
  const attachable = useCallback((): PageContext => {
    if (fullPage) return subjectRemoved ? NO_PAGE : { page: context?.page ?? null, subject: context?.subject ?? null };
    return sendContext({ shown, removed: subjectRemoved, current: pageNow() });
  }, [fullPage, subjectRemoved, context, shown]);

  // The composer's text belongs to its chat: typed text is saved after 300 ms and once more when
  // the dialog closes. Only the text is stored; a missing sessionStorage simply has no draft.
  useEffect(() => {
    const handle = setTimeout(() => drafts.write(draftId, question), 300);
    return () => clearTimeout(handle);
  }, [draftId, drafts, question]);

  useEffect(
    () => () => {
      drafts.write(threadRef.current, questionRef.current);
    },
    [drafts],
  );

  // The probe reads availability once, on mount, and never calls create(), so opening the drawer
  // never starts a download. A saved key needs it only to know whether to offer the model picker;
  // without a key it decides between ready on Chrome's model and the old no_model wall. The
  // account's on-device switch still means on-device even if the probe cannot see the model, so a
  // reader who had it working keeps today's path.
  useEffect(() => {
    if (!viewer.signedIn) return;
    let live = true;
    void probeOnDevice().then((answer) => {
      if (!live) return;
      setProbe(answer);
      if (!viewer.saved && !viewer.onDevice) setState(answer === "unavailable" ? "no_model" : "ready");
    });
    return () => {
      live = false;
    };
  }, [viewer.signedIn, viewer.saved, viewer.onDevice]);

  const requestClose = useCallback(() => closeDialog(dialog.current, onClose), [dialog, onClose]);

  // The question box takes focus on open, as in Claude and ChatGPT, not the first sidebar row that
  // the modal would pick (K-802).
  useEffect(() => {
    // A dialog that comes back after a navigation leaves focus where the reader put it.
    if (restored || typeof window.requestAnimationFrame !== "function") return;
    const frame = window.requestAnimationFrame(() => {
      const input = typeof document.getElementById === "function" ? document.getElementById(`${drawerId}-question`) : null;
      if (input instanceof HTMLElement && !input.hasAttribute("disabled")) input.focus({ preventScroll: true });
    });
    return () => window.cancelAnimationFrame?.(frame);
    // Once, on mount.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [drawerId]);

  /**
   * Remove the page's context for the rest of this dialog session (K-796). Its row stays reserved
   * so the conversation does not move, the chip fades, and the input takes focus.
   */
  const removeSubject = useCallback(() => {
    setSubjectRemoved(true);
    const input = typeof document.getElementById === "function" ? document.getElementById(`${drawerId}-question`) : null;
    if (input instanceof HTMLElement) input.focus({ preventScroll: true });
  }, [drawerId]);

  /** What the drawer's state is after a reset, from the same facts the probe settled. */
  const baseState = useCallback((): DrawerState => {
    if (!signedIn) return "signed_out";
    if (viewer.saved || viewer.onDevice) return "ready";
    if (probe === null) return "probing";
    return probe === "unavailable" ? "no_model" : "ready";
  }, [probe, signedIn, viewer]);

  const update = useCallback((turnId: string, change: (turn: TurnView) => TurnView) => {
    store.update(chatId, turnId, change);
  }, [store, chatId]);

  const send = useCallback(async (text?: string, retry = false, fromClick = false,
    options: { replace?: boolean; saveNote?: boolean; context?: PageContext } = {}) => {
    const value = (text ?? question).trim();
    if (!signedIn || !value || busy || (!retry && state !== "ready")) return;
    const pageContext = options.context ?? attachable();
    drafts.clear(draftId);
    setEditing(false);
    setLastQuestion(value);
    try {
      launchTurn(store, chatId, { question: value, saved: viewer.saved,
        useKey: viewer.saved !== null && modelChoice === "key", fromClick, fields: pageWorkspace(), origin,
        replace: options.replace, saveNote: options.saveNote, context: pageContext });
    } catch {
      setState("internal");
    }
  }, [question, busy, state, attachable, store, chatId, drafts, draftId, signedIn, viewer.saved, modelChoice, origin]);

  // A question chosen in the search dialog (K-765) fills the input once, on the drawer's first mount,
  // and the input takes focus. It is never sent on its own: only the reader's own Send spends a turn
  // of their key, so an Enter pressed while search results are still loading cannot run a model.
  const firstQuestion = useRef(initialQuestion ?? null);
  useEffect(() => {
    const text = firstQuestion.current;
    if (!text) return;
    firstQuestion.current = null;
    setQuestion(text);
    const input = typeof document.getElementById === "function" ? document.getElementById(`${drawerId}-question`) : null;
    if (input instanceof HTMLElement) input.focus({ preventScroll: true });
    // Once, on mount: the question came with the open, not with a later render.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const retry = useCallback(() => {
    if (chat.recovery && turns.some((turn) => turn.id === chat.recovery!.turnId && !turn.stopped)) {
      void import("@/lib/assistant/client/run").then(({ resumeSavedTurn }) => resumeSavedTurn(store, chatId, true))
        .catch(() => setState("internal"));
      return;
    }
    const text = lastQuestion ?? turns.at(-1)?.question;
    if (!text) return;
    setState("ready");
    // Try again is the reader's click, so it may start the one-time download too.
    void send(text, true, true);
  }, [lastQuestion, send, turns, chat.recovery, store, chatId]);

  /** The Download action on a downloadable turn: the same question, re-sent from the click. */
  const downloadQuestion = useCallback(
    (text: string) => {
      setState("ready");
      void send(text, false, true);
    },
    [send],
  );

  /**
   * Run the last finished turn again (K-798): drop its saved pair first, then ask the same
   * question with the same page and model choice. A failed drop still runs the turn; its new
   * answer carries the existing quiet save note.
   */
  const regenerate = useCallback(async () => {
    // Taken before the wait: a navigation during the drop must not change what the answer names.
    const pageContext = regenerateContext(turns.at(-1)?.context, attachable());
    const plan = await regeneratePlan({
      turns,
      busy,
      phase: state,
      threadId: writer.threadId,
      drop: (threadId) => dropLastPair(fetch, threadId),
    });
    if (!plan) return;
    void send(plan.question, false, true, { replace: plan.replace, saveNote: plan.saveNote, context: pageContext });
  }, [busy, send, state, turns, writer, attachable]);

  /** Put the last question back in the composer, with the old draft remembered for Esc (K-798). */
  const startEdit = useCallback(() => {
    const plan = editPlan(turns, busy, question);
    if (!plan) return;
    editRestore.current = plan.restore;
    setQuestion(plan.question);
    setEditing(true);
    const input = typeof document.getElementById === "function" ? document.getElementById(`${drawerId}-question`) : null;
    if (input instanceof HTMLElement) input.focus({ preventScroll: true });
  }, [busy, drawerId, question, turns, setQuestion]);

  /** Esc leaves edit mode and restores exactly the draft that was in the composer. */
  const cancelEdit = useCallback(() => {
    if (!editing) return;
    setEditing(false);
    setQuestion(editRestore.current);
  }, [editing, setQuestion]);

  /**
   * Send from the composer. In edit mode the last saved pair goes first, then the edited question
   * replaces it; if the drop fails the turn still runs and shows the quiet save note.
   */
  const submit = useCallback(
    async (text?: string, fromClick = false) => {
      const pageContext = attachable();
      const plan = await editSubmitPlan({
        editing,
        value: text ?? question,
        busy,
        phase: state,
        threadId: writer.threadId,
        drop: (threadId) => dropLastPair(fetch, threadId),
      });
      if (!plan) {
        void send(text, false, fromClick, { context: pageContext });
        return;
      }
      void send(plan.question, false, fromClick, { replace: plan.replace, saveNote: plan.saveNote, context: pageContext });
    },
    [busy, editing, question, send, state, writer, attachable],
  );

  /** Download the chat as Markdown in the browser; no server and no share link (K-798). */
  const exportChat = useCallback(() => {
    if (turns.length === 0) return;
    const now = new Date();
    const row = activeThreadId ? list.threads.find((thread) => thread.id === activeThreadId) : undefined;
    const title = chat.title ?? row?.title ?? chat.saved?.title ?? chatTitle(turns[0]?.question ?? "", subject?.title);
    const body = chatMarkdown(
      title || ASK_COPY.title,
      turns.map((turn) => ({
        question: turn.question,
        answer: turn.answer,
        charts: turn.charts ?? turn.checks?.charts,
        sources: turn.sources ?? sourcesFrom(turn.answer, turn.checks, origin),
      })),
      now,
    );
    downloadChatFile(chatFileName(title || ASK_COPY.title, now), body);
  }, [activeThreadId, chat.title, chat.saved, list.threads, origin, turns, subject]);

  const toggleHelp = useCallback(() => setHelpOpen((open) => !open), []);
  const closeHelp = useCallback(() => setHelpOpen(false), []);


  /** Not now: the card goes away and nothing runs. */
  const dismissProposal = useCallback(
    (turnId: string, cardId: string) => {
      update(turnId, (turn) => ({ ...turn, proposals: (turn.proposals ?? []).filter((card) => card.id !== cardId) }));
    },
    [update],
  );

  /** A new conversation: forget the thread and what was said; the list's first page stays loaded. */
  const resetConversation = useCallback(() => {
    selection.current++;
    const next = store.create(fullPage ? context?.subject ?? null : pageSubject(document, window.location.pathname), fullPage ? context?.page ?? null : pageAddress());
    setChatId(next.id);
    onChatChange?.(next.id);
    setEditing(false);
    setLastQuestion(null);
    setSubjectRemoved(false);
    setState(baseState());
    // A new chat puts the cursor in the question box, as in Claude and ChatGPT (K-804).
    if (typeof window.requestAnimationFrame === "function") {
      window.requestAnimationFrame(() => document.getElementById(`${drawerId}-question`)?.focus({ preventScroll: true }));
    }
  }, [baseState, store, fullPage, context, onChatChange, drawerId]);

  /** The list's one loader, once, however the sidebar first opens. */
  const showList = useCallback(() => {
    threadList.show();
  }, [threadList]);

  // The saved chats are the sidebar now, so their first page loads with the dialog (K-795).
  useEffect(() => {
    if (viewer.signedIn) showList();
  }, [showList, viewer.signedIn]);

  /** The sidebar closes only after its animation, so the grid never reflows mid-slide. */
  const finishSidebarClose = useCallback(() => {
    setSidebarClosing(false);
    setListShown(false);
  }, []);

  useEffect(() => {
    if (!sidebarClosing) return;
    const handle = setTimeout(finishSidebarClose, 240);
    return () => clearTimeout(handle);
  }, [finishSidebarClose, sidebarClosing]);

  /**
   * Where the sidebar is an overlay (a phone, or the dialog narrowed beside the page), a choice in it
   * closes it; a wide dialog keeps it open (K-1027 review: the narrow desktop overlay stayed up).
   */
  const overlayMode = useRef(false);
  const closePhoneSidebar = useCallback(() => {
    if (!overlayMode.current) return;
    setSidebarClosing(false);
    setListShown(false);
  }, []);

  const toggleList = useCallback(() => {
    if (sidebarClosing) { setSidebarClosing(false); return; }
    if (listShown) {
      if (!defaultSidebarOpen() || prefersReducedMotion()) finishSidebarClose();
      else setSidebarClosing(true);
      return;
    }
    setSidebarClosing(false);
    setListShown(true);
    showList();
  }, [finishSidebarClose, listShown, showList, sidebarClosing]);

  const newThread = useCallback(() => {
    drafts.write(draftId, question);
    resetConversation();

    closePhoneSidebar();
  }, [draftId, closePhoneSidebar, drafts, question, resetConversation]);

  const chooseThread = useCallback(
    async (threadId: string) => {
      drafts.write(draftId, question);
      try {
        const request = ++selection.current;
        const next = await store.open(threadId);
        if (selection.current !== request) return;
        if (!next.question) store.patch(next.id, { question: drafts.read(next.threadId ?? next.id) });
        setChatId(next.id);
        onChatChange?.(next.threadId ?? next.id);
        setEditing(false);
        setLastQuestion(null);

        // A saved chat opens on the current page too, with its chip (K-796).
        setSubjectRemoved(false);
        setState(baseState());
        closePhoneSidebar();
      } catch {
        // The list keeps its place; the reader can try another chat.
      }
    },
    [draftId, baseState, closePhoneSidebar, drafts, question, store, onChatChange],
  );

  // The dialog's one keydown listener (K-798). Mod+K is the header capsule's, because it must work
  // before this chunk loads; here `?`, Mod+Shift+O, and the chat steps run while the dialog is up.
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      const command = handleShortcut(
        {
          key: event.key,
          metaKey: event.metaKey,
          ctrlKey: event.ctrlKey,
          altKey: event.altKey,
          shiftKey: event.shiftKey,
        },
        {
          typing: isTypingTarget(event.target),
          mac: isMacPlatform(),
          threadIds: list.threads.map((thread) => thread.id),
          currentId: activeThreadId,
        },
      );
      if (!command || command.action === "toggle") return;
      if (command.preventDefault) event.preventDefault();
      if (command.action === "help") {
        setHelpOpen(true);
        return;
      }
      if (command.action === "new_chat") {
        newThread();
        return;
      }
      if (command.threadId) void chooseThread(command.threadId);
    };
    const node = dialog.current;
    if (!node) return;
    node.addEventListener("keydown", onKey);
    return () => node.removeEventListener("keydown", onKey);
  }, [activeThreadId, chooseThread, dialog, list.threads, newThread]);

  const renameThread = useCallback(
    async (threadId: string, title: string) => {
      const live = store.get(threadId);
      if (live && !live.threadId) { store.patch(live.id, { title }); return true; }
      try {
        const res = await fetch(`/api/assistant/threads/${threadId}`, {
          method: "PATCH",
          headers: { "content-type": "application/json" },
          body: JSON.stringify({ title }),
        });
        if (!res.ok) return false;
        threadList.rename(threadId, title);
        if (live) store.patch(live.id, { title });
        return true;
      } catch {
        return false;
      }
    },
    [threadList, store],
  );

  const pinThread = useCallback(
    async (threadId: string, pinned: boolean) => {
      const live = store.get(threadId);
      if (live && !live.threadId) { store.patch(live.id, { pinned }); return true; }
      try {
        const res = await fetch(`/api/assistant/threads/${threadId}`, {
          method: "PATCH",
          headers: { "content-type": "application/json" },
          body: JSON.stringify({ pinned }),
        });
        if (!res.ok) return false;
        threadList.pin(threadId, pinned);
        if (live) store.patch(live.id, { pinned });
        return true;
      } catch {
        return false;
      }
    },
    [threadList, store],
  );

  const searchThreads = useCallback(
    (query: string): Promise<ThreadSearchResult[]> =>
      loadThreadSearch(fetch, query).catch((error) => {
        // A search that 401s means the session ended; flip the sidebar to the sign-in state.
        if (error instanceof SessionEndedError) threadList.sessionEnded();
        throw error;
      }),
    [threadList],
  );

  /** The row is gone from the list now; the conversation resets with it (K-798). */
  const deleteThreadStart = useCallback(
    (threadId: string) => {
      if (writer.threadId === threadId || chatId === threadId) resetConversation();
    },
    [writer, resetConversation, chatId],
  );

  const undoDeleteThread = useCallback(
    (threadId: string, wasOpen: boolean) => {
      if (wasOpen) void chooseThread(threadId);
    },
    [chooseThread],
  );

  const deleteThread = useCallback(
    async (threadId: string) => {
      const live = store.get(threadId);
      if (live && !live.threadId) {
        store.patch(live.id, { hidden: true });
        if (chatId === live.id) resetConversation();
        return true;
      }
      try {
        const res = await fetch(`/api/assistant/threads/${threadId}`, { method: "DELETE" });
        if (!res.ok) return false;
        if (live) store.patch(live.id, { hidden: true });
        drafts.clear(threadId);
        threadList.remove(threadId);
        if (writer.threadId === threadId || chatId === threadId) resetConversation();
        return true;
      } catch {
        return false;
      }
    },
    [drafts, threadList, writer, resetConversation, chatId, store],
  );

  const deleteAllThreads = useCallback(async () => {
    try {
      const res = await fetch("/api/assistant/threads", { method: "DELETE" });
      if (!res.ok) return false;
      for (const thread of threadList.state.threads) drafts.clear(thread.id);
      for (const live of store.all()) store.patch(live.id, { hidden: true });
      threadList.reset();
      resetConversation();
      return true;
    } catch {
      return false;
    }
  }, [drafts, threadList, resetConversation, store]);

  // The sheet at 767 px and below can be dragged down by its head or handle. The drag moves only
  // `transform`; releasing past 30% of its height, or a quick flick, closes it, and anything less
  // springs back on the site's curve.
  function onPointerDown(event: ReactPointerEvent<HTMLDialogElement>) {
    if (typeof window === "undefined" || !window.matchMedia("(max-width: 767px)").matches) return;
    const target = event.target as Element;
    if (!target.closest(".ask-drawer-head, .ask-drawer-handle")) return;
    if (target.closest("button, a, input")) return;
    const d = dialog.current;
    if (!d) return;
    drag.current = { id: event.pointerId, from: event.clientY, dy: 0, at: performance.now() };
    d.setAttribute("data-dragging", "");
    try {
      d.setPointerCapture(event.pointerId);
    } catch {
      // A pointer that already ended still lets the drag spring back on release.
    }
  }

  function onPointerMove(event: ReactPointerEvent<HTMLDialogElement>) {
    const g = drag.current;
    const d = dialog.current;
    if (!g || !d || g.id !== event.pointerId) return;
    g.dy = Math.max(0, event.clientY - g.from);
    d.style.transform = `translateY(${g.dy}px)`;
  }

  function onPointerUp(event: ReactPointerEvent<HTMLDialogElement>) {
    const g = drag.current;
    const d = dialog.current;
    if (!g || !d || g.id !== event.pointerId) return;
    drag.current = null;
    d.removeAttribute("data-dragging");
    try {
      d.releasePointerCapture(event.pointerId);
    } catch {
      // The pointer may already be gone; the inline transform is cleaned up below.
    }
    const height = d.getBoundingClientRect().height || window.innerHeight;
    const flick = performance.now() - g.at < 250 && g.dy > 48;
    if (flick || g.dy > height * 0.3) {
      // Let the closing animation start from the dragged place, then unmount on animationend.
      requestClose();
      return;
    }
    d.style.removeProperty("transform");
  }

  function onPointerCancel(event: ReactPointerEvent<HTMLDialogElement>) {
    const g = drag.current;
    const d = dialog.current;
    if (!g || !d || g.id !== event.pointerId) return;
    drag.current = null;
    d.removeAttribute("data-dragging");
    d.style.removeProperty("transform");
  }

  // Docked, Tab leaves the dialog in reading order: it sits after the Ask button, so Tab from its
  // last control goes on to what follows the button and Shift-Tab from its first goes back to it.
  useEffect(() => {
    if (!docked || !anchor) return;
    const onKey = (event: KeyboardEvent) => {
      const d = dialog.current;
      if (event.key !== "Tab" || !d || event.defaultPrevented) return;
      const active = document.activeElement;
      const items = [...d.querySelectorAll<HTMLElement>(FOCUSABLE)].filter((el) => !el.closest("[inert]") && el.getClientRects().length > 0);
      if (!items.length || !active) return;
      let target: HTMLElement | null = null;
      if (!event.shiftKey && active === anchor) target = items[0]!;
      else if (event.shiftKey && active === nextFocusable(anchor, d)) target = items.at(-1)!;
      else if (!event.shiftKey && active === items.at(-1)) target = nextFocusable(anchor, d);
      else if (event.shiftKey && active === items[0]) target = anchor;
      if (!target) return;
      event.preventDefault();
      target.focus();
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [docked, anchor, dialog]);

  // Tab and Shift-Tab wrap inside the modal dialog. Esc and the backdrop are the modal's own (useModal).
  function onKeyDown(event: ReactKeyboardEvent<HTMLDialogElement>) {
    if (event.key !== "Tab" || !dialog.current || docked) return;
    const items = [...dialog.current.querySelectorAll<HTMLElement>(FOCUSABLE)].filter((el) => !el.closest("[inert]") && el.getClientRects().length > 0);
    const next = trapFocus(items.length, items.indexOf(document.activeElement as HTMLElement), event.shiftKey);
    if (next === null) return;
    event.preventDefault();
    (next < 0 ? dialog.current : items[next]!).focus();
  }

  const sizing = useDialogSize(anchor, !fullPage && !phone, docked);
  // Narrowed beside the page, the sidebar closes and opens over the conversation, as on a phone. The
  // width is the one drawn, not the one asked for: the bill panel beside it can cap it (K-1027 review).
  const [drawnWidth, setDrawnWidth] = useState<number | null>(null);
  useEffect(() => {
    const d = dialog.current;
    if (!d || typeof ResizeObserver === "undefined") return;
    const watch = new ResizeObserver(() => setDrawnWidth(Math.round(d.getBoundingClientRect().width)));
    watch.observe(d);
    return () => watch.disconnect();
  }, [dialog]);
  const narrow = docked && (drawnWidth ?? sizing.size?.width ?? Infinity) < NARROW_WIDTH;
  overlayMode.current = phone || narrow;
  useEffect(() => {
    if (!narrow) return;
    setSidebarClosing(false);
    setListShown(false);
  }, [narrow]);

  // What comes back after a navigation or a reload: the chat on screen, its scroll, the sidebar.
  // A sidebar that only closed because the dialog is narrow is not the reader's choice.
  useEffect(() => {
    if (!fullPage) patchDock(narrow ? { chat: chatId } : { chat: chatId, side: listShown });
  }, [fullPage, chatId, listShown, narrow]);
  useEffect(() => {
    if (!fullPage) patchDock({ editing, restore: editing ? editRestore.current : "" });
  }, [fullPage, editing]);

  // An Ask from the page or the search dialog while the drawer is already open (K-1027 review):
  // the question goes in the composer, in a new chat when the page asked for one, and is never sent.
  const askSeen = useRef(ask?.seq ?? 0);
  useEffect(() => {
    if (!ask || ask.seq === askSeen.current) return;
    askSeen.current = ask.seq;
    if (ask.fresh) {
      drafts.write(draftId, question);
      const next = store.create(null, null);
      next.question = ask.question ?? "";
      next.prompt = ask.question;
      selection.current++;
      setChatId(next.id);
      setEditing(false);
      setLastQuestion(null);
      setState(baseState());
    } else if (ask.question) {
      setQuestion(ask.question);
      setEditing(false);
    }
    window.requestAnimationFrame?.(() => document.getElementById(`${drawerId}-question`)?.focus({ preventScroll: true }));
    // Only a new ask runs this.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [ask?.seq]);
  const restoreScroll = useRef(saved && saved.chat === chatId ? saved.scroll : null);
  useEffect(() => {
    const el = dialog.current?.querySelector<HTMLElement>(".ask-drawer-scroll");
    if (fullPage || !el) return;
    if (restoreScroll.current !== null) {
      el.scrollTop = restoreScroll.current;
      restoreScroll.current = null;
    }
    let frame = 0;
    const save = () => {
      cancelAnimationFrame(frame);
      frame = requestAnimationFrame(() => patchDock({ scroll: Math.round(el.scrollTop) }));
    };
    el.addEventListener("scroll", save, { passive: true });
    return () => {
      cancelAnimationFrame(frame);
      el.removeEventListener("scroll", save);
    };
  }, [fullPage, dialog, chatId]);
  // K-827: the shell's grow animation was cut short when this drawer replaced it, so the panel
  // jumped from part-grown to full size. A drawer that arrives mid-animation finishes it instead.
  const [growing] = useState(() => {
    const elapsed = settled && openedAt && typeof performance !== "undefined" ? performance.now() - openedAt : Infinity;
    return elapsed < DRAWER_GROW_MS && !prefersReducedMotion() ? Math.round(elapsed) : null;
  });
  const anchorStyle = { ...anchored, ...sizing.style, ...(growing !== null ? { "--ask-in-delay": `-${growing}ms` } : {}),
    // Where its right edge is, so the bill side panel can move it beside itself (controls.css).
    ...(docked && typeof sizing.style.right === "number" ? { "--ask-dock-right": `${sizing.style.right}px` } : {}) } as CSSProperties;
  // Preserve a saved title even when a deep link points beyond the first sidebar page.
  const threads = [
    ...store.all()
      // A chat with only an unsent draft is listed too, so the reader can go back to it (K-920).
      .filter(live => !live.hidden && (live.turns.length || live.saved || (live.id !== chatId && live.question.trim() && live.question !== live.prompt)) && !list.threads.some(row => row.id === live.threadId))
      .map(live => ({
        id: live.threadId ?? live.id,
        title: live.title ?? live.saved?.title ?? chatTitle(live.turns[0]?.question ?? live.question, live.subject?.title),
        pinned: live.pinned ?? live.saved?.pinned,
        // A turn still running has no as-of time yet and is the newest chat. A failed or stopped
        // turn that was never saved (K-854) has none either and goes after the saved chats.
        updatedAt: live.turns.at(-1)?.asOf ?? (live.turns.at(-1)?.running ? "\uffff" : ""),
        messageCount: live.turns.length * 2,
        workspaceId: null,
      })),
    ...list.threads.filter(row => !store.get(row.id)?.hidden).map(row => {
      const live = store.get(row.id);
      return { ...row, title: live?.title ?? storedTitle(row.title, live?.subject?.title), pinned: live?.pinned ?? row.pinned };
    }),
  // K-853: a chat open from a link that is not on the list's first page (one from Dec 12, say) sat
  // on top of today's. Every row takes the server's order: pinned first, then newest.
  ].sort(threadOrder);
  // The full view takes the page only as the About line shows it now.
  const lineContext = fullPage ? attachable() : sendContext({ shown, removed: subjectRemoved, current: shown });
  const fullHref = fullViewHref(chat.threadId ?? chat.id, lineContext.page ? lineContext : undefined);
  const content = (
      <DrawerView
        fullPage={fullPage}
        fullHref={fullHref}
        onExpand={onClose}
        queued={chat.queued}
        id={drawerId}
        state={sessionEnded ? "signed_out" : state}
        turns={sessionEnded ? [] : turns}
        question={question}
        suggestion={suggestion}
        busy={sessionEnded ? false : busy}
        signInHref={signInHref}
        origin={origin}
        signedIn={signedIn}
        overlay={(phone || narrow) && listShown}
        listShown={listShown}
        sidebarClosing={sidebarClosing}
        list={{ ...list, threads: sessionEnded ? [] : threads }}
        conversationId={chatId}
        activeThreadId={activeThreadId ?? chatId}
        onToggleList={toggleList}
        // Only a closing slide ends the sidebar; the opening slide's animationend must not close it.
        onSidebarEnd={sidebarClosing ? finishSidebarClose : undefined}
        onNewThread={newThread}
        onChooseThread={(threadId) => void chooseThread(threadId)}
        onMoreThreads={() => threadList.more()}
        onRetryThreads={() => threadList.retry()}
        onRenameThread={renameThread}
        onDeleteThread={deleteThread}
        onDeleteAllThreads={deleteAllThreads}
        onPinThread={pinThread}
        onSearchThreads={searchThreads}
        onDeleteThreadStart={deleteThreadStart}
        onUndoDeleteThread={undoDeleteThread}
        onQuestion={setQuestion}
        onRegenerate={() => void regenerate()}
        onEdit={startEdit}
        editing={editing}
        onCancelEdit={cancelEdit}
        onExport={exportChat}
        exportDisabled={turns.length === 0}
        helpOpen={helpOpen}
        onToggleHelp={toggleHelp}
        onCloseHelp={closeHelp}
        subject={subject}
        subjectRemoved={subjectRemoved}
        onRemoveSubject={removeSubject}
        modelPicker={
          viewer.saved && probe !== null && probe !== "unavailable"
            ? {
                choice: modelChoice,
                keyLabel: fill(PICKER_COPY.key, { provider: PROVIDER_NAMES[viewer.saved.provider] }),
                onChange: setModelChoice,
              }
            : null
        }
        onSubmit={(text, fromClick) => void submit(text, fromClick ?? false)}
        onStop={() => store.stop(chatId)}
        onClose={requestClose}
        onMinimize={!docked && !fullPage && onMinimize ? () => closeDialog(dialog.current, onMinimize) : undefined}
        onRetry={retry}
        onDownloadQuestion={downloadQuestion}
        onRunProposal={confirmProposalItem}
        onUndoProposal={(item, dropPositions) => undoConfirmedItem(item, fetch, dropPositions)}
        onDismissProposal={dismissProposal}
      />
  );
  if (fullPage) return <main className="ask-full">{content}</main>;
  const target = portalTarget();
  const node = (
    <dialog
      ref={dialog}
      id={drawerId}
      className="ask-drawer"
      style={anchorStyle}
      data-settled={settled ? "" : undefined}
      data-continue={growing !== null ? "" : undefined}
      data-dock={docked ? "" : undefined}
      data-narrow={narrow ? "" : undefined}
      aria-labelledby={`${drawerId}-title`}
      onKeyDownCapture={(event) => {
        // The rename field and the search field take their own Escape first (K-1027 review: in the
        // narrow overlay the search's Escape also closed the sidebar).
        if (event.key !== "Escape" || (event.target as Element).closest(".ask-chat-rename, .ask-chats-search")) return;
        const menu = dialog.current?.querySelector<HTMLElement>(".ask-chat-menu:popover-open");
        if (menu) {
          event.preventDefault(); event.stopPropagation(); menu.hidePopover();
          dialog.current?.querySelector<HTMLButtonElement>('[popovertarget="' + menu.id + '"]')?.focus({ preventScroll: true });
        } else if (helpOpen || editing || ((phone || narrow) && listShown)) {
          event.preventDefault(); event.stopPropagation();
          if (helpOpen) closeHelp();
          else if (editing) cancelEdit();
          else closePhoneSidebar();
        }
      }}
      onKeyDown={onKeyDown}
      onPointerDown={onPointerDown}
      onPointerMove={onPointerMove}
      onPointerUp={onPointerUp}
      onPointerCancel={onPointerCancel}
    >
      {content}
      {!phone ? <ResizeHandles sizing={sizing} /> : null}
    </dialog>
  );
  return target ? createPortal(node, target) : node;
}
