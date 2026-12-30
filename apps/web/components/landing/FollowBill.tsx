"use client";
// One bill through a workspace (decision 0857). On a wide screen the section is pinned and the scroll
// picks the step; on a phone the steps are a list under a bar that keeps the bill's stage. Without
// scripts, or with reduced motion, every step shows in full.
import { Fragment, useEffect, useRef, useState, type ReactNode } from "react";
import { clamp } from "./motion";

export type FollowStep = { title: string; text: ReactNode; name: string; panel: ReactNode; stage: string; date: string; done: number };
const HEAD = 57;
const STAGES = 8;
/** The same condition as landing.css's pinned layout. */
const PINNED = "(min-width: 901px) and (prefers-reduced-motion: no-preference)";

export function FollowBill({ head, bill, steps }: { head: ReactNode; bill: ReactNode; steps: FollowStep[] }) {
  const root = useRef<HTMLElement>(null);
  const [on, setOn] = useState(0);
  const [pinned, setPinned] = useState(false);

  useEffect(() => {
    const el = root.current;
    if (!el) return;
    const media = window.matchMedia(PINNED);
    const items = [...el.querySelectorAll(".step")];
    let id = 0;
    const read = () => {
      id = 0;
      const r = el.getBoundingClientRect();
      if (r.bottom < 0 || r.top > window.innerHeight) return;
      if (media.matches) {
        const span = r.height - (el.firstElementChild as HTMLElement).offsetHeight;
        setOn(Math.min(items.length - 1, Math.floor(clamp((HEAD - r.top) / Math.max(1, span)) * items.length)));
      } else {
        let n = 0;
        items.forEach((s, i) => {
          if (s.getBoundingClientRect().top < window.innerHeight * 0.45) n = i;
        });
        setOn(n);
      }
    };
    const ask = () => {
      if (!id) id = requestAnimationFrame(read);
    };
    const mode = () => {
      setPinned(media.matches);
      ask();
    };
    mode();
    window.addEventListener("scroll", ask, { passive: true });
    window.addEventListener("resize", ask);
    media.addEventListener("change", mode);
    return () => {
      cancelAnimationFrame(id);
      window.removeEventListener("scroll", ask);
      window.removeEventListener("resize", ask);
      media.removeEventListener("change", mode);
    };
  }, []);

  function jump(i: number) {
    const el = root.current;
    if (!el) return;
    const r = el.getBoundingClientRect();
    const span = r.height - (el.firstElementChild as HTMLElement).offsetHeight;
    window.scrollTo({ top: r.top + window.scrollY - HEAD + (span * (i + 0.5)) / steps.length, behavior: "smooth" });
  }

  const now = steps[on]!;
  return (
    <section ref={root} className="follow" aria-labelledby="follow-h">
      <div className="follow-pin">
        <div className="k-wrap">
          <Fragment key="head">{head}</Fragment>
          <ol className="follow-g">
            <li className="follow-win" aria-hidden="true">
              <div className="follow-win-h">
                <Fragment key="bill">{bill}</Fragment>
                <p className="follow-win-d">
                  <b>{now.stage}</b> <span>{now.date}</span>
                </p>
                <div className="follow-win-b">
                  {Array.from({ length: STAGES }, (_, i) => (
                    <i key={i} className={i < now.done ? "on" : undefined} />
                  ))}
                </div>
              </div>
            </li>
            {steps.map((s, i) => (
              <li key={s.title} className={i === on ? "step on" : "step"}>
                <div className="step-cap">
                  <h3>
                    {pinned ? (
                      <button type="button" className="step-t" aria-expanded={i === on} onClick={() => jump(i)}>
                        {s.title}
                      </button>
                    ) : (
                      <span className="step-t">{s.title}</span>
                    )}
                  </h3>
                  <div className="step-cap-b">
                    <p>{s.text}</p>
                  </div>
                </div>
                <div className="step-pan" role="group" aria-label={s.name}>
                  <p className="step-pan-t">
                    {s.name}
                    <span>{s.date}</span>
                  </p>
                  <Fragment key="panel">{s.panel}</Fragment>
                </div>
              </li>
            ))}
          </ol>
        </div>
      </div>
    </section>
  );
}
