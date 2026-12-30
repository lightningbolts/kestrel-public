"use client";
// A one-line toast for a finished form action, gone after 2.2 seconds (design spec section 4). A page
// shows one from ?done= after a no-script redirect; an in-place action (K-435, decision 0493) calls
// showToast, and the one ToastHost in the root layout shows it, so the toast outlives the form that
// sent it (a removed row's form unmounts as the list refreshes).
//
// K-921 (decision 0822): an actionable toast may name one action, such as copying a link. Because the
// reader must have time to notice and reach the action, that toast stays 4.5 seconds instead of 2.2
// and pauses its clock while the pointer is over it or keyboard focus is inside it. Plain toasts keep
// the 2.2-second lifetime. A failed action leaves the toast on screen so the reader can try again.
//
// K-1030 (decision 0901): the toast moves like the rest of the site. It rises 8 px and fades in on
// --ease (a CSS animation, so a page toast painted by the server rises without waiting for scripts),
// and reverses a little faster on its way out; it unmounts only when that exit ends, with a timer
// fallback. The reading time starts once it is fully shown. A second toast keeps the one surface:
// the words cross-fade and the width eases from the old message's to the new one's, and a toast that
// arrives during an exit turns it round from where it is. Every <Toast> mounted after hydration
// hands its words to the one host, so client components share that surface too.
import {
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
  useSyncExternalStore,
  type FocusEvent,
  type TransitionEvent,
} from "react";
import { copyToClipboard } from "@/lib/assistant/client/clipboard";

/** A plain toast's lifetime (design spec section 4, Toast). */
export const TOAST_MS = 2200;
/** An actionable toast's lifetime, a documented exception to the 2.2-second rule (decision 0822). */
export const TOAST_ACTION_MS = 4500;
/** The rise and fade in, and the cross-fade of a replaced message (controls.css, K-1030). */
export const TOAST_ENTER_MS = 180;
/** The fade and drop out, a little faster than the way in. */
export const TOAST_EXIT_MS = 140;
/** How long past a transition's end the timer fallback waits for a transitionend that never came. */
export const TOAST_SLACK_MS = 80;

export type ToastAction = {
  label: string;
  onAction: () => void | Promise<void>;
};

export type ToastOptions = { action?: ToastAction };

// Each line keeps its own action, so a line's Undo stays drawn until that line is replaced, never
// a frame earlier when the next message's props arrive.
type Item = { k: number; text: string; label?: string; act?: ToastAction; old?: boolean };
type Stage = "enter" | "read" | "exit" | "gone";

/** Reduced motion: nothing moves, so nothing waits for a transition. */
function still(): boolean {
  return typeof window !== "undefined" && Boolean(window.matchMedia?.("(prefers-reduced-motion: reduce)").matches);
}

// Going Back must not show an old page toast again (K-1030). A page toast takes its ?done= (or
// ?toast=) out of the address and marks its own history entry with its words. After a Back or
// Forward, and until the reader next presses a key or a pointer, a Toast with those words in that
// entry is the router's cached page replaying it and stays quiet, however long the page takes to
// restore. An in-place confirmation always follows a key or a pointer, so it is never held back.
const PAGE_KEYS = ["done", "toast"];
let restoring = false;
if (typeof window !== "undefined") {
  window.addEventListener("popstate", () => (restoring = true));
  for (const type of ["pointerdown", "keydown"]) window.addEventListener(type, () => (restoring = false), true);
}

function markPage(text: string): void {
  if (typeof window === "undefined") return;
  const url = new URL(window.location.href);
  if (!PAGE_KEYS.some((k) => url.searchParams.has(k))) return;
  for (const k of PAGE_KEYS) url.searchParams.delete(k);
  const state = (window.history.state ?? {}) as Record<string, unknown>;
  window.history.replaceState({ ...state, kToast: text }, "", url.pathname + url.search + url.hash);
}

function seenBefore(text: string): boolean {
  if (typeof window === "undefined" || !restoring) return false;
  return (window.history.state as { kToast?: unknown } | null)?.kToast === text;
}

