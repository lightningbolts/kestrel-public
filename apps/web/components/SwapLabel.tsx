"use client";
// K-1030 (decision 0901): a button label that changes for a moment, such as Copy to Copied. Every
// word sits in one grid cell, so the slot is as wide as the longest word and the button never
// changes size; the shown word fades in as the last one fades out (controls.css, `.swap`). The
// hidden words are aria-hidden, so the button's name is only the shown word.
import { useState } from "react";

export function SwapLabel({ words, shown }: { words: readonly string[]; shown: string }) {
  return (
    <span className="swap">
      {words.map((w) => (
        <span key={w} aria-hidden={w === shown ? undefined : true}>
          {w}
        </span>
      ))}
    </span>
  );
}

/**
 * A value that returns to `rest` after `ms`. Saying it again restarts the time, so a second copy
 * keeps "Copied" for its full time instead of an earlier timer cutting it short.
 */
export function useBrief<T>(rest: T, ms: number): [T, (value: T) => void] {
  const [value, setValue] = useState(rest);
  // The timer lives in a state box, not a ref, so the hook is only useState (light test harnesses).
  const [box] = useState<{ timer: ReturnType<typeof setTimeout> | null }>(() => ({ timer: null }));
  const say = (next: T) => {
    if (box.timer) clearTimeout(box.timer);
    setValue(next);
    box.timer = setTimeout(() => {
      box.timer = null;
      setValue(rest);
    }, ms);
  };
  return [value, say];
}
