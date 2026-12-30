"use client";
// Parts that open, close, or swap in place (K-1044 decision 0912, K-1048 decision 0915).
//
// `Unfold` is a part that opens in place, such as the topic alert editor or its preview's answer. It
// unfolds on Kestrel's reveal motion (styles/reveal.css): its height grows from nothing while it
// fades in and rises 3 px, over the reveal's 220 ms on the shared curve, so what is under it slides
// down instead of jumping. `closing` plays it backward, then calls `onClosed`, so the caller removes
// it and moves focus once it has gone. While it moves, its content is clipped to the growing box;
// once it has settled nothing is clipped, so a focus ring or a menu inside shows whole.
//
// `Grow` is one element (a row, a note, a list, a form) that comes and goes in the page's flow: it
// grows from nothing when it arrives, and folds to nothing before it leaves, on the same motion.
//
// One move (K-1048): when one part replaces another, the old one folds and the new one unfolds in
// the same frame on the same curve. Each height is its full height times the curve's progress, so
// the sum moves in one direction, straight from the old height to the new, and what is under it
// slides once. Under reduced motion both open and close at once.
import { useCallback, useEffect, useLayoutEffect, useRef, useState, type CSSProperties, type ElementType, type HTMLAttributes, type ReactNode } from "react";
import { whenOver } from "@/lib/oneMove";
import { REVEAL_MS } from "@/lib/reveal";

export function reducedMotion(): boolean {
  return typeof window !== "undefined" && !!window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
}

// Layout effects measure before the first paint; on the server there is nothing to measure.
const useBeforePaint = typeof window === "undefined" ? useEffect : useLayoutEffect;

/**
 * Turns a running animation back in this frame. `reverse()` waits a frame before it turns, so the
 * part would go on one frame the old way; setting the rate turns it at once, from where it is.
 */
function turn(anim: Animation): void {
  anim.playbackRate = -anim.playbackRate;
}

/** The element's own running CSS animation called `name`, if any (not its children's). */
function running(el: Element | null, ...names: string[]): Animation | undefined {
  if (!el || typeof el.getAnimations !== "function") return undefined;
  return el.getAnimations().find((a) => names.includes((a as CSSAnimation).animationName));
}

export function Unfold({
  children,
  closing = false,
  onClosed,
  className,
}: {
  children: ReactNode;
  /** True to fold it away; `onClosed` runs once it has. */
  closing?: boolean;
  onClosed?: () => void;
  className?: string;
}) {
  const [moving, setMoving] = useState(true);
  const closed = useRef(onClosed);
  closed.current = onClosed;
  const box = useRef<HTMLDivElement>(null);
  // Still unfolding (K-1048 review): closed now, it turns back from where it is, playing its own
  // unfold backward, instead of folding from full height.
  const [opening, setOpening] = useState(false);
  const [turned, setTurned] = useState(false);

  useEffect(() => {
    if (reducedMotion()) {
      setMoving(false);
      return;
    }
    const t = setTimeout(() => setMoving(false), REVEAL_MS + 40);
    return () => clearTimeout(t);
  }, []);
  useBeforePaint(() => {
    if (running(box.current, "k-unfold")) setOpening(true);
  }, []);

  useBeforePaint(() => {
    if (!opening) return;
    const anim = running(box.current, "k-unfold");
    if (!closing) {
      // Asked for again while it was turned back: it opens from where it is.
      if (turned && anim) turn(anim);
      return setTurned(false);
    }
    if (!anim) return setOpening(false);
    setTurned(true);
    turn(anim);
    return whenOver([anim], () => closed.current?.());
  }, [closing, opening]);

  useEffect(() => {
    if (!closing || turned || opening) return;
    if (reducedMotion()) {
      closed.current?.();
      return;
    }
    const t = setTimeout(() => closed.current?.(), REVEAL_MS);
    return () => clearTimeout(t);
  }, [closing, turned, opening]);

  return (
    <div
      ref={box}
      className={["k-unfold", closing && !opening && !turned ? "k-folding" : null, className].filter(Boolean).join(" ")}
      data-moving={moving || closing ? "" : undefined}
      // Folding away, it takes no keys, clicks, or focus (K-1044 review, Codex 2).
      inert={closing || undefined}
      onAnimationEnd={(e) => {
        if (e.target === e.currentTarget && e.animationName === "k-unfold" && !turned) setOpening(false);
      }}
    >
      <div className="k-unfold-in">{children}</div>
    </div>
  );
}