/**
 * The toast's one surface. The host keeps it mounted from the first message to the end of the last
 * one's exit; `seq` tells a repeat of the same words from a re-render.
 */
export function ToastSurface({
  message,
  action,
  onDone,
  seq = 0,
  page = false,
}: {
  message: string | undefined;
  action?: ToastAction | null;
  onDone?: () => void;
  seq?: number;
  page?: boolean;
}) {
  const [items, setItems] = useState<Item[]>(() => (message ? [{ k: 0, text: message, label: action?.label, act: action ?? undefined }] : []));
  const [out, setOut] = useState(false);
  const [pending, setPending] = useState(false);
  // The same words again while fully shown: the whole toast dips 4 px and comes back. The value
  // alternates and is never cleared, so changing it starts the nudge and never replays the rise.
  const [nudge, setNudge] = useState<"a" | "b" | undefined>(undefined);
  const surfaceRef = useRef<HTMLDivElement | null>(null);
  const actionRef = useRef(action);
  const doneRef = useRef(onDone);
  const timerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const swapRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const stageRef = useRef<Stage>("gone");
  const genRef = useRef(0);
  const remainingRef = useRef(TOAST_MS);
  const deadlineRef = useRef(0);
  const pausedRef = useRef(false);
  const hoverRef = useRef(false);
  const focusRef = useRef(false);
  const pendingRef = useRef(false);
  const fromRef = useRef<{ surface: number; height: number; item: number } | null>(null);
  const keyRef = useRef(0);
  const firstRef = useRef(true);
  // The box itself is fully shown: its rise or turn-round has ended and no exit has begun. A swap
  // of words on a solid box restarts the clock but leaves the box solid.
  const solidRef = useRef(false);
  actionRef.current = action;
  doneRef.current = onDone;

  const actionable = Boolean(action);
  const lifetime = () => (actionRef.current ? TOAST_ACTION_MS : TOAST_MS);
  // Hover and focus hold only a toast that has an action; a pending action always holds it.
  const held = () => pendingRef.current || (Boolean(actionRef.current) && (hoverRef.current || focusRef.current));

  const clear = () => {
    if (timerRef.current) clearTimeout(timerRef.current);
    timerRef.current = null;
  };
  const after = (ms: number, fn: () => void) => {
    clear();
    timerRef.current = setTimeout(() => {
      timerRef.current = null;
      fn();
    }, ms);
  };

  // Drop the faded words and hand the width back to the content.
  const settle = () => {
    if (swapRef.current) clearTimeout(swapRef.current);
    swapRef.current = null;
    const el = surfaceRef.current;
    if (el) {
      el.style.width = "";
      el.style.height = "";
      for (const node of el.querySelectorAll<HTMLElement>(".toast-item")) node.style.width = "";
    }
    setItems((prev) => {
      const kept = prev.filter((i) => !i.old);
      return kept.length === prev.length ? prev : kept;
    });
  };

  const finish = () => {
    clear();
    if (swapRef.current) clearTimeout(swapRef.current);
    swapRef.current = null;
    if (stageRef.current === "gone") return;
    stageRef.current = "gone";
    setItems([]);
    setOut(false);
    doneRef.current?.();
  };

  const arm = (ms: number) => {
    pausedRef.current = false;
    deadlineRef.current = Date.now() + ms;
    after(ms, beginExit);
  };

  function beginExit() {
    if (stageRef.current === "exit" || stageRef.current === "gone") return;
    stageRef.current = "exit";
    solidRef.current = false;
    setOut(true);
    after(still() ? 0 : TOAST_EXIT_MS + TOAST_SLACK_MS, finish);
  }

  // Fully shown: the reading time starts now, unless the reader is already holding the toast.
  const startReading = () => {
    stageRef.current = "read";
    solidRef.current = true;
    if (held()) {
      pausedRef.current = true;
      return;
    }
    arm(remainingRef.current);
  };

  const enter = (ms: number) => {
    stageRef.current = "enter";
    setOut(false);
    after(still() ? 0 : ms, startReading);
  };

  const pause = () => {
    pausedRef.current = true;
    if (stageRef.current === "read" && timerRef.current) {
      clear();
      remainingRef.current = Math.max(0, deadlineRef.current - Date.now());
    }
  };

  const resumeIfFree = () => {
    if (held() || stageRef.current !== "read" || !pausedRef.current) return;
    arm(remainingRef.current);
  };

  useEffect(() => {
    const was = stageRef.current;
    genRef.current += 1;
    pendingRef.current = false;
    setPending(false);
    remainingRef.current = actionable ? TOAST_ACTION_MS : TOAST_MS;
    if (!message) {
      if (was === "enter" || was === "read") beginExit();
      return;
    }
    const first = firstRef.current;
    firstRef.current = false;
    if (was === "gone") {
      // A first message, or one after the last exit ended: the surface mounts and rises (the CSS
      // animation of a new .toast; the server's render already carries the first message).
      if (page) markPage(message);
      if (!first) {
        keyRef.current += 1;
        setItems([{ k: keyRef.current, text: message, label: action?.label, act: action ?? undefined }]);
      }
      enter(TOAST_ENTER_MS);
      return;
    }
    // A replacement on the one surface: note the old size before the new words are drawn.
    const el = surfaceRef.current;
    const cur = el?.querySelector<HTMLElement>(".toast-item:not([data-old])");
    if (el && cur) {
      const box = el.getBoundingClientRect();
      fromRef.current = { surface: box.width, height: box.height, item: cur.getBoundingClientRect().width };
    } else fromRef.current = null;
    // The words fade on their own only over a box that is fully shown. While the box is still
    // rising or turning round, new words arrive with the box, so they never dim as it turns solid.
    const solid = solidRef.current;
    keyRef.current += 1;
    const k = keyRef.current;
    const now = items.find((i) => !i.old);
    const again = now?.text === message && now?.label === action?.label;
    const next: Item = { k, text: message, label: action?.label, act: action ?? undefined };
    // New words cross-fade over the old; the same words again are a new line (a screen reader hears
    // it again) with the 4 px nudge of the whole toast.
    setItems(again || !now || !solid ? [next] : [{ ...now, old: true }, next]);
    if (again && solid) setNudge((v) => (v === "a" ? "b" : "a"));
    if (swapRef.current) clearTimeout(swapRef.current);
    swapRef.current = setTimeout(settle, still() ? 0 : TOAST_ENTER_MS + TOAST_SLACK_MS);
    enter(TOAST_ENTER_MS);
    // `actionable` and `seq` are the facts that change the clock; the action's identity does not.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [message, actionable, seq]);

  useEffect(
    () => () => {
      clear();
      if (swapRef.current) clearTimeout(swapRef.current);
      stageRef.current = "gone";
    },
    [],
  );

  // The size eases from the old message's to the new one's: the width, and the height when a
  // shorter line replaces a taller one (an action's 44 px button), so the old words fade unclipped.
  const current = items.find((i) => !i.old)?.k;
  useLayoutEffect(() => {
    const from = fromRef.current;
    fromRef.current = null;
    const el = surfaceRef.current;
    if (!from || !el || still()) return;
    const cur = el.querySelector<HTMLElement>(".toast-item:not([data-old])");
    const old = el.querySelector<HTMLElement>(".toast-item[data-old]");
    if (old) old.style.width = `${from.item}px`;
    el.style.width = "";
    el.style.height = "";
    const box = el.getBoundingClientRect();
    const wide = Math.abs(box.width - from.surface) >= 1;
    const tall = Math.abs(box.height - from.height) >= 1;
    if (!cur || (!wide && !tall)) return;
    cur.style.width = `${cur.getBoundingClientRect().width}px`;
    // Only the size starts from the old one; a rise or a turn-round already under way goes on.
    el.style.transitionProperty = "opacity, translate";
    el.style.width = `${from.surface}px`;
    el.style.height = `${from.height}px`;
    void el.offsetWidth;
    el.style.transitionProperty = "";
    el.style.width = `${box.width}px`;
    el.style.height = `${box.height}px`;
  }, [current]);

  const runAction = async () => {
    const currentAction = actionRef.current;
    if (!currentAction || pendingRef.current || stageRef.current === "exit" || stageRef.current === "gone") return;
    const gen = genRef.current;
    pendingRef.current = true;
    setPending(true);
    // A pending action suspends the clock independently of hover and focus: a slow promise must
    // not expire the toast before it settles (K-921 review).
    pause();
    try {
      const result = currentAction.onAction();
      if (result && typeof (result as Promise<void>).then === "function") await result;
      // The action may have shown its own toast (Undo says "Restored"); that one keeps its time.
      if (genRef.current !== gen) return;
      pendingRef.current = false;
      setPending(false);
      beginExit();
    } catch {
      if (genRef.current !== gen) return;
      // Keep the toast open with the full retry interval, ready to try again.
      pendingRef.current = false;
      setPending(false);
      remainingRef.current = TOAST_ACTION_MS;
      if (stageRef.current === "read" && !hoverRef.current && !focusRef.current) arm(TOAST_ACTION_MS);
      else pausedRef.current = true;
    }
  };

  // Hovering or focusing an actionable toast on its way out brings it back, with its full time.
  const hold = () => {
    if (!actionRef.current) return;
    if (stageRef.current === "exit") {
      remainingRef.current = lifetime();
      enter(TOAST_ENTER_MS);
    }
    pause();
  };

  // The flags always follow the pointer and focus, so a hold ends when an action's toast is
  // replaced by a plain one (Undo's "Restored") even though no action is there to be left.
  const onEnter = () => {
    hoverRef.current = true;
    hold();
  };

  const onLeave = () => {
    hoverRef.current = false;
    resumeIfFree();
  };

  const onFocus = () => {
    focusRef.current = true;
    hold();
  };

  const onBlur = (e: FocusEvent<HTMLDivElement>) => {
    if (!e.currentTarget.contains(e.relatedTarget as Node | null)) {
      focusRef.current = false;
      resumeIfFree();
    }
  };

  const onTransitionEnd = (e: TransitionEvent<HTMLDivElement>) => {
    if (e.target === e.currentTarget && e.propertyName === "opacity" && stageRef.current === "exit") finish();
  };

  if (items.length === 0) return null;
  return (
    <div
      ref={surfaceRef}
      className="toast"
      // The host announces through its own live region, mounted empty and kept (ToastHost); a
      // page's server-rendered toast is the status itself.
      role={page ? "status" : undefined}
      data-phase={out ? "out" : undefined}
      data-again={nudge}
      data-actionable={actionable ? "" : undefined}
      onPointerEnter={onEnter}
      onPointerLeave={onLeave}
      onMouseEnter={onEnter}
      onMouseLeave={onLeave}
      onFocus={onFocus}
      onBlur={onBlur}
      onTransitionEnd={onTransitionEnd}
    >
      {items.map((item) =>
        item.old ? (
          <span key={item.k} className="toast-item" data-old="" aria-hidden="true" inert>
            <span>{item.text}</span>
            {item.label ? (
              <span className="toast-action js-only">{item.label}</span>
            ) : null}
          </span>
        ) : (
          <span key={item.k} className="toast-item">
            <span>{item.text}</span>
            {item.act ? (
              <button type="button" className="toast-action js-only" disabled={pending} onClick={() => void runAction()}>
                {item.act.label}
              </button>
            ) : null}
          </span>
        ),
      )}
    </div>
  );
}

const noSubscribe = () => () => undefined;

/**
 * A toast from a page or a component. The server's render (a page's ?done= after a no-script
 * redirect) is its own surface, readable with scripts off. Once hydrated it is the one surface
 * until it has gone: it claims the host, so a toast shown meanwhile replaces its words on the same
 * box instead of stacking a second one, then hands back. A Toast mounted after hydration hands its
 * words to the host.
 */
export function Toast({
  message,
  action,
  onDone,
}: {
  message: string | undefined;
  action?: ToastAction | null;
  onDone?: () => void;
}) {
  const serverPass = useSyncExternalStore(noSubscribe, () => false, () => true);
  const [own] = useState(serverPass && Boolean(message));
  const [live, setLive] = useState(own);
  const shown = useSyncExternalStore(subscribe, toastNow, () => null);
  const firstRef = useRef(own);
  useEffect(() => {
    if (!own) return;
    setClaim(true);
    return () => setClaim(false);
  }, [own]);
  useEffect(() => {
    // The server's message is already on screen; a later message (a soft navigation) goes to the host.
    if (firstRef.current) {
      firstRef.current = false;
      if (message) markPage(message);
      return;
    }
    if (!message || seenBefore(message)) return;
    markPage(message);
    showToast(message, action ? { action } : undefined);
    // A keyed Toast that mounts again repeats its words; the action's identity does not count.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [message]);
  if (!own || !live) return null;
  const words = shown ?? { n: 0, text: message as string, action: action ?? undefined };
  return (
    <ToastSurface
      message={words.text}
      action={words.action}
      seq={words.n}
      onDone={() => {
        setLive(false);
        setClaim(false);
        if (shown) dismissToast(shown.n);
        onDone?.();
      }}
      page
    />
  );
}

type Shown = { n: number; text: string; action?: ToastAction } | null;
let current: Shown = null;
const listeners = new Set<() => void>();
// What the host's live region says last: every toast, and announce()'s words that show no toast.
type Said = { n: number; text: string; toast: boolean } | null;
let said: Said = null;
// A server-rendered page toast is showing and takes the host's messages (Toast, above).
let claimed = false;
const emit = () => {
  for (const l of listeners) l();
};

/** Show `text` in the page's toast; a second call replaces the first and restarts its time. */
export function showToast(text: string, options?: ToastOptions): void {
  const action = options?.action;
  const n = (current?.n ?? 0) + 1;
  current = action ? { n, text, action } : { n, text };
  said = { n: (said?.n ?? 0) + 1, text, toast: true };
  emit();
}

/**
 * Say `text` to a screen reader without a toast, through the host's polite live region: a button
 * whose fixed accessible name hides its own Copied (AssistantSetup's copy buttons).
 */
export function announce(text: string): void {
  said = { n: (said?.n ?? 0) + 1, text, toast: false };
  emit();
}

function dismissToast(n: number): void {
  if (current?.n !== n) return;
  current = null;
  emit();
}

function setClaim(on: boolean): void {
  if (claimed === on) return;
  claimed = on;
  emit();
}

/** The toast an in-place action asked for, or null. For tests and the host. */
export function toastNow(): Shown {
  return current;
}

/** What the live region says last, or null. For tests. */
export function spokenNow(): Said {
  return said;
}

function subscribe(l: () => void): () => void {
  listeners.add(l);
  return () => listeners.delete(l);
}

const claimNow = () => claimed;

export function ToastHost() {
  const shown = useSyncExternalStore(subscribe, toastNow, () => null);
  const page = useSyncExternalStore(subscribe, claimNow, () => false);
  const words = useSyncExternalStore(subscribe, spokenNow, () => null);
  // A page toast's own surface is its status; the host speaks only for what it shows.
  const speak = words && !(words.toast && page) ? words : null;
  return (
    <>
      {/* Mounted empty and kept, so each new line in it is announced, the same words too. */}
      <div className="sr-only" role="status" aria-live="polite">
        {speak ? <span key={speak.n}>{speak.text}</span> : null}
      </div>
      {/* One surface for every message: no key, so a replacement cross-fades instead of remounting. */}
      {shown && !page ? (
        <ToastSurface message={shown.text} action={shown.action} seq={shown.n} onDone={() => dismissToast(shown.n)} />
      ) : null}
    </>
  );
}

/**
 * A quiet one-click copy control for a short value such as an email address or phone number.
 * It uses the shared clipboard helper (with its hidden-textarea fallback) and confirms in the toast.
 */
export function CopyButton({
  text,
  label,
  done,
  className = "btn link small",
}: {
  text: string;
  label: string;
  done: string;
  className?: string;
}) {
  return (
    <button
      type="button"
      className={`${className} js-only copy-btn`}
      onClick={async () => {
        const copied = await copyToClipboard(text);
        showToast(copied ? done : "Could not copy to the clipboard");
      }}
    >
      {label}
    </button>
  );
}
