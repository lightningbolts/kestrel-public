"use client";
// One public nav popover, used by Law, Legislators, and Explore (K-888, decision 0789; K-585).
// A group with an overview page (Law) renders a link trigger that navigates there; the overview
// page links to every section, so Law stays reachable with scripts off. A group without one
// (Legislators, Explore) renders a native <details>/<summary> disclosure, so its sections also
// open with scripts off (design spec section 9: pages work with scripts off).
//
// The popover follows the standard menu motion (K-588, decision 0617; K-473, decision 0525):
// it is rendered only while open, drops in with `drop 120ms`, fades out through a ghost copy
// (lib/menuExit.ts), and one highlight glides between the cards (lib/glide.ts, decision 0516).
// It opens on hover or keyboard focus, and closes on pointer leave (after a short grace period),
// focus leaving, Escape, an outside click, or a followed link. One group is open at a time:
// `NavGroups` holds the open group, so opening one closes the rest, and Escape restores focus to
// the trigger without reopening the popover.
import Link from "next/link";
import { usePathname } from "next/navigation";
import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import { useHoverGlide } from "@/lib/glide";
import { useExitRef } from "@/lib/menuExit";
import { NavLink } from "./NavLink";
import type { PublicNavEntry, PublicNavItem } from "./PublicNav";

/** How long the pointer may be off the item before the popover closes. */
const LEAVE_MS = 140;
/** The least room a popover keeps from either edge of the viewport. */
export const NAV_EDGE_PX = 16;

/**
 * How far a centered popover must slide to keep `NAV_EDGE_PX` from both viewport edges: 0 when it
 * already fits, which is every group at common desktop widths (K-896, decision 0799).
 */
export function navShift(left: number, right: number, viewport: number): number {
  if (left < NAV_EDGE_PX) return Math.round(NAV_EDGE_PX - left);
  if (right > viewport - NAV_EDGE_PX) return Math.round(viewport - NAV_EDGE_PX - right);
  return 0;
}

type GroupState = {
  openId: string | null;
  open: (id: string) => void;
  close: (id: string) => void;
};

const GroupContext = createContext<GroupState>({ openId: null, open: () => {}, close: () => {} });

/**
 * The public row's `<ul class="pub-links">`. It owns which group is open, so only one popover
 * shows at a time even while the pointer moves between groups or the keyboard and pointer compete
 * (K-888 review).
 */
export function NavGroups({ entries }: { entries: readonly PublicNavEntry[] }) {
  const [openId, setOpenId] = useState<string | null>(null);
  const open = useCallback((id: string) => setOpenId(id), []);
  const close = useCallback((id: string) => setOpenId((cur) => (cur === id ? null : cur)), []);
  const value = useMemo<GroupState>(() => ({ openId, open, close }), [openId, open, close]);
  return (
    <GroupContext.Provider value={value}>
      <ul className="pub-links">
        {entries.map((entry) =>
          entry.kind === "link" ? (
            <li key={entry.href}>
              <NavLink href={entry.href}>{entry.label}</NavLink>
            </li>
          ) : (
            <NavGroup
              key={entry.label}
              id={entry.label.toLowerCase()}
              label={entry.label}
              href={entry.href}
              ariaLabel={entry.ariaLabel}
              items={entry.items}
            />
          ),
        )}
      </ul>
    </GroupContext.Provider>
  );
}

export type NavGroupProps = {
  id: string;
  label: string;
  /** The group's overview page, when one exists. Without it the trigger is a disclosure. */
  href?: string;
  ariaLabel: string;
  items: readonly PublicNavItem[];
};

