"use client";
// The one button behind Track and Follow, everywhere (decisions 0040 and 0993). Off, with one place
// to put the item, a press acts at once. Otherwise a press opens one themed menu (design spec section
// 4): the workspaces or lists as checks, what belongs to the item where it is on (its alert, its page
// in the workspace), and, when it can only be in one place, the row that takes it off. Everything a
// change adds is in that menu, so a press never adds, removes, or resizes anything on the page: both
// words share one cell, and the button keeps its width. Each change ends in a 2.2-second toast. A
// change the server holds back until the reader says yes (taking a bill off its last list deletes its
// positions, K-912) asks in the site's confirm dialog, naming what it deletes, and sends nothing
// until the yes.
//
// K-1228 (decision 0996): the button never waits for the server. A press shows at once and stays live;
// presses made while a change is on its way are kept, sent one at a time, and the last one wins. The
// button is not dimmed meanwhile, and its color and words ease from one state to the other.
import Link from "next/link";
import { Fragment, useEffect, useId, useLayoutEffect, useRef, useState } from "react";
import { placeMenu } from "@/lib/menuPlacement";
import { useHoverGlide } from "@/lib/glide";
import { useExitRef } from "@/lib/menuExit";
import { ConfirmDialog } from "@/components/ConfirmDialog";
import { GrowWhen } from "@/components/GrowList";
import { SwapLabel } from "@/components/SwapLabel";
import { Toast } from "@/components/Toast";

/** `fixed` is a check the reader's role may see and not change. */
export type PickItem = { key: string; label: string; checked: boolean; fixed?: boolean };
export type PickLink = { href: string; label: string };
const pickKeep = (i: PickItem | undefined) => (i ? { key: i.key, checked: i.checked } : {});
/** Every row of the menu, in order, for the arrow keys and the sliding highlight. */
const ROWS = '[role="menuitemcheckbox"], [role="menuitem"]';
export type PickGroup = { heading: string; items: PickItem[]; note?: string };
/** A held change's question (K-912): the line, what it deletes, the verb, and the confirmed retry. */
export type PickConfirm = { line: string; detail: string; action: string; run: () => Promise<PickResult> };
export type PickResult = { ok: boolean; message: string; key?: string; confirm?: PickConfirm };
/** One item's newest wish, and how to send it when it is not a plain press (a confirmed removal). */
type Ask = { checked: boolean; run?: () => Promise<PickResult> };
/** How long a mouse rests on the button before its menu is read ahead of the press. */
const REST_MS = 80;

