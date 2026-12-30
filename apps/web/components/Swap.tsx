"use client";
// Two parts that trade places in one box (K-1051, decision 0919), for a swap that `Grow` and
// `Unfold` (components/Unfold.tsx) cannot make: a button that becomes a question beside other
// things, where the width changes too, and a block whose new content replaces the old.
//
// The box goes straight from its old size to its new one on the reveal's 220 ms and curve, while the
// old part (an inert copy, lib/oneMove.ts) fades out over the new one fading in. So what is under or
// beside it moves once, in one direction. A swap turned back part way goes on from the size and the
// opacity it has. Nothing moves on the first render, and reduced motion swaps at once.
//
// In a row that wraps, a part too wide to stand beside its neighbors goes to a line of its own; it
// slides there, and the row opens under it, on the same motion.
//
// At rest an inline swap draws no box of its own (`display: contents`), so its page lays out as if it
// were not there. `block` is a box of its own, one column wide.
//
// A class, since only getSnapshotBeforeUpdate reads the page before React changes it.
import { Component, createRef, type ReactNode, type Ref } from "react";
import { canMove, ghostOf, MOVE, opacityOf, whenOver } from "@/lib/oneMove";

type Props = {
  /** Names what is shown. A new name swaps the content. */
  view: string;
  /** Within one view, a new value moves the box to its new size (a line that got longer). */
  moves?: string;
  block?: boolean;
  /** A selector for what both views hold in the same place, such as a heading: it never fades. */
  still?: string;
  className?: string;
  children?: ReactNode;
};
type Size = { width: number; height: number; left: number; right: number; top: number };
type Place = { left: number; top: number; bottom: number };
/** A row that wraps: the swap's own item in it, and where each item stands. */
type Line = { row: HTMLElement; item: Element; height: string; at: Map<HTMLElement, Place> };
type Snap = { size: Size; opacity: number; back: number; ghost: HTMLElement | null; width: number; left: number; line: Line | null; wrapping: boolean };

/** The box around what an element with no box of its own draws. */
function drawn(el: Element): Size {
  const r = [...el.children].filter((c) => c.getClientRects().length > 0).map((c) => c.getBoundingClientRect());
  if (r.length === 0) return { width: 0, height: 0, left: 0, right: 0, top: 0 };
  const left = Math.min(...r.map((x) => x.left));
  const right = Math.max(...r.map((x) => x.right));
  const top = Math.min(...r.map((x) => x.top));
  return { left, right, top, width: right - left, height: Math.max(...r.map((x) => x.bottom)) - top };
}

/** The wrapping row the box is in, a few levels up at most, or null when it stands alone. */
function lineOf(box: HTMLElement, size: Size): Line | null {
  let item: HTMLElement = box;
  for (let n = 0; n < 4 && item.parentElement; n++, item = item.parentElement) {
    const row = item.parentElement;
    const css = getComputedStyle(row);
    if (!css.display.endsWith("flex") || css.flexWrap === "nowrap") continue;
    const at = new Map<HTMLElement, Place>();
    for (const el of [...row.children] as HTMLElement[]) {
      if (el === box) at.set(el, { left: size.left, top: size.top, bottom: size.top + size.height });
      else if (el.getClientRects().length > 0) at.set(el, el.getBoundingClientRect());
    }
    if (at.size > 1) return { row, item, height: css.height, at };
  }
  return null;
}
/** Who stands beside the swap's item, on its line of the row. */
function beside(line: Line): HTMLElement[] {
  const own = line.at.get(line.item as HTMLElement);
  if (!own) return [];
  return [...line.at].filter(([el, p]) => el !== line.item && p.top < own.bottom - 1 && p.bottom > own.top + 1).map(([el]) => el);
}
/** Whether the swap's item went to another line of its row: other neighbors stand beside it. */
function changedLine(was: Line, now: Line): boolean {
  const a = beside(was);
  const b = beside(now);
  return was.row === now.row && (a.length !== b.length || a.some((el) => !b.includes(el)));
}