export function NavGroup({ id, label, href, ariaLabel, items }: NavGroupProps) {
  const { openId, open: openGroup, close: closeGroup } = useContext(GroupContext);
  const open = openId === id;
  const pathname = usePathname() || "/";
  const paths = [href, ...items.map((item) => item.href)]
    .filter((value): value is string => Boolean(value))
    .map((value) => value.split(/[?#]/)[0]!)
    .filter((value, index, all) => value && all.indexOf(value) === index);
  const active = paths.some((path) => pathname === path || pathname.startsWith(`${path}/`));
  const item = useRef<HTMLLIElement>(null);
  const pop = useRef<HTMLDivElement>(null);
  const popRef = useExitRef(pop);
  const timer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);
  // Set while Escape restores focus to the trigger, so that focus does not reopen the popover.
  const restoringFocus = useRef(false);
  const popoverId = `${id}-nav-popover`;
  useHoverGlide(item, ".law-nav-card", ".law-nav-grid");

  const show = useCallback(() => {
    clearTimeout(timer.current);
    openGroup(id);
  }, [id, openGroup]);
  const hide = useCallback(
    (now = false) => {
      clearTimeout(timer.current);
      if (now) closeGroup(id);
      else timer.current = setTimeout(() => closeGroup(id), LEAVE_MS);
    },
    [id, closeGroup],
  );

  // Every popover centers under its trigger. Only where centering would cross a viewport edge does it
  // slide, and only far enough to stay inside; measured before paint, so it never jumps (K-896).
  useLayoutEffect(() => {
    if (!open) return;
    const el = pop.current;
    if (!el) return;
    const fit = () => {
      el.style.removeProperty("--nav-shift");
      const r = el.getBoundingClientRect();
      const shift = navShift(r.left, r.right, document.documentElement.clientWidth);
      if (shift) el.style.setProperty("--nav-shift", `${shift}px`);
    };
    fit();
    window.addEventListener("resize", fit);
    return () => window.removeEventListener("resize", fit);
  }, [open]);

  // A followed link closes the popover: the layout stays mounted across public pages.
  useEffect(() => hide(true), [pathname, hide]);
  useEffect(() => () => clearTimeout(timer.current), []);

  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== "Escape" || e.isComposing) return;
      const inside = item.current?.contains(document.activeElement);
      hide(true);
      if (inside) {
        // Focus the trigger to land focus somewhere sensible, but do not let that keyboard
        // focus (matching :focus-visible) reopen the popover through the row's onFocus.
        restoringFocus.current = true;
        item.current?.querySelector<HTMLElement>(".law-nav-trigger")?.focus({ preventScroll: true });
        queueMicrotask(() => {
          restoringFocus.current = false;
        });
      }
    };
    const onPointer = (e: PointerEvent) => {
      if (e.target instanceof Node && !item.current?.contains(e.target)) hide(true);
    };
    document.addEventListener("keydown", onKey);
    document.addEventListener("pointerdown", onPointer);
    return () => {
      document.removeEventListener("keydown", onKey);
      document.removeEventListener("pointerdown", onPointer);
    };
  }, [open, hide]);

  const triggerProps = {
    className: "law-nav-trigger",
    "aria-expanded": open,
    "aria-controls": open ? popoverId : undefined,
    "aria-current": active ? ("page" as const) : undefined,
  };

  const cards = (staticPanel: boolean) => (
    <div
      ref={staticPanel ? undefined : popRef}
      id={staticPanel ? undefined : popoverId}
      className="law-nav-popover"
      role="region"
      aria-label={ariaLabel}
    >
      <ul className="law-nav-grid">
        {items.map((it) => (
          <li key={it.href}>
            <Link href={it.href} className="law-nav-card" onClick={staticPanel ? undefined : () => hide(true)}>
              <span className="law-nav-card-title">{it.label}</span>
              <span className="law-nav-card-desc">{it.desc}</span>
            </Link>
          </li>
        ))}
      </ul>
    </div>
  );

  return (
    <li
      ref={item}
      className="law-nav-item"
      data-open={open ? "" : undefined}
      onPointerEnter={(e) => e.pointerType !== "touch" && show()}
      onPointerLeave={(e) => e.pointerType !== "touch" && hide()}
      onFocus={(e) => {
        if (restoringFocus.current) return;
        if (e.target.matches(":focus-visible")) show();
      }}
      onBlur={(e) => {
        if (!(e.relatedTarget instanceof Node) || !e.currentTarget.contains(e.relatedTarget)) hide(true);
      }}
    >
      {href ? (
        <>
          <Link href={href} {...triggerProps} onClick={() => hide(true)}>
            <span className="law-nav-label" data-label={label}>{label}</span>
            <span className="law-nav-caret" aria-hidden="true" />
          </Link>
          {open ? cards(false) : null}
        </>
      ) : (
        <details className="law-nav" open={open}>
          <summary
            {...triggerProps}
            onClick={(e) => {
              // Scripts on: React owns the open state, so stop the native disclosure toggle.
              e.preventDefault();
              if (open) hide(true);
              else show();
            }}
          >
            <span className="law-nav-label" data-label={label}>{label}</span>
            <span className="law-nav-caret" aria-hidden="true" />
          </summary>
          {open ? cards(false) : null}
          {/* Scripts off: the <details> opens on its own and this list names every section. */}
          <noscript>{cards(true)}</noscript>
        </details>
      )}
    </li>
  );
}
