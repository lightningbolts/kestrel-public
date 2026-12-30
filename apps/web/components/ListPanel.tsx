"use client";
// The list beside a filter form, and what shows while a search or a filter loads it (K-1035, decision
// 0906). The old rows stay in place, dimmed; after a short wait global search's spinner shows in the
// search field, or beside the filter that was changed; the new rows ease in. An answer inside the wait
// shows none of it. The sign is drawn over the page, so nothing on it moves, and reduced motion leaves
// a still ring. test/k1031-options-check.test.ts fails on a filter form without these parts.
import { useCallback, useEffect, useLayoutEffect, useRef, useState, useTransition, type HTMLAttributes } from "react";
import { createPortal } from "react-dom";
import { PICKER_COPY } from "@/lib/connections/copy";
import { SearchSpinner } from "./Searching";

/** How long an answer may take before anything shows. bills.css waits as long before it dims. */
export const SIGN_WAIT_MS = 150;
const SIGN = 14;
const GAP = 8;

type Spot = { left: number; top: number };

const boxOf = (el: Element | null | undefined): DOMRect | null => {
  const r = el?.getBoundingClientRect();
  return r && r.width > 0 && r.height > 0 ? r : null;
};

/** What the reader used: its place among a filter group's children, since an option leaves the page
 *  as its menu closes, and a menu can be drawn again while its choice loads. */
type Used = { group: Element; at: number } | null;

function usedBy(target: Element): Used {
  const group = target.closest(".field, .tool, .filter-row, .menu-form, .view-switch, .topic-filter-field");
  if (!group || group === target) return null;
  let control = target;
  while (control.parentElement && control.parentElement !== group) control = control.parentElement;
  // The search field, and the button beside it, show the sign in the field.
  if (control.matches("input[type=search]") || control.querySelector("input[type=search]")) return null;
  return { group, at: [...group.children].indexOf(control) };
}

/** Inside the search field, at its end, clear of the field's own cross. bills.css keeps the words out of that space. */
function inField(root: Element): Spot | null {
  const input = [...root.querySelectorAll<HTMLInputElement>('[role="search"] input, .bill-search input')].find(
    (i) => (i.type === "text" || i.type === "search") && !i.closest(".sel, .field"),
  );
  const r = boxOf(input);
  if (!input || !r) return null;
  const end = input.type === "search" && input.value ? 40 : 14;
  return { left: r.right - end - SIGN, top: r.top + (r.height - SIGN) / 2 };
}

/** Beside the control the reader used: on its label's line, or after it when the line has room. */
function byControl({ group, at }: NonNullable<Used>, root: Element): Spot | null {
  const control = group.isConnected ? group.children[at] : null;
  const c = boxOf(control);
  if (!control || !c) return null;
  const label = control.previousElementSibling;
  const l = label?.matches(".label, .label-inline") ? boxOf(label) : null;
  if (label && l && l.bottom <= c.top + 2) {
    // The words may be narrower than the label's box.
    const words = document.createRange();
    words.selectNodeContents(label);
    return { left: Math.min(words.getBoundingClientRect().right + GAP, c.right - SIGN), top: l.top + (l.height - SIGN) / 2 };
  }
  // After the control, unless that touches another control or label, or the page's edge.
  const left = c.right + GAP;
  const top = c.top + (c.height - SIGN) / 2;
  const taken = [...root.querySelectorAll("a, button, input, .label, .label-inline")].some((el) => {
    const r = boxOf(el);
    return r && r.left < left + SIGN + GAP && r.right > left && r.top < top + SIGN && r.bottom > top;
  });
  return taken || left + SIGN + GAP > document.documentElement.clientWidth ? null : { left, top };
}

/** A menu that takes several choices stays open, and may stand over its own label. */
const covered = ({ left, top }: Spot) =>
  !!document.elementFromPoint(left + SIGN / 2, top + SIGN / 2)?.closest('[role="listbox"], [role="dialog"]');

/** 0 while nothing loads; otherwise which load this is, so a second one during the first is seen. */
export type Loading = number;