/** What fades in: the whole view, or everything in it but what stays. */
function arrivals(el: Element, still: string | undefined): Element[] {
  if (!still) return [el];
  return [...el.children].flatMap((c) => (c.matches(still) ? [] : c.querySelector(still) ? arrivals(c, still) : [c]));
}

export class Swap extends Component<Props> {
  private box = createRef<HTMLElement>();
  private inner = createRef<HTMLElement>();
  private ghost: { view: string; el: HTMLElement } | null = null;
  private anims: Animation[] = [];
  private forget: (() => void) | null = null;
  private row: HTMLElement | null = null;

  getSnapshotBeforeUpdate(prev: Readonly<Props>): Snap | null {
    const swapped = prev.view !== this.props.view;
    if (!swapped && prev.moves === this.props.moves) return null;
    const box = this.box.current;
    const inner = this.inner.current;
    if (!box || !inner || !canMove()) return null;
    const moving = box.hasAttribute("data-moving");
    const size: Size = moving || this.props.block ? box.getBoundingClientRect() : drawn(inner);
    const line = this.props.block ? null : lineOf(box, size);
    const faded = arrivals(inner, prev.still)[0];
    const ghost = swapped ? ghostOf(inner) : null;
    if (ghost && prev.still) ghost.querySelectorAll<HTMLElement>(prev.still).forEach((n) => (n.style.visibility = "hidden"));
    return {
      size: { width: size.width, height: size.height, left: size.left, right: size.right, top: size.top },
      left: moving ? inner.getBoundingClientRect().left : size.left,
      line,
      wrapping: this.row !== null,
      opacity: faded ? opacityOf(faded) : 1,
      // Turned back part way: the part coming back goes on from the opacity its copy has.
      back: this.ghost && this.ghost.view === this.props.view ? opacityOf(this.ghost.el) : 0,
      ghost,
      width: moving ? inner.getBoundingClientRect().width : size.width,
    };
  }

  componentDidUpdate(prev: Readonly<Props>, _state: unknown, snap?: Snap | null) {
    const swapped = prev.view !== this.props.view;
    if (!swapped && prev.moves === this.props.moves) return;
    const kept = swapped ? null : this.ghost;
    this.stop(kept?.el);
    const box = this.box.current;
    const inner = this.inner.current;
    // Nothing may move now (reduced motion came on part way), so the old part's copy goes too.
    if (!snap || !box || !inner) return kept?.el.remove();
    // A section that holds its old height for a Back (lib/useHeld.ts) has the room already: growing
    // into it would move the reader's place (K-1029), so its content is there at once.
    const hold = box.closest("[data-held]");
    if (hold && Number.parseFloat(getComputedStyle(hold).minHeight) > 0) return kept?.el.remove();
    if (kept) kept.el.style.display = "none";
    const from = snap.size;
    const to: Size = this.props.block ? box.getBoundingClientRect() : drawn(inner);
    const line = snap.line ? lineOf(box, to) : null;
    if (kept) kept.el.style.display = "";
    // Not on screen (a closed fold, a hidden tab): nothing to move.
    if (from.width === 0 && from.height === 0 && to.width === 0 && to.height === 0) return kept?.el.remove();
    // A line that changed but takes the same room.
    if (!swapped && !kept && Math.abs(from.width - to.width) < 0.5 && Math.abs(from.height - to.height) < 0.5) return;

    box.setAttribute("data-moving", "");
    const frames: Keyframe[] = [{ height: `${from.height}px` }, { height: `${to.height}px` }];
    box.style.height = `${to.height}px`;
    if (snap.line && line && (snap.wrapping || changedLine(snap.line, line))) {
      this.wrap(box, inner, snap, to, snap.line, line);
    } else if (!this.props.block) {
      box.style.width = `${to.width}px`;
      frames[0]!.width = `${from.width}px`;
      frames[1]!.width = `${to.width}px`;
      // The edge that stays: the right one in a column of buttons at a table's end.
      const end = from.width > 0 && to.width > 0 && Math.abs(from.right - to.right) < Math.abs(from.left - to.left) - 0.5;
      box.style.justifyItems = end ? "end" : "start";
      // Each part keeps its own width, a hair over so that its lines never break anew.
      inner.style.width = `${to.width + 0.5}px`;
      if (snap.ghost) snap.ghost.style.width = `${snap.width + 0.5}px`;
    }
    this.anims.push(box.animate(frames, MOVE));
    for (const el of arrivals(inner, this.props.still)) {
      const start = swapped ? snap.back : snap.opacity;
      if (start < 1) this.anims.push(el.animate([{ opacity: start }, { opacity: 1 }], MOVE));
    }
    if (snap.ghost) {
      this.ghost = { view: prev.view, el: snap.ghost };
      box.appendChild(snap.ghost);
      this.anims.push(snap.ghost.animate([{ opacity: snap.opacity }, { opacity: 0 }], { ...MOVE, fill: "forwards" }));
    } else if (kept) {
      this.ghost = kept;
      this.anims.push(kept.el.animate([{ opacity: opacityOf(kept.el) }, { opacity: 0 }], { ...MOVE, fill: "forwards" }));
    }
    this.forget = whenOver(this.anims, () => this.stop());
  }

