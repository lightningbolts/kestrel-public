// Opening a legislature's panel moves the page once (K-1231, decision 0999). A map shape, a name or a
// count opens the panel with a new address ending in "#state". The router looks for that id before the
// panel has streamed in, so left alone it goes to the top of the page, and the panel then pulls the
// reader down again. Here the router never scrolls for these links: the click is noted, and the page
// glides to the panel, or to its skeleton, as soon as either is on the page.
export const REVEAL_PARTS: readonly string[] = ["state", "state-law"];

let wanted: string | null = null;
let shown = false;

const reduced = () => window.matchMedia("(prefers-reduced-motion: reduce)").matches;
const here = () => window.location.pathname + window.location.search + window.location.hash;

function glide(el: HTMLElement, smooth: boolean): void {
  el.scrollIntoView({ block: "start", behavior: smooth && !reduced() ? "smooth" : "instant" });
}

/** The address of a link that opens a panel of the page it is on, or null for any other link. */
export function revealHref(href: string, at: { origin: string; pathname: string }): string | null {
  const url = new URL(href, at.origin);
  if (url.origin !== at.origin || url.pathname !== at.pathname || !REVEAL_PARTS.includes(url.hash.slice(1))) return null;
  return url.pathname + url.search + url.hash;
}

/** Opens a panel through `push`, which must not scroll. One that is open already is glided to at once. */
export function openReveal(href: string, push: (href: string) => void): void {
  const url = new URL(href, window.location.origin);
  const to = url.pathname + url.search + url.hash;
  const open = to === here() ? document.getElementById(url.hash.slice(1)) : null;
  if (open) {
    glide(open, true);
    open.focus({ preventScroll: true });
    return;
  }
  wanted = to;
  push(to);
}

/** Called by the panel, and by its skeleton, once on the page. Back and Forward never move it. */
export function revealPanel(panel: HTMLElement, at: string): void {
  if (window.location.hash !== `#${at}`) return;
  const chosen = wanted === here();
  const first = !shown;
  shown = true;
  // The skeleton took the focus and is gone: the panel that replaced it takes it, and stays put.
  if (chosen) {
    wanted = null;
    glide(panel, true);
  } else if (first) glide(panel, false);
  if (chosen || first || document.activeElement === document.body) panel.focus({ preventScroll: true });
}
