"use client";
// The two totals and the bar under the organization page's roll call (decision 0857). The seats fill
// by CSS animation, and the totals follow that animation's own clock, so they never disagree. The
// server draws the final count, which is what a reader without motion or scripts sees.
import { useEffect, useRef, type ReactNode } from "react";
import { clamp, frameLoop, prefersStill } from "./motion";

/** The seats' animation (landing.css, .roll-seat i): the first delay, the step, and when a seat shows. */
const FIRST = 700;
const STEP = 78;
const SHOWS = 150;
/** The totals fade in after this long (landing.css, .roll-n). A script that starts later leaves them final. */
const HIDDEN = 600;

export function RollCount({ votes, children }: { votes: string[]; children: ReactNode }) {
  const foot = useRef<HTMLDivElement>(null);
  const ayes = votes.filter((v) => v === "Aye").length;
  const nays = votes.length - ayes;

  useEffect(() => {
    const el = foot.current;
    const seat = el?.closest(".roll")?.querySelector(`.roll-seat[data-last] i`);
    const clock = seat?.getAnimations()[0];
    if (!el || !clock || prefersStill() || Number(clock.currentTime ?? HIDDEN) >= HIDDEN) return;
    const [aye, nay] = [...el.querySelectorAll<HTMLElement>(".roll-n b")];
    const [ayeBar, nayBar] = [...el.querySelectorAll<HTMLElement>(".roll-bar i")];
    if (!aye || !nay || !ayeBar || !nayBar) return;
    let was = -1;
    const show = (k: number) => {
      if (k === was) return;
      was = k;
      const a = votes.slice(0, k).filter((v) => v === "Aye").length;
      aye.textContent = String(a);
      nay.textContent = String(k - a);
      ayeBar.style.setProperty("--k", String(a / ayes));
      nayBar.style.setProperty("--k", String((k - a) / nays));
    };
    const loop = frameLoop(() => {
      const t = clock.currentTime;
      const k = typeof t === "number" ? clamp(Math.floor((t - FIRST - SHOWS) / STEP) + 1, 0, votes.length) : votes.length;
      show(k);
      if (k < votes.length) loop.ask();
    });
    loop.ask();
    return () => {
      loop.stop();
      show(votes.length);
    };
  }, [votes, ayes, nays]);

  return (
    <div ref={foot} className="roll-foot">
      <p className="roll-n" aria-hidden="true">
        <b>{ayes}</b>
        <span>Aye</span>
      </p>
      <div className="roll-mid">
        <div className="roll-bar" aria-hidden="true">
          <i className="a" />
          <i className="n" />
          <u />
        </div>
        {children}
      </div>
      <p className="roll-n" aria-hidden="true">
        <b>{nays}</b>
        <span>Nay</span>
      </p>
    </div>
  );
}
