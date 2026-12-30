"use client";
// A row of view and filter controls whose changes load the same page with a new address (K-405,
// decision 0463), such as a workspace folder's toolbar. Inside it, a plain click on a Segmented
// link and the submit of a GET form (a menu that submits on change) go to the new address in a
// transition that keeps the scroll position, so the page on screen stays usable, and the area
// carries `data-pending` until the next page arrives. The page's stylesheet dims what follows the
// area while it is set (workspace.css), so the old list stays in place, marked as loading.
// With scripts off, the links and forms work as they are.
import { createContext, useCallback, useContext, useLayoutEffect, useRef, type FormEvent, type ReactNode } from "react";
import { useRouter } from "next/navigation";
import { SearchingSign, useListLoad, useLoadState } from "./ListPanel";

type Go = (href: string, scroll?: boolean) => void;
const NavAreaContext = createContext<Go | null>(null);

/** The enclosing NavArea's navigation, or null outside one. */
export function useNavArea(): Go | null {
  return useContext(NavAreaContext);
}

/** The address a GET form would load, as the browser builds it. */
export function getFormHref(form: HTMLFormElement, base: string): string {
  const url = new URL(form.getAttribute("action") || base, base);
  const params = new URLSearchParams();
  for (const [k, v] of new FormData(form)) if (typeof v === "string") params.append(k, v);
  url.search = params.toString();
  return url.pathname + url.search;
}

/** The folder after the area eases in once a slow load ends, as a ListPanel's rows do (decision 0906).
 *  A new view is new elements, which no CSS transition can fade from dimmed. */
function useEaseIn(area: React.RefObject<HTMLElement | null>, fresh: boolean) {
  useLayoutEffect(() => {
    if (!fresh || !area.current || matchMedia("(prefers-reduced-motion: reduce)").matches) return;
    const easing = getComputedStyle(area.current).getPropertyValue("--ease").trim() || "ease";
    for (let el = area.current.nextElementSibling; el; el = el.nextElementSibling) {
      if (!el.matches(".toast")) el.animate([{ opacity: 0.55, offset: 0 }], { duration: 240, easing });
    }
  }, [area, fresh]);
}

export function NavArea({ className, children }: { className?: string; children: ReactNode }) {
  const router = useRouter();
  const [pending, start] = useListLoad();
  const area = useRef<HTMLDivElement>(null);
  useEaseIn(area, useLoadState(pending).fresh);
  const go = useCallback<Go>((href, scroll = false) => start(() => router.push(href, { scroll })), [router, start]);
  const onSubmitCapture = (e: FormEvent<HTMLDivElement>) => {
    const form = e.target;
    if (!(form instanceof HTMLFormElement) || (form.getAttribute("method") ?? "get").toLowerCase() !== "get") return;
    if (form.target && form.target !== "_self") return;
    // Before the form's own handler, which would navigate a second time.
    e.preventDefault();
    e.stopPropagation();
    go(getFormHref(form, window.location.href));
  };
  return (
    <div ref={area} className={className} data-pending={pending ? "" : undefined} onSubmitCapture={onSubmitCapture}>
      <NavAreaContext.Provider value={go}>{children}</NavAreaContext.Provider>
      <SearchingSign pending={pending} />
    </div>
  );
}