export function PickButton({
  idle,
  active,
  what,
  groups,
  stop,
  links,
  details,
  onToggle,
  small = false,
  waiting,
  onOpen,
}: {
  /** "Track this bill" */
  idle: string;
  /** "Tracking" */
  active: string;
  /** "HB 1427", for screen readers. */
  what: string;
  groups: PickGroup[];
  /** "Unfollow": the row that takes the item out of the one place it can be. */
  stop: string;
  /** Pages for the places the item is in, by the checked keys. */
  links?: (on: string[]) => PickLink[];
  /** More rows under one place, such as the reader's alert there. */
  details?: (key: string, checked: boolean) => React.ReactNode;
  onToggle: (key: string, checked: boolean) => Promise<PickResult>;
  small?: boolean;
  /** Set while the groups have no names (a public page, K-919): the press loads them, and the menu
      opens once it has them, at its full size (K-1076). */
  waiting?: { failed: boolean; load: () => void; words?: string };
  /** The reader opened the menu and it already has its names. */
  onOpen?: () => void;
}) {
  // What the server has, as far as this button knows, and over it what the reader asked for since.
  const [kept, setState] = useState(groups);
  const [asked, setAsked] = useState<Record<string, boolean>>({});
  // New checks from the page (another member tracked or listed the bill and a live refresh
  // brought it, K-438) replace the shown ones (K-446). The page passes a new array each render, so
  // compare by what a reader sees: each item's key and check, and the names, which a public page's
  // menu gets only once it is open (K-919).
  const checks = JSON.stringify(groups.map((g) => g.items.map((i) => [i.key, i.checked])));
  const shape = checks + JSON.stringify(groups.map((g) => [g.heading, g.note, g.items.map((i) => [i.label, i.fixed])]));
  const [given, setGiven] = useState({ shape, checks });
  if (given.shape !== shape) {
    setGiven({ shape, checks });
    // Only names arrived: a check the reader changed since the page was read stays as they left it.
    setState((now) =>
      given.checks !== checks
        ? groups
        : groups.map((g, a) => ({ ...g, items: g.items.map((i, b) => ({ ...i, ...pickKeep(now[a]?.items[b]) })) })),
    );
  }
  const [open, setOpen] = useState(false);
  const [toast, setToast] = useState<{ n: number; text: string } | null>(null);
  // A held change waiting for the reader's yes (K-912); nothing is sent until they confirm.
  const [asking, setAsking] = useState<(PickConfirm & { item: PickItem }) | null>(null);
  const line = useRef<{ sending: string | null; next: Map<string, Ask> }>({ sending: null, next: new Map() });
  const root = useRef<HTMLDivElement>(null);
  const button = useRef<HTMLButtonElement>(null);
  // The menu fades out as it closes (K-473).
  const menu = useRef<HTMLDivElement>(null);
  const menuRef = useExitRef(menu);
  const menuId = useId();
  // One highlight slides between the items under the pointer or the keyboard (K-463).
  useHoverGlide(root, ROWS, ".pick-menu");

  useEffect(() => {
    if (!open) return;
    const close = (e: MouseEvent) => {
      if (!root.current?.contains(e.target as Node)) setOpen(false);
    };
    document.addEventListener("mousedown", close);
    return () => document.removeEventListener("mousedown", close);
  }, [open]);
  const state = kept.map((g) => ({ ...g, items: g.items.map((i) => ({ ...i, checked: asked[i.key] ?? i.checked })) }));
  const items = state.flatMap((g) => g.items);
  const checked = items.filter((i) => i.checked).map((i) => i.key);
  const on = checked.length > 0;
  // One place to put it, and nothing else to say: off, a press acts at once.
  const only = items.length === 1 && !items[0]!.fixed && state.every((g) => !g.note) ? items[0]! : undefined;
  const atOnce = only !== undefined && !on;
  // The menu never opens on a loading line and grows (K-1076): the button waits, and a load that
  // failed opens the menu to say so.
  const loading = open && waiting !== undefined && !waiting.failed && !atOnce;
  const showing = open && !loading;
  // Place the menu on the side with room before it paints, then focus its first choice, which is then
  // on screen without scrolling the page (design spec section 10).
  // A reader who tabbed away while the names loaded keeps their place (K-932).
  useLayoutEffect(() => {
    if (!showing) return;
    // In a scrolling box (a table, the search results) the menu floats over it, so no row grows.
    const place = () => placeMenu(button.current, root.current?.querySelector<HTMLElement>(".pick-menu"), Infinity, { float: true });
    place();
    if (root.current?.contains(document.activeElement)) root.current.querySelector<HTMLElement>(ROWS)?.focus({ preventScroll: true });
    if (typeof window === "undefined" || typeof window.addEventListener !== "function") return;
    // A floated menu stays by its button when what is around it scrolls; its own scroll moves nothing.
    const onScroll = (e: Event) => {
      if (!(e.target instanceof Element && e.target.closest(".pick-menu"))) place();
    };
    window.addEventListener("scroll", onScroll, true);
    window.addEventListener("resize", place);
    return () => {
      window.removeEventListener("scroll", onScroll, true);
      window.removeEventListener("resize", place);
    };
  }, [showing]);

  const pages = showing ? (links?.(checked) ?? []) : [];

  /** Set one item's check (and, after a click that made it, its key) in every group. */
  function mark(key: string, checked: boolean, next = key) {
    setState((gs) =>
      gs.map((g) => ({ ...g, items: g.items.map((i) => (i.key === key ? { ...i, key: next, checked } : i)) })),
    );
  }

  /** Show what the queue still has to send, over what the server has. */
  function show() {
    setAsked(Object.fromEntries([...line.current.next].map(([key, a]) => [key, a.checked])));
  }

  function ask(item: PickItem, want: Ask) {
    const q = line.current;
    const has = kept.flatMap((g) => g.items).find((i) => i.key === item.key)?.checked;
    // Pressed back before it was sent: there is nothing to send.
    if (q.sending !== item.key && want.checked === has) q.next.delete(item.key);
    else q.next.set(item.key, want);
    // The check flips at once and flips back on a refusal (decision 0493).
    show();
    if (q.sending === null) void send();
  }

  /** Send what the reader asked for, one change at a time, until the server has all of it. */
  async function send() {
    const q = line.current;
    for (let first = q.next.entries().next(); !first.done; first = q.next.entries().next()) {
      const [key, { checked, run }] = first.value;
      q.sending = key;
      const result = await (run ? run() : onToggle(key, checked)).catch(
        () => ({ ok: false, message: "Something went wrong. Try again." }) as PickResult,
      );
      // A click that made the workspace or the list renames the item, so the next click undoes it.
      const now = result.ok ? (result.key ?? key) : key;
      const later = q.next.get(key)!;
      q.next.delete(key);
      if (result.ok) mark(key, checked, now);
      // Pressed again meanwhile: that is sent next, unless a refusal left things as they now ask.
      const again = later.checked !== checked;
      if (again && result.ok) q.next.set(now, later);
      show();
      if (result.confirm) {
        // Nothing changed yet: the check goes back and the question asks (K-912).
        if (!again) {
          const item = kept.flatMap((g) => g.items).find((i) => i.key === key);
          setOpen(false);
          if (item) setAsking({ item: { ...item, checked: !checked }, ...result.confirm });
        }
      } else if (!again || !result.ok) setToast((t) => ({ n: (t?.n ?? 0) + 1, text: result.message }));
    }
    q.sending = null;
  }

  function toggle(item: PickItem) {
    if (item.fixed) return;
    setAsking(null);
    ask(item, { checked: !item.checked });
  }

  function press(e?: React.MouseEvent) {
    // The second click of a double click is not a press of its own: it would open the menu of what
    // the first click just turned on.
    if ((e?.detail ?? 0) > 1) return;
    if (atOnce) return toggle(only!);
    // Safari does not focus a clicked button, and the menu takes focus only from here.
    button.current?.focus?.({ preventScroll: true });
    // Only the reader asks for the names, by the press or by resting the mouse here first.
    if (!open) (waiting ? waiting.load : onOpen)?.();
    setOpen(!open);
  }

  // A mouse that rests on the button is about to open its menu, so the menu is read ahead and opens
  // with the press. Passing over a column of buttons reads nothing. The names are still drawn only in
  // the menu, once it is open (decision 0820).
  const rest = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);
  useEffect(() => () => clearTimeout(rest.current), []);
  const enter = (e: React.PointerEvent) => {
    clearTimeout(rest.current);
    if (e.pointerType === "mouse" && waiting && !atOnce && !open) rest.current = setTimeout(waiting.load, REST_MS);
  };

  function onKey(e: React.KeyboardEvent) {
    if (!open) return;
    const all = Array.from(root.current?.querySelectorAll<HTMLElement>(ROWS) ?? []);
    const at = all.indexOf(document.activeElement as HTMLElement);
    if (e.key === "Escape") {
      e.preventDefault();
      setOpen(false);
      button.current?.focus({ preventScroll: true });
    } else if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      const next = (at + (e.key === "ArrowDown" ? 1 : all.length - 1)) % Math.max(all.length, 1);
      all[next]?.focus();
    }
  }

  return (
    <div className={small ? "pick small" : "pick"} ref={root} onKeyDown={onKey}>
      <button
        ref={button}
        type="button"
        className={on ? "btn on" : small ? "btn" : "btn primary"}
        aria-haspopup={atOnce ? undefined : "menu"}
        aria-expanded={atOnce ? undefined : showing}
        aria-busy={loading || undefined}
        aria-controls={showing ? menuId : undefined}
        aria-label={`${on ? active : idle}: ${what}`}
        onClick={press}
        onPointerEnter={enter}
        onPointerLeave={() => clearTimeout(rest.current)}
      >
        <SwapLabel words={[idle, `✓ ${active}`]} shown={on ? `✓ ${active}` : idle} />
      </button>
      {loading ? (
        <span className="sr-only" role="status">
          Loading {(waiting?.words ?? "Your lists").replace(/^Y/, "y")}
        </span>
      ) : null}
      {showing && !atOnce ? (
        <div ref={menuRef} className="pick-menu" role="menu" id={menuId} aria-label={`${on ? active : idle}: ${what}`}>
          {waiting ? (
            <p className="pick-note" role="status">
              {waiting.words ?? "Your lists"} did not load. Close this menu and open it again.
            </p>
          ) : null}
          {(waiting || only ? [] : state).map((g) => (
            <div key={g.heading} role="group" aria-label={g.heading}>
              <div className="pick-head">{g.heading}</div>
              {g.items.map((i) => (
                <Fragment key={i.key}>
                <button
                  type="button"
                  role="menuitemcheckbox"
                  aria-checked={i.checked}
                  aria-disabled={i.fixed || undefined}
                  onClick={() => toggle(i)}
                >
                  {i.label}
                </button>
                {details ? <GrowWhen>{details(i.key, i.checked)}</GrowWhen> : null}
                </Fragment>
              ))}
              {g.note ? <p className="pick-note">{g.note}</p> : null}
            </div>
          ))}
          {!waiting && only && details ? <GrowWhen>{details(only.key, only.checked)}</GrowWhen> : null}
          {!waiting && (pages.length > 0 || only) ? (
            <div role="group" aria-label="More" className="pick-more">
              {pages.map((l) => (
                <Link key={l.href} role="menuitem" href={l.href} prefetch={false}>
                  {l.label}
                </Link>
              ))}
              {only ? (
                <button
                  type="button"
                  role="menuitem"
                  onClick={() => {
                    setOpen(false);
                    button.current?.focus?.({ preventScroll: true });
                    toggle(only);
                  }}
                >
                  {stop}
                </button>
              ) : null}
            </div>
          ) : null}
        </div>
      ) : null}
      {asking ? (
        <ConfirmDialog
          title={asking.line}
          detail={asking.detail}
          action={asking.action}
          onConfirm={() => ask(asking.item, { checked: !asking.item.checked, run: asking.run })}
          onClose={() => setAsking(null)}
        />
      ) : null}
      {toast ? <Toast key={toast.n} message={toast.text} /> : null}
    </div>
  );
}
