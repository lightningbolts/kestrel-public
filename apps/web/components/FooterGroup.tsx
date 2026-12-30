"use client";
// The footer's link columns (decision 0205, reviewed in K-890/decision 0791): each group is a native
// <details> disclosure, so every link works with scripts off. It stays open as a plain grid column
// on desktop; with scripts on a phone it starts closed so the footer stays short and opens only
// its own group, pushing nothing above it. A tap there slides the links open and shut (decision
// 0855); reduced motion, desktop, and scripts off keep the browser's own instant toggle.
import Link from "next/link";
import { type MouseEvent, useEffect, useRef } from "react";

const MOBILE_QUERY = "(max-width: 640px)";
const SLIDE_MS = 200;

/**
 * Put a footer group in its per-viewport state: collapsed on a phone (a disclosure the reader can
 * open), permanently expanded on desktop. On desktop the summary also leaves the tab order, so a
 * keyboard reader cannot collapse a column that the stylesheet keeps visible (decision 0791).
 */
export function syncFooterGroup(el: HTMLDetailsElement, mobile: boolean) {
  el.open = !mobile;
  const summary = el.querySelector("summary");
  if (summary) summary.tabIndex = mobile ? 0 : -1;
}

/**
 * Slide a footer group open or shut from wherever it is now, so a second tap mid-slide turns back
 * without a jump. The group stays `open` until a closing slide ends, because a closed <details>
 * hides its links at once; `data-closing` turns the chevron as the slide starts.
 */
export function slideFooterGroup(el: HTMLDetailsElement) {
  const list = el.querySelector("ul");
  if (!list) return;
  const opening = !el.open || el.hasAttribute("data-closing");
  const from = el.open ? list.getBoundingClientRect().height : 0;
  for (const running of list.getAnimations()) running.cancel();
  el.toggleAttribute("data-closing", !opening);
  el.open = true;
  const full = list.getBoundingClientRect().height;
  const padding = getComputedStyle(list).paddingBottom;
  const share = full > 0 ? from / full : 0;
  const at = (height: number, part: number) => ({
    height: `${height}px`,
    paddingBottom: `calc(${padding} * ${part})`,
    opacity: part,
    overflow: "hidden",
    boxSizing: "border-box" as const,
  });
  const slide = list.animate([at(from, share), opening ? at(full, 1) : at(0, 0)], {
    duration: SLIDE_MS,
    easing: getComputedStyle(el).getPropertyValue("--ease").trim() || "ease-out",
  });
  slide.onfinish = () => {
    if (!opening) el.open = false;
    el.removeAttribute("data-closing");
  };
}

export function FooterGroup({ heading, links }: { heading: string; links: [string, string][] }) {
  const ref = useRef<HTMLDetailsElement>(null);

  useEffect(() => {
    const el = ref.current;
    if (!el || typeof window === "undefined" || typeof window.matchMedia !== "function") return;
    const mq = window.matchMedia(MOBILE_QUERY);
    const sync = () => {
      for (const running of el.querySelector("ul")?.getAnimations?.() ?? []) running.cancel();
      el.removeAttribute("data-closing");
      syncFooterGroup(el, mq.matches);
    };
    sync();
    mq.addEventListener?.("change", sync);
    return () => mq.removeEventListener?.("change", sync);
  }, []);

  const onToggle = (event: MouseEvent) => {
    const el = ref.current;
    if (!el || typeof el.animate !== "function") return;
    if (!window.matchMedia(MOBILE_QUERY).matches) return;
    if (window.matchMedia("(prefers-reduced-motion: reduce)").matches) return;
    event.preventDefault();
    slideFooterGroup(el);
  };

  return (
    <details ref={ref} open className="foot-group">
      <summary className="foot-group-head" onClick={onToggle}>
        <h2>{heading}</h2>
        <svg
          className="foot-chevron"
          viewBox="0 0 16 16"
          width="14"
          height="14"
          fill="none"
          stroke="currentColor"
          strokeWidth="1.6"
          strokeLinecap="round"
          strokeLinejoin="round"
          aria-hidden="true"
        >
          <path d="M4 6l4 4 4-4" />
        </svg>
      </summary>
      <ul>
        {links.map(([href, label]) => (
          <li key={href}>
            {/* /w needs a session, so a signed-out reader's prefetch would only log a 401 (K-922). */}
            <Link href={href} prefetch={href === "/w" ? false : undefined}>
              {label}
            </Link>
          </li>
        ))}
      </ul>
    </details>
  );
}
