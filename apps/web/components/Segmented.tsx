"use client";
import Link from "next/link";
import { useState } from "react";
import { useNavArea } from "./NavArea";
import { SegThumb } from "./SegThumb";

/**
 * A segmented control of links, for 2 to 5 views of the same thing. With `onNavigate`, a plain
 * click hands the address to it (to redraw only one panel and keep the scroll position); a
 * modified click still opens the link as usual.
 * Without it, the page stays where the reader left it when the view changes (design spec
 * section 2): a view switch never scrolls to the top unless a caller asks with `scroll`.
 *
 * A plain click marks its segment current at once, before the next page arrives, so the thumb
 * (SegThumb) slides on the click, not on the server's answer (K-405, decision 0463). The mark
 * holds only while `current` is still the value the click left: once the caller's `current`
 * changes, it is the truth again.
 *
 * Inside a NavArea, a plain click goes through the area's transition, so the area marks the page
 * pending. A segment that navigates through `onNavigate` or a NavArea is not prefetched: the click
 * fetches the page itself, and a prefetch only sent the server a second request for it.
 */
export function Segmented({
  options,
  current,
  label,
  onNavigate,
  scroll = false,
}: {
  options: { value: string; label: string; href: string; /** A word that sets this view apart from the others. */ note?: string }[];
  current: string;
  label: string;
  onNavigate?: (href: string) => void;
  scroll?: boolean;
}) {
  const [picked, setPicked] = useState<{ value: string; from: string } | null>(null);
  const shown = picked && picked.from === current ? picked.value : current;
  const area = useNavArea();
  const navigate = onNavigate ?? (area ? (href: string) => area(href, scroll) : null);
  return (
    <nav className="seg" aria-label={label}>
      <SegThumb />
      {options.map((o) => (
        <Link
          key={o.value}
          href={o.href}
          scroll={onNavigate ? false : scroll}
          prefetch={navigate ? false : undefined}
          aria-current={o.value === shown ? "page" : undefined}
          onClick={(e) => {
            if (e.metaKey || e.ctrlKey || e.shiftKey || e.altKey || e.button !== 0) return;
            setPicked({ value: o.value, from: current });
            if (!navigate) return;
            e.preventDefault();
            navigate(o.href);
          }}
          // Keeps the place across a full page load too (K-644, lib/keepScroll.ts).
          data-keep-scroll={onNavigate || !scroll ? "" : undefined}
          // A toggle: a click before the page hydrates waits for the router (K-645, lib/toggleGuard.ts).
          data-toggle=""
        >
          {o.label}
          {o.note ? <span className="seg-note">{o.note}</span> : null}
        </Link>
      ))}
    </nav>
  );
}
