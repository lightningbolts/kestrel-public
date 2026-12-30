// "Show unchanged words" in a comparison (K-1051, decision 0919). The words open inside a running
// paragraph, so nothing there is a box that could grow. The paragraph itself goes from its old height
// to its new one, while a copy of what followed the words fades out where it was and the real text
// fades in where it now is. What stands before the words does not change at all.
import { canMove, ghostOf, MOVE, opacityOf, whenOver } from "@/lib/oneMove";

type Held = { p: HTMLElement; height: number; opacity: number; ghost: HTMLElement };
const running = new WeakMap<HTMLElement, () => void>();

const foldIn = (p: Element, id: number) => p.querySelector<HTMLElement>(`:scope > [data-fold="${id}"]`);

/** Reads each paragraph that holds fold `id`, just before the fold changes. */
export function holdFold(root: HTMLElement | null, id: number): Held[] {
  if (!root || !canMove()) return [];
  return [...root.querySelectorAll<HTMLElement>(".redline")].flatMap((p) => {
    const fold = foldIn(p, id);
    if (!fold) return [];
    const height = p.getBoundingClientRect().height;
    const opacity = opacityOf(fold);
    running.get(p)?.();
    const copy = ghostOf(p);
    const ghost = document.createElement("span");
    ghost.append(...copy.childNodes);
    for (const a of ["aria-hidden", "inert", "data-ghost"]) ghost.setAttribute(a, copy.getAttribute(a) ?? "");
    // The words before the fold stay drawn by the paragraph itself.
    for (const el of ghost.children) {
      if ((el as HTMLElement).dataset.fold === String(id)) break;
      (el as HTMLElement).style.visibility = "hidden";
    }
    return [{ p, height, opacity, ghost }];
  });
}

/** Moves each paragraph from what `holdFold` read to what it is now. */
export function playFold(held: Held[], id: number): void {
  for (const { p, height, opacity, ghost } of held) {
    const fold = foldIn(p, id);
    if (!fold) continue;
    const to = p.getBoundingClientRect().height;
    if (height === 0 && to === 0) continue;
    const tail: Element[] = [];
    for (let el: Element | null = fold; el; el = el.nextElementSibling) tail.push(el);
    p.setAttribute("data-moving", "");
    p.append(ghost);
    const anims = [
      p.animate([{ height: `${height}px` }, { height: `${to}px` }], MOVE),
      ghost.animate([{ opacity }, { opacity: 0 }], { ...MOVE, fill: "forwards" }),
      ...tail.map((el) => el.animate([{ opacity: 0 }, { opacity: 1 }], MOVE)),
    ];
    const end = () => {
      if (running.get(p) !== end) return;
      running.delete(p);
      forget();
      anims.forEach((a) => a.cancel());
      ghost.remove();
      p.removeAttribute("data-moving");
    };
    running.set(p, end);
    const forget = whenOver(anims, end);
  }
}
