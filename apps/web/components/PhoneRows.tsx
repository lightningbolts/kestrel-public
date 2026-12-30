"use client";
// A long list that shows its first rows on a phone, with "Show all N" (K-931, decision 0832). Every
// row stays in the page, so a wider screen and a browser without scripts show the whole list: the
// rows marked data-later (lib/phoneRows.ts) are hidden only by the phone rule in controls.css.
// Opening moves focus to the first newly shown row, and a link to a hidden row opens the list.
// Where the list has its own "show all" link instead (ShowAllLink), following it does the same.
import Link from "next/link";
import { useEffect, useId, useRef, useState, type MouseEvent, type ReactNode } from "react";
import { flushSync } from "react-dom";
import { formatCount } from "@/lib/format";
import { PHONE_ROWS } from "@/lib/phoneRows";

/** A count in a sentence about the list: `folded` while the phone fold hides rows, else `full`. */
export function FoldedCount({ folded, full }: { folded: number; full: number }) {
  return (
    <>
      <span className="phone-rows-folded">{formatCount(folded)}</span>
      <span className="phone-rows-full">{formatCount(full)}</span>
    </>
  );
}

/** A followed "show all" link: where it leads, and the place (from 0) of the first row it reveals. */
let followed: { href: string; at: number; link: HTMLElement } | null = null;

/** A click elsewhere, or Back, before the new rows arrive: the reader has moved on. */
function forget() {
  followed = null;
}

function focusRow(row: HTMLElement) {
  const link = [...row.querySelectorAll<HTMLElement>("a[href]")].find((a) => a.getClientRects().length > 0);
  if (!link) row.tabIndex = -1;
  (link ?? row).focus();
}

/** The "show all" link of a list whose other rows the server holds back. A plain link without scripts. */
export function ShowAllLink({ href, children }: { href: string; children: ReactNode }) {
  function follow(e: MouseEvent<HTMLAnchorElement>) {
    // A new tab or window leaves this page as it was.
    if (e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
    const rows = e.currentTarget.closest(".phone-rows")?.querySelectorAll("tbody tr");
    if (!rows) return;
    // The rows on screen now: three on a phone, all the server sent on a wider screen.
    const at = [...rows].filter((r) => r.getClientRects().length > 0).length;
    followed = { href: e.currentTarget.href, at, link: e.currentTarget };
    // Added while this click is past the document's capture phase, so it hears only the next one.
    document.addEventListener("click", forget, { capture: true, once: true });
    window.addEventListener("popstate", forget, { once: true });
  }
  return (
    <Link href={href} onClick={follow}>
      {children}
    </Link>
  );
}

export function PhoneRows({
  total,
  noun,
  show = PHONE_ROWS,
  more,
  defaultOpen = false,
  ownControl = false,
  children,
}: {
  /** Every row in the list, shown or not. */
  total: number;
  /** What the rows are, in the plural: "legislatures". */
  noun: string;
  show?: number;
  /** The closed button's words, where "all" would not be true: the server holds more rows. */
  more?: string;
  /** The reader already asked for every row. */
  defaultOpen?: boolean;
  /** The list has its own "show all" link, so it gets no button. */
  ownControl?: boolean;
  children: ReactNode;
}) {
  const [open, setOpen] = useState(defaultOpen);
  /** The element the address names, waiting for the list to open before it is scrolled to. */
  const [named, setNamed] = useState<Element | null>(null);
  const root = useRef<HTMLDivElement>(null);
  const id = useId();

  // The list the "show all" link led to arrives already open, so focus moves here.
  useEffect(() => {
    // Only the page the link led to: another open list is not the one the reader asked for.
    if (!defaultOpen || followed?.href !== location.href) return;
    const { at, link } = followed;
    forget();
    // The link is gone by now, which leaves the focus on the page itself. Anywhere else, the reader
    // moved it there while the rows were loading.
    const here = document.activeElement;
    if (here && here !== document.body && here !== link) return;
    const row = root.current?.querySelectorAll<HTMLElement>("tbody tr")[at];
    if (row) focusRow(row);
  }, [defaultOpen]);

  useEffect(() => {
    const openToHash = () => {
      let name = location.hash.slice(1);
      try {
        name = decodeURIComponent(name);
      } catch {
        // A stray % in a typed address: look for it as written.
      }
      const el = name ? document.getElementById(name) : null;
      // Only a row the fold is hiding: the browser has already scrolled to anything else.
      if (!el || !root.current?.contains(el) || !el.closest("[data-later]") || el.getClientRects().length > 0) return;
      setOpen(true);
      setNamed(el);
    };
    openToHash();
    window.addEventListener("hashchange", openToHash);
    return () => window.removeEventListener("hashchange", openToHash);
  }, []);

  useEffect(() => {
    if (!open || !named) return;
    named.scrollIntoView();
    setNamed(null);
  }, [open, named]);

  function toggle(button: HTMLButtonElement) {
    flushSync(() => setOpen(!open));
    if (open) {
      // The rows above the button are gone, so bring it back into view.
      button.scrollIntoView({ block: "nearest" });
      return;
    }
    const row = root.current?.querySelector<HTMLElement>("tr[data-later], li[data-later]") ?? root.current?.querySelector<HTMLElement>("[data-later]");
    if (row) focusRow(row);
  }

  return (
    <div className="phone-rows" ref={root} data-open={open ? "" : undefined}>
      <div id={id}>{children}</div>
      {!ownControl && total > show ? (
        <button type="button" className="btn link phone-rows-more" aria-expanded={open} aria-controls={id} onClick={(e) => toggle(e.currentTarget)}>
          {open ? `Show fewer ${noun}` : (more ?? `Show all ${formatCount(total)} ${noun}`)}
        </button>
      ) : null}
    </div>
  );
}
