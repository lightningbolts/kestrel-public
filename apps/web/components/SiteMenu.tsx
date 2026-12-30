"use client";
// The Menu that holds the public site's section links (design spec section 9) below 1240 px,
// where the full row would run off the screen (decisions 0120 and 0447). The menu is a <details> disclosure, so the Menu button opens and closes it with scripts off.
// Open, it is an opaque card over a scrim that dims the page, and the page under it does not
// scroll (K-433, decision 0491). With scripts, Tab stays inside the card, and Esc, the Close
// button, a tap on the scrim, a followed link, and a click outside close it; Esc and Close put
// focus back on the Menu button. The panel opens over the page and pushes nothing down (section 10).
// The links are grouped under small headings in the same order as the desktop row (K-888, decision 0789).
import { Fragment, useCallback, useEffect, useRef } from "react";
import { usePathname } from "next/navigation";
import type { MenuSection } from "./PublicNav";
import { NavLink } from "./NavLink";
import { useHoverGlide } from "@/lib/glide";

const PANEL_ID = "pub-menu-panel";

export function SiteMenu({ groups }: { groups: readonly MenuSection[] }) {
  const ref = useRef<HTMLDetailsElement>(null);
  const pathname = usePathname();
  // One highlight slides between the links, as in the dropdown menus (K-463, decision 0516).
  useHoverGlide(ref, "a", ".pub-menu-panel ul");

  const close = useCallback((returnFocus: boolean) => {
    const d = ref.current;
    if (!d?.open) return;
    d.open = false;
    if (returnFocus) d.querySelector<HTMLElement>("summary")?.focus({ preventScroll: true });
  }, []);

  // A followed link closes the menu: the layout stays mounted across public pages. A click closes
  // it too, for a link to the page already shown (Bills from a filtered Bills list keeps the path).
  useEffect(() => close(false), [pathname, close]);

  useEffect(() => {
    const d = ref.current;
    if (!d) return;
    const focusable = () => [...d.querySelectorAll<HTMLElement>(`#${PANEL_ID} a, #${PANEL_ID} button`)];
    const onKey = (e: KeyboardEvent) => {
      if (!d.open || e.isComposing) return;
      if (e.key === "Escape") {
        e.preventDefault();
        close(true);
      } else if (e.key === "Tab") {
        // Focus stays in the card while it is open, as in a dialog.
        const list = focusable();
        const first = list[0];
        const last = list[list.length - 1];
        if (!first || !last) return;
        const at = document.activeElement;
        if (e.shiftKey && (at === first || !d.contains(at) || at === d.querySelector("summary"))) {
          e.preventDefault();
          last.focus();
        } else if (!e.shiftKey && (at === last || !d.contains(at))) {
          e.preventDefault();
          first.focus();
        }
      }
    };
    const onPointer = (e: PointerEvent) => {
      if (d.open && e.target instanceof Node && !d.contains(e.target)) close(false);
    };
    const onToggle = () => {
      if (d.open) d.querySelector<HTMLElement>(`#${PANEL_ID} a`)?.focus({ preventScroll: true });
    };
    document.addEventListener("keydown", onKey);
    d.addEventListener("toggle", onToggle);
    document.addEventListener("pointerdown", onPointer);
    return () => {
      document.removeEventListener("keydown", onKey);
      d.removeEventListener("toggle", onToggle);
      document.removeEventListener("pointerdown", onPointer);
    };
  }, [close]);

  return (
    <details ref={ref} className="pub-menu">
      <summary className="btn pub-menu-btn" aria-controls={PANEL_ID}>
        Menu
      </summary>
      {/* The scrim shows only while the menu is open, scripts or not; a tap on it closes the menu. */}
      <div className="pub-menu-scrim" aria-hidden="true" onClick={() => close(true)} />
      <div id={PANEL_ID} className="pub-menu-panel" role="dialog" aria-modal="true" aria-label="Site menu">
        <ul>
          {groups.map((section, index) => (
            <Fragment key={section.heading ?? `section-${index}`}>
              {section.heading ? <li className="pub-menu-head">{section.heading}</li> : null}
              {section.items.map(([href, label]) => (
                <li key={href}>
                  <NavLink href={href} onClick={() => close(false)}>
                    {label}
                  </NavLink>
                </li>
              ))}
            </Fragment>
          ))}
        </ul>
        <button type="button" className="btn pub-menu-close" onClick={() => close(true)}>
          Close
        </button>
      </div>
    </details>
  );
}
