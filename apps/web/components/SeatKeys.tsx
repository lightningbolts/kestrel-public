"use client";
// The small client script behind the seat chart and the district map (spec section 15; design
// spec section 5): hovering or focusing a seat shows a bubble beside it with the member, party
// and district, and on a vote their position; clicking a seat or pressing Enter on it opens the
// member in the side panel (design spec section 5); arrow keys, Home, and End move between seats, and Esc hides the bubble. The
// server draws every seat as a focusable, labeled SVG element (lib/seats seatData), so Tab
// reaches each one and the label reads without this script. The bubble is positioned over the
// chart, never in the flow, so showing it moves nothing else on the page.
//
// With scripts on, the chart is one Tab stop, not one per seat (K-198): Tab lands on the last seat
// the reader was on (the first at the start), the arrow keys move inside, and the next Tab leaves.
// A 435-seat House took 435 presses to get past. With scripts off, every seat stays a Tab stop,
// since there are no arrow keys without the script.
import {
  useId,
  useLayoutEffect,
  useRef,
  useState,
  type FocusEvent,
  type KeyboardEvent,
  type MouseEvent,
  type ReactNode,
} from "react";
import { nextSeat, placeBubble } from "@/lib/seats";
import { useOptionalSidePanel } from "./SidePanel";
import { useSoftNav } from "@/lib/softNav";

type Shown = { el: Element; who: string; suffix: string; party: string; detail: string; href: string | null };

function seatOf(target: EventTarget | null): Element | null {
  return target instanceof Element ? target.closest("[data-seat]") : null;
}

function read(el: Element): Shown {
  return {
    el,
    who: el.getAttribute("data-who") ?? el.getAttribute("aria-label") ?? "",
    suffix: el.getAttribute("data-suffix") ?? "",
    party: el.getAttribute("data-party") ?? "",
    detail: el.getAttribute("data-detail") ?? "",
    href: el.getAttribute("data-href"),
  };
}

export function SeatKeys({ label, children }: { label: string; children: ReactNode }) {
  const ref = useRef<HTMLDivElement>(null);
  const bubble = useRef<HTMLDivElement>(null);
  const hintId = useId();
  const [shown, setShown] = useState<Shown | null>(null);
  const [caption, setCaption] = useState("");
  const panel = useOptionalSidePanel();
  const nav = useSoftNav();

  // Place the bubble after it renders, before the browser paints, so it never shows unplaced.
  useLayoutEffect(() => {
    const b = bubble.current;
    const box = ref.current;
    if (!shown || !b || !box) return;
    const c = box.getBoundingClientRect();
    const d = shown.el.getBoundingClientRect();
    const at = placeBubble(
      { left: d.left - c.left, top: d.top - c.top, width: d.width, height: d.height },
      { width: b.offsetWidth, height: b.offsetHeight },
      { width: c.width, height: c.height },
    );
    b.style.left = `${at.left}px`;
    b.style.top = `${at.top}px`;
    b.style.setProperty("--pointer", `${at.pointer}px`);
    b.dataset.side = at.side;
  }, [shown]);

  function seats(): Element[] {
    return Array.from(ref.current?.querySelectorAll("[data-seat]") ?? []);
  }

  // One Tab stop (a roving tabindex): the seat the reader was last on, or the first. Run after every
  // render, since a new legislature or color order draws seats the server marked tabindex 0.
  const roving = useRef<Element | null>(null);
  useLayoutEffect(() => {
    const list = seats();
    if (list.length === 0) return;
    const keep = roving.current && list.includes(roving.current) ? roving.current : list[0]!;
    roving.current = keep;
    for (const s of list) s.setAttribute("tabindex", s === keep ? "0" : "-1");
  });

  function show(el: Element, announce: boolean) {
    setShown((cur) => (cur?.el === el ? cur : read(el)));
    if (announce) setCaption(el.getAttribute("aria-label") ?? "");
  }

  function open(href: string, newTab: boolean, seat: Element) {
    if (newTab) window.open(href, "_blank", "noopener");
    // The member opens in the side panel; through the router where there is no panel host.
    // Focus returns to the seat when the panel closes; an SVG seat focuses like an element.
    else if (!panel?.open(href, seat as HTMLElement)) {
      nav(href);
    }
  }

  function onKeyDown(e: KeyboardEvent<HTMLDivElement>) {
    const seat = seatOf(e.target);
    if (!seat) return;
    if (e.key === "Escape") {
      setShown(null);
      return;
    }
    if (e.key === "Enter") {
      const href = seat.getAttribute("data-href");
      if (href) {
        e.preventDefault();
        open(href, e.metaKey || e.ctrlKey, seat);
      }
      return;
    }
    const list = seats();
    const to = nextSeat(list.indexOf(seat), e.key, list.length);
    if (to === null) return;
    e.preventDefault();
    (list[to] as SVGElement | undefined)?.focus();
  }

  function onClick(e: MouseEvent<HTMLDivElement>) {
    const seat = seatOf(e.target);
    const href = seat?.getAttribute("data-href");
    if (!seat || !href || e.button !== 0) return;
    e.preventDefault();
    open(href, e.metaKey || e.ctrlKey, seat);
  }

  function onFocus(e: FocusEvent<HTMLDivElement>) {
    const seat = seatOf(e.target);
    if (!seat) return;
    if (roving.current !== seat) {
      roving.current?.setAttribute("tabindex", "-1");
      seat.setAttribute("tabindex", "0");
      roving.current = seat;
    }
    show(seat, true);
  }

  function onBlur(e: FocusEvent<HTMLDivElement>) {
    if (!seatOf(e.relatedTarget)) setShown(null);
  }

  function onMouseOver(e: MouseEvent<HTMLDivElement>) {
    const seat = seatOf(e.target);
    if (seat) show(seat, false);
  }

  function onMouseOut(e: MouseEvent<HTMLDivElement>) {
    if (seatOf(e.relatedTarget)) return;
    // Back to the focused seat, if any, so a keyboard reader keeps their bubble.
    const focused = seatOf(document.activeElement);
    if (focused && ref.current?.contains(focused)) show(focused, false);
    else setShown(null);
  }

  return (
    <div
      ref={ref}
      className="seats"
      role="group"
      aria-label={label}
      aria-describedby={hintId}
      onKeyDown={onKeyDown}
      onClick={onClick}
      onFocus={onFocus}
      onBlur={onBlur}
      onMouseOver={onMouseOver}
      onMouseOut={onMouseOut}
    >
      {children}
      {shown ? (
        <div ref={bubble} className="seat-bubble" aria-hidden="true">
          <span className="seat-bubble-who">{shown.who}</span>
          {shown.suffix ? <span className={shown.party}> {shown.suffix}</span> : null}
          {shown.detail ? <span className="seat-bubble-detail">{shown.detail}</span> : null}
        </div>
      ) : null}
      <p id={hintId} className="sr-only">
        Hover over a seat to see who holds it; click to open their page. Keyboard: Tab to the chart, arrow keys to
        move between seats, Enter to open.
      </p>
      <p className="sr-only" aria-live="polite">
        {caption}
      </p>
    </div>
  );
}