/** The transition a filter form loads its list in. Each `load` counts, so the sign follows the newest. */
export function useListLoad(): [Loading, (run: () => void) => void] {
  const [turn, setTurn] = useState(1);
  const [pending, start] = useTransition();
  const load = useCallback((run: () => void) => {
    setTurn((t) => t + 1);
    start(run);
  }, []);
  return [pending ? turn : 0, load];
}

/** `slow` once a load has lasted past the wait; `fresh` for a moment after such a load ends. */
export function useLoadState(pending: Loading): { slow: boolean; fresh: boolean } {
  const busy = pending > 0;
  const [late, setLate] = useState(false);
  const [fresh, setFresh] = useState(false);
  const wasSlow = useRef(false);
  const slow = busy && late;
  useEffect(() => {
    if (!busy) return;
    const timer = setTimeout(() => setLate(true), SIGN_WAIT_MS);
    return () => {
      clearTimeout(timer);
      setLate(false);
    };
  }, [busy]);
  useLayoutEffect(() => {
    if (slow) wasSlow.current = true;
    else if (!busy && wasSlow.current) {
      wasSlow.current = false;
      setFresh(true);
    }
  }, [slow, busy]);
  useEffect(() => {
    if (!fresh) return;
    const timer = setTimeout(() => setFresh(false), 300);
    return () => clearTimeout(timer);
  }, [fresh]);
  return { slow, fresh };
}

/**
 * The spinner and the spoken word for a list that is loading. It reads which control the reader used
 * among its siblings, so a form names nothing. ListPanel draws it; a toolbar with no panel of its
 * own (the workspace folder's) draws it alone.
 */
export function SearchingSign({ pending, scope }: { pending: Loading; /** Where its controls are, when they are not its siblings: the nearest such ancestor (InPlace). */ scope?: string }) {
  const { slow } = useLoadState(pending);
  const here = useRef<HTMLSpanElement>(null);
  const rootOf = useCallback(() => (scope ? here.current?.closest(scope) : here.current?.parentElement) ?? null, [scope]);
  const used = useRef<Used>(null);
  // The control that started the load on its way. Opening another menu meanwhile does not move the sign.
  const starter = useRef<Used>(null);
  const [spot, setSpot] = useState<Spot | null>(null);
  useEffect(() => {
    // A field typed in and then left loads as it is left, after the next control was pressed.
    let typed: Element | null = null;
    const note = (e: Event) => {
      const el = e.target;
      if (!(el instanceof Element) || !rootOf()?.contains(el)) return;
      if (e.type === "focusout" && el !== typed) return;
      typed = e.type === "input" ? el : e.type === "focusout" ? null : typed;
      used.current = usedBy(el);
    };
    const kinds = ["pointerdown", "click", "keydown", "input", "change", "focusout"] as const;
    for (const k of kinds) document.addEventListener(k, note, true);
    return () => {
      for (const k of kinds) document.removeEventListener(k, note, true);
    };
  }, [rootOf]);
  useLayoutEffect(() => {
    if (pending) starter.current = used.current;
  }, [pending]);
  useLayoutEffect(() => {
    const root = rootOf();
    if (!slow || !root) return;
    const place = () => {
      const by = starter.current && byControl(starter.current, root);
      const at = by && !covered(by) ? by : inField(root) ?? by;
      setSpot(at ? { left: at.left + window.scrollX, top: at.top + window.scrollY } : null);
    };
    place();
    window.addEventListener("resize", place);
    return () => window.removeEventListener("resize", place);
  }, [slow, pending, rootOf]);
  return (
    <>
      <span ref={here} className="sr-only" role="status" data-slow={slow ? "" : undefined}>{slow ? PICKER_COPY.searching : ""}</span>
      {slow && spot ? createPortal(<span className="list-searching" style={spot}><SearchSpinner /></span>, document.body) : null}
    </>
  );
}

type Props = HTMLAttributes<HTMLElement> & { /** From useListLoad: a search, a filter or a sort is loading this list. */ pending: Loading };

export function ListPanel({ pending, id, children, ...rest }: Props) {
  const { slow, fresh } = useLoadState(pending);
  return (
    <>
      <section id={id} className="list-panel" {...rest} aria-busy={pending > 0 || undefined} data-slow={slow ? "" : undefined} data-fresh={fresh ? "" : undefined}>
        {children}
      </section>
      <SearchingSign pending={pending} />
    </>
  );
}