type Phase = "in" | "still" | "out" | "gone";

/**
 * One element that grows in when it arrives and folds away before it leaves (K-1048). `show` false
 * folds it, then it renders nothing and `onGone` runs; `show` true again grows it back. Turned back
 * part way, it plays its own motion backward from the height and opacity it has. It grows on its
 * first render only when `appear` is true then (false for what the page loaded with). On its way out
 * it takes no keys, clicks, or focus and is not read out.
 */
export function Grow({
  as: Tag = "div",
  show,
  appear = false,
  onGone,
  sideways,
  keep = false,
  boxRef,
  className,
  style,
  children,
  ...rest
}: {
  as?: "div" | "li" | "ul" | "p" | "section";
  show: boolean;
  appear?: boolean;
  onGone?: () => void;
  /** A media query: where it matches, the part opens in width instead (a field in a row, K-1051). */
  sideways?: string;
  /** Folded away, it stays in the page, hidden, with what it holds: a row whose form still runs (K-1051). */
  keep?: boolean;
  /** Gets the element, for a caller that measures it. */
  boxRef?: (el: HTMLElement | null) => void;
  children: ReactNode;
} & HTMLAttributes<HTMLElement> & { [data: `data-${string}`]: string | undefined }) {
  const ref = useRef<HTMLElement | null>(null);
  const setRef = useCallback(
    (el: HTMLElement | null) => {
      ref.current = el;
      boxRef?.(el);
    },
    [boxRef],
  );
  const [phase, setPhase] = useState<Phase>(() => (show ? (appear && !reducedMotion() ? "in" : "still") : "gone"));
  // The motion's class and the element's own height and borders, measured before the first painted frame.
  const [motion, setMotion] = useState<{ cls: string; height: string; borders?: string; width?: string } | null>(null);
  const gone = useRef(onGone);
  gone.current = onGone;
  const shown = useRef(show);

  useBeforePaint(() => {
    if (show === shown.current) return;
    shown.current = show;
    if (reducedMotion()) {
      setMotion(null);
      setPhase(show ? "still" : "gone");
      if (!show) gone.current?.();
      return;
    }
    // Part way through a motion: play it backward from where it is.
    const anim = motion ? running(ref.current, motion.cls) : undefined;
    if (anim) turn(anim);
    else setMotion(null);
    setPhase(show ? "in" : "out");
  }, [show]);

  useBeforePaint(() => {
    if ((phase !== "in" && phase !== "out") || motion || !ref.current) return;
    const { height, width, borderTopWidth, borderBottomWidth } = getComputedStyle(ref.current);
    const cls = phase === "in" ? "k-grow" : "k-shrink";
    if (sideways && window.matchMedia?.(sideways).matches) setMotion({ cls: `${cls}-x`, height, width });
    else setMotion({ cls, height, borders: `${(Number.parseFloat(borderTopWidth) || 0) + (Number.parseFloat(borderBottomWidth) || 0)}px` });
  }, [phase, motion, sideways]);

  // The end of the motion, whichever way it ran and whatever ended it.
  const end = useRef<() => void>(() => undefined);
  end.current = () => {
    setMotion(null);
    if (phase === "in") setPhase("still");
    else if (phase === "out") {
      setPhase("gone");
      gone.current?.();
    }
  };
  // Before paint, so that leaving the page forgets the motion before its animation is cancelled.
  useBeforePaint(() => {
    if (!motion) return;
    // No animation runs (the browser has none for it): it is over at once.
    const anim = running(ref.current, motion.cls);
    return whenOver(anim ? [anim] : [], () => end.current());
  }, [motion]);

  const away = phase === "gone";
  // Only what was in the page is kept: a part on its way in for the first time mounts as it shows, so
  // that it and what is inside it are measured in the same frame, at their full height.
  const there = useRef(show);
  const hidden = away && !(keep && there.current);
  useBeforePaint(() => {
    there.current = !hidden;
  });
  if (hidden) return null;
  const El = Tag as ElementType;
  return (
    <El
      ref={setRef}
      className={[className, motion?.cls].filter(Boolean).join(" ") || undefined}
      {...rest}
      style={motion ? ({ ...style, "--k-h": motion.height, "--k-b": motion.borders, "--k-w": motion.width } as CSSProperties) : away ? { ...style, display: "none" } : style}
      inert={phase === "out" || away || undefined}
      aria-hidden={phase === "out" || away || undefined}
    >
      {children}
    </El>
  );
}
