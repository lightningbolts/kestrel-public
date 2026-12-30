"use client";
// A page whose links and forms load the same page with other choices: the Dashboard's client and
// legislature, a topic search and its filters, one followed legislator (K-1067). The reader keeps
// their place, and only the parts marked `data-in-place` wait: they stay on screen, dimmed, with the
// site's spinner beside the control used, as on /bills (ListPanel, decision 0906) and in a list's
// toolbar (NavArea). It draws nothing itself, so a page adds it once, anywhere inside <main>.
//
// It reads clicks and submits as they go down through the page, before next/link and next/form would
// load the page on their own; both leave a prevented event alone. With scripts off they work as is.
import { useRouter } from "next/navigation";
import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { getFormHref } from "./NavArea";
import { SearchingSign, useListLoad, useLoadState } from "./ListPanel";
import { ThinkingPill, type ThinkingWords } from "./Thinking";
import { openReveal, revealHref } from "@/lib/topics/reveal";

/** Links that do their own loading: a segment with its own handler, the map, a toolbar. */
const OWN = "[data-own-nav], .kmap-frame, .folder-tools";

/** The address a plain click on this link would load, when it is this page with other choices. */
export function inPlaceHref(a: HTMLAnchorElement, here: { origin: string; pathname: string }): string | null {
  if ((a.target && a.target !== "_self") || a.hasAttribute("download") || a.closest(OWN)) return null;
  const url = new URL(a.href, here.origin);
  // A link to a part of the page moves the reader there, which next/link does.
  if (url.origin !== here.origin || url.pathname !== here.pathname || url.hash) return null;
  return url.pathname + url.search;
}

export function InPlace({ part, thinking }: {
  /** A part of the page that waits, by selector, when it is the page's own area (`.ws-insights`). */
  part?: string;
  /** What a load that takes seconds says it is doing (K-1130). */
  thinking?: ThinkingWords;
} = {}) {
  const router = useRouter();
  const [pending, start] = useListLoad();
  const { slow, fresh } = useLoadState(pending);
  const here = useRef<HTMLSpanElement>(null);
  const [line, setLine] = useState("");

  useEffect(() => {
    const main = here.current?.closest("main");
    if (!main) return;
    const go = (href: string, scroll: boolean) => {
      if (thinking) {
        const q = new URL(href, window.location.origin).searchParams.get("q")?.trim() ?? "";
        const same = q === (new URLSearchParams(window.location.search).get("q")?.trim() ?? "");
        setLine(same || !q ? thinking.filter : thinking.search.replace("{q}", () => q));
      }
      start(() => router.push(href, { scroll }));
    };
    const click = (e: MouseEvent) => {
      if (e.defaultPrevented || e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
      const a = e.target instanceof Element ? e.target.closest<HTMLAnchorElement>("a[href]") : null;
      const panel = a && main.contains(a) && !a.closest(OWN) ? revealHref(a.href, window.location) : null;
      if (panel) {
        e.preventDefault();
        openReveal(panel, (to) => start(() => router.push(to, { scroll: false })));
        return;
      }
      const href = a && main.contains(a) ? inPlaceHref(a, window.location) : null;
      if (!a || !href) return;
      e.preventDefault();
      // The next page of a list starts at its top; every other choice keeps the reader's place.
      go(href, !!a.closest("nav.pager") && !a.hasAttribute("data-keep-scroll"));
    };
    const submit = (e: SubmitEvent) => {
      const form = e.target;
      if (e.defaultPrevented || !(form instanceof HTMLFormElement) || !main.contains(form) || form.closest(OWN)) return;
      if ((form.getAttribute("method") ?? "get").toLowerCase() !== "get" || (form.target && form.target !== "_self")) return;
      const href = getFormHref(form, window.location.href);
      if (new URL(href, window.location.origin).pathname !== window.location.pathname) return;
      e.preventDefault();
      go(href, false);
    };
    document.addEventListener("click", click, true);
    document.addEventListener("submit", submit, true);
    return () => {
      document.removeEventListener("click", click, true);
      document.removeEventListener("submit", submit, true);
    };
  }, [router, start, thinking]);

  // After every render, since new content may be new elements.
  useLayoutEffect(() => {
    if (part) here.current?.closest("main")?.querySelectorAll(part).forEach((el) => el.setAttribute("data-in-place", ""));
  });

  // On <main>, because the parts that wait may be anywhere in it (controls.css).
  useLayoutEffect(() => {
    const main = here.current?.closest("main");
    main?.toggleAttribute("data-pending", slow);
    return () => main?.removeAttribute("data-pending");
  }, [slow]);

  // The new content eases in from dimmed, as in a NavArea: it may be new elements, which no CSS
  // transition can fade.
  useLayoutEffect(() => {
    const main = here.current?.closest("main");
    if (!fresh || !main || matchMedia("(prefers-reduced-motion: reduce)").matches) return;
    const easing = getComputedStyle(main).getPropertyValue("--ease").trim() || "ease";
    for (const el of main.querySelectorAll("[data-in-place]:not(.topic-answer), .topic-answer > :not(.section-head)")) {
      el.animate([{ opacity: 0.55, offset: 0 }], { duration: 240, easing });
    }
  }, [fresh]);

  return (
    <>
      <span ref={here} hidden />
      <SearchingSign pending={pending} scope="main" />
      {thinking && pending ? <ThinkingPill key={pending} line={line} later={thinking.later} /> : null}
    </>
  );
}