  /**
   * The new part takes a line of its own, or comes back beside its neighbors. A width that grows
   * would wrap in one frame, so the page is laid out as wrapped for the whole move: the row's height
   * goes from the old one to the new, and each item from where it stood to where it will.
   */
  private wrap(box: HTMLElement, inner: HTMLElement, snap: Snap, to: Size, was: Line, now: Line) {
    const { row } = now;
    this.row = row;
    const wide = Math.max(snap.size.width, to.width);
    box.style.width = `${wide}px`;
    box.style.justifyItems = "start";
    box.style.overflowX = "visible";
    inner.style.width = `${to.width + 0.5}px`;
    row.style.alignContent = "flex-start";
    const held = box.getBoundingClientRect();
    inner.style.translate = `${to.left - held.left}px`;
    if (snap.ghost) {
      snap.ghost.style.width = `${snap.width + 0.5}px`;
      snap.ghost.style.translate = `${snap.left - held.left}px`;
    }
    const fill = { ...MOVE, fill: "both" as const };
    const stands = [...now.at.keys()].map((el) => ({ el, r: el.getBoundingClientRect() }));
    for (const { el, r } of stands) {
      const a = was.at.get(el) ?? r;
      const b = now.at.get(el)!;
      // The swap's own item only rises or falls: its two parts keep their own left edges.
      const x = (p: { left: number }) => (el === now.item ? 0 : p.left - r.left);
      this.anims.push(el.animate([{ translate: `${x(a)}px ${a.top - r.top}px` }, { translate: `${x(b)}px ${b.top - r.top}px` }], fill));
    }
    this.anims.push(row.animate([{ height: was.height }, { height: now.height }], fill));
  }

  componentWillUnmount() {
    this.stop();
  }

  /** Ends any motion at once: the box takes its own size again and the copy goes. */
  private stop(keep?: HTMLElement) {
    this.forget?.();
    this.forget = null;
    for (const a of this.anims) a.cancel();
    this.anims = [];
    if (this.ghost && this.ghost.el !== keep) this.ghost.el.remove();
    this.ghost = null;
    this.row?.style.removeProperty("align-content");
    this.row = null;
    const box = this.box.current;
    if (!box) return;
    box.removeAttribute("data-moving");
    for (const p of ["width", "height", "justify-items", "overflow-x"]) box.style.removeProperty(p);
    for (const p of ["width", "translate"]) this.inner.current?.style.removeProperty(p);
  }

  render() {
    const { view, block, still, className, children } = this.props;
    const Tag = block ? "div" : "span";
    return (
      <Tag ref={this.box as Ref<HTMLDivElement>} className={["k-swap", block && "k-swap-block", className].filter(Boolean).join(" ")}>
        <Tag key={still ? "still" : view} ref={this.inner as Ref<HTMLDivElement>} className="k-swap-view">
          {children}
        </Tag>
      </Tag>
    );
  }
}
