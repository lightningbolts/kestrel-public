// The editor's panes trade places in one move (K-1051, decision 0919; components/MarkdownEditor.tsx).
// The box goes from its old height to its new one on the reveal's motion. A pane in both views (the
// field, beside its preview) goes from its old place to its new one; one that comes fades in where it
// will stand, and one that leaves fades out where it stood, as an inert copy (lib/oneMove.ts).
import { canMove, ghostOf, MOVE, opacityOf, whenOver } from "@/lib/oneMove";

type Place = { left: number; top: number; width: number; height: number };
type Pane = Place & { el: HTMLElement; opacity: number; ghost: HTMLElement; scroll: number };
export type PanesHeld = { height: number; panes: Pane[] };
const running = new WeakMap<HTMLElement, () => void>();

const shown = (box: HTMLElement) => ([...box.children] as HTMLElement[]).filter((c) => !c.hasAttribute("data-ghost") && c.getClientRects().length > 0);

function placeIn(box: HTMLElement, el: Element): Place {
  const b = box.getBoundingClientRect();
  const r = el.getBoundingClientRect();
  return { left: r.left - b.left, top: r.top - b.top, width: r.width, height: r.height };
}
const px = (p: Place): Record<string, string> => ({ left: `${p.left}px`, top: `${p.top}px`, width: `${p.width}px`, height: `${p.height}px` });

/** Reads the box and its panes just before the view changes, part way through a move or at rest. */
export function holdPanes(box: HTMLElement | null): PanesHeld | null {
  if (!box || !canMove()) return null;
  const height = box.getBoundingClientRect().height;
  const panes = shown(box).map((el) => ({ ...placeIn(box, el), el, opacity: opacityOf(el), ghost: ghostOf(el), scroll: el.scrollTop }));
  running.get(box)?.();
  return { height, panes };
}

/** Moves the box and its panes from what `holdPanes` read to what they are now. */
export function playPanes(box: HTMLElement | null, held: PanesHeld): void {
  if (!box) return;
  const height = box.getBoundingClientRect().height;
  const now = shown(box).map((el) => ({ el, to: placeIn(box, el) }));
  if (height === 0 && held.height === 0) return;
  box.setAttribute("data-moving", "");
  const anims = [box.animate([{ height: `${held.height}px` }, { height: `${height}px` }], MOVE)];
  box.style.height = `${height}px`;
  for (const { el, to } of now) {
    const was = held.panes.find((p) => p.el === el);
    Object.assign(el.style, px(to));
    anims.push(el.animate(was ? [{ ...px(was), opacity: was.opacity }, { ...px(to), opacity: 1 }] : [{ opacity: 0 }, { opacity: 1 }], MOVE));
  }
  const ghosts = held.panes.filter((p) => !now.some((n) => n.el === p.el));
  for (const p of ghosts) {
    p.ghost.removeAttribute("hidden");
    Object.assign(p.ghost.style, px(p));
    box.append(p.ghost);
    p.ghost.scrollTop = p.scroll;
    anims.push(p.ghost.animate([{ opacity: p.opacity }, { opacity: 0 }], { ...MOVE, fill: "forwards" }));
  }
  const end = () => {
    if (running.get(box) !== end) return;
    running.delete(box);
    forget();
    anims.forEach((a) => a.cancel());
    ghosts.forEach((p) => p.ghost.remove());
    for (const el of [box, ...now.map((n) => n.el)]) for (const k of ["left", "top", "width", "height"]) el.style.removeProperty(k);
    box.removeAttribute("data-moving");
  };
  running.set(box, end);
  const forget = whenOver(anims, end);
}
