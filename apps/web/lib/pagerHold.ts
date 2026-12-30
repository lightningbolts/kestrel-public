"use client";
// The pager holds its place (K-474, decision 0526). A reader must be able to click Next, Next, Next
// (or Previous, a page number, First, Last) as fast as they like without the page or any control
// moving under the pointer. Pager links never scroll (scroll={false}), and the rows above the pager
// change height from page to page, so on a click the pager's row of links records where it sits on
// screen; once the next page has rendered, and before the browser paints it, the window scrolls by
// whatever the row moved, so the row is back exactly where it was. When the new page is shorter,
// the page keeps the old page's height until the reader leaves it, so the row can stay put.
//
// Clicks made while a page is still on its way are not lost: the router would see the same link
// again and do nothing, so three quick clicks on Next moved one page. Each such click is queued by
// its slot (Next, Previous, a page number) and replayed on the new page's link in that slot once
// the page is in place, so three clicks move three pages and the row never moves (K-474).

type Held = { key: string; top: number; at: number; queue: string[] };

let held: Held | null = null;
let carried: string[] | null = null;
/** The room this module last set under the footer's content, in pixels. */
let extra = 0;
let unbindRelease: (() => void) | null = null;

const HOLD = "--pager-hold";

/** The room under the footer's content (the CSS variable --pager-hold), in pixels. The variable
 * is read back, because the <head> toggle guard adds room the same way (K-675). */
function extraNow(): number {
  if (typeof document === "undefined") return extra;
  const read = document.documentElement?.style?.getPropertyValue;
  return typeof read === "function" ? parseFloat(read.call(document.documentElement.style, HOLD)) || 0 : extra;
}

function setExtra(px: number): void {
  if (px === extraNow()) return;
  extra = px;
  const style = document.documentElement.style;
  if (px > 0) style.setProperty(HOLD, `${px}px`);
  else style.removeProperty(HOLD);
}

/** The page's height without the added room. */
function ownHeight(): number {
  const doc = document.scrollingElement ?? document.documentElement;
  return doc.scrollHeight - extraNow();
}

function armScrollRelease(): void {
  if (unbindRelease || typeof window === "undefined" || typeof window.addEventListener !== "function") return;
  // As the reader scrolls up, give back the room the window no longer reaches into. It never grows
  // here and never shrinks past the window's bottom, so the page never jumps.
  const shrink = () => {
    if (held) return;
    const reach = Math.ceil(window.scrollY + window.innerHeight - ownHeight());
    setExtra(reach > 0 ? Math.min(extraNow(), reach) : 0);
    if (extraNow() === 0) unbindRelease?.();
  };
  window.addEventListener("scroll", shrink, { passive: true });
  unbindRelease = () => {
    window.removeEventListener("scroll", shrink);
    unbindRelease = null;
  };
}

const STALE_MS = 15_000;
// A click this soon after the last one, while its page has not arrived, waits its turn. Past this,
// a page that never arrived is given up on and the click goes through on its own.
const QUEUE_MS = 4_000;

/** A link's slot in the row: its screen reader name, or its text ("Next page", "Page 3"). */
export function slotOf(link: Element): string {
  return (link.getAttribute("aria-label") ?? link.textContent ?? "").trim();
}

/** The pager's identity on the page: its landmark name and its place among pagers so named. */
export function pagerKey(nav: Element): string {
  const label = nav.getAttribute("aria-label") ?? "";
  const same = [...document.querySelectorAll("nav.pager")].filter((n) => (n.getAttribute("aria-label") ?? "") === label);
  return `${label}#${same.indexOf(nav)}`;
}

/** On a pager link's click: remember where the pager's row of links sits, or queue the click. */
export function holdPager(link: Element, event?: { preventDefault(): void }): void {
  const nav = link.closest("nav.pager");
  const row = nav?.querySelector(".pager-links");
  if (!nav || !row) return;
  const key = pagerKey(nav);
  if (held && held.key === key && Date.now() - held.at < QUEUE_MS) {
    event?.preventDefault();
    held.queue.push(slotOf(link));
    return;
  }
  held = { key, top: row.getBoundingClientRect().top, at: Date.now(), queue: carried ?? [] };
  carried = null;
}

/** After the next page renders, before paint: put the row back where it was. */
export function restorePager(row: Element): void {
  if (!held) return;
  const nav = row.closest("nav.pager");
  if (!nav || pagerKey(nav) !== held.key) return;
  const mine = held;
  held = null;
  if (Date.now() - mine.at > STALE_MS) return;
  holdAt(row, mine.top);
  // Replay the next queued click on this page's link in the same slot. A slot that is now
  // disabled (the last page) or gone ends the queue.
  const [next, ...rest] = mine.queue;
  if (next === undefined) return;
  const link = [...row.querySelectorAll("a")].find((a) => slotOf(a) === next);
  if (!link) return;
  carried = rest;
  setTimeout(() => (link as HTMLElement).click(), 0);
}

/**
 * Put `el` back at `top` on screen, where it was before the page changed under it. The window must
 * be able to scroll by what it moved; a page too short for that gets exactly the room it lacks,
 * under the footer's content, so the footer stays where it was against the element. The pager's
 * row uses it, and so does the Versions rail beside "What changed" (K-719, DiffPlace).
 */
export function holdAt(el: Element, top: number): void {
  const moved = el.getBoundingClientRect().top - top;
  const lack = Math.ceil(window.scrollY + moved + window.innerHeight - ownHeight());
  setExtra(lack > 0 ? lack : 0);
  if (extraNow() > 0) armScrollRelease();
  if (moved !== 0) window.scrollBy({ left: 0, top: moved, behavior: "instant" as ScrollBehavior });
}

/** When the pager leaves the page, the page's height goes back to its own. */
export function releasePager(): void {
  unbindRelease?.();
  if (extraNow() === 0) return;
  setExtra(0);
}
