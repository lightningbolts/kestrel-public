"use client";
// "Where bills stop": every square is one bill, sorted to the stage it reached as the section
// scrolls in (decision 0857). The list with its figures and bars is the page; this draws over it.
import { useEffect, useRef, type ReactNode } from "react";
import { clamp, easeInOut, fitCanvas, frameLoop, mix, prefersStill } from "./motion";

export function StageSquares({ counts, enacted, children }: { counts: number[]; enacted: number; children: ReactNode }) {
  const box = useRef<HTMLDivElement>(null);
  const canvas = useRef<HTMLCanvasElement>(null);

  useEffect(() => {
    const el = box.current;
    const cv = canvas.current;
    const x = cv?.getContext("2d");
    if (!el || !cv || !x) return;
    const rows = [...el.querySelectorAll<HTMLElement>(".stages-dots")];
    const total = counts.reduce((a, b) => a + b, 0);
    const still = prefersStill();
    // A fixed shuffle, so the squares start from the same places on every visit.
    let seed = 7;
    const random = () => (seed = (seed * 16807) % 2147483647) / 2147483647;
    const order = Array.from({ length: total }, (_, i) => i);
    for (let i = total - 1; i > 0; i--) {
      const j = Math.floor(random() * (i + 1));
      [order[i], order[j]] = [order[j]!, order[i]!];
    }
    const lag = order.map(random);
    const to = new Float32Array(total * 2);
    const from = new Float32Array(total * 2);
    let pitch = 7;
    let p = still ? 1 : 0;
    let seen = false;
    const loop = frameLoop(frame);
    const kick = () => {
      if (seen) loop.ask();
    };

    function lay() {
      const width = rows[0]!.clientWidth;
      const narrow = width < 480;
      pitch = narrow ? 5 : 7;
      const columns = Math.max(1, Math.floor(width / pitch));
      rows.forEach((r, i) => (r.style.height = `${Math.ceil(counts[i]! / columns) * pitch}px`));
      const o = el!.getBoundingClientRect();
      const across = Math.ceil(Math.sqrt((total * o.width) / o.height));
      const fx = o.width / across;
      const fy = o.height / Math.ceil(total / across);
      let k = 0;
      rows.forEach((r, i) => {
        const d = r.getBoundingClientRect();
        const left = d.left - o.left;
        const top = d.top - o.top + (narrow ? 0 : 3);
        for (let j = 0; j < counts[i]!; j++, k++) {
          to[k * 2] = left + (j % columns) * pitch;
          to[k * 2 + 1] = top + Math.floor(j / columns) * pitch;
          const q = order[k]!;
          from[k * 2] = (q % across) * fx;
          from[k * 2 + 1] = Math.floor(q / across) * fy;
        }
      });
    }

    function frame() {
      const r = el!.getBoundingClientRect();
      const vh = window.innerHeight;
      const goal = still ? 1 : clamp((vh * 0.92 - r.top) / (Math.min(r.height, vh * 0.8) * 0.55 + vh * 0.42));
      const d = goal - p;
      p = Math.abs(d) < 0.001 ? goal : p + d * 0.14;
      fitCanvas(cv!, x!);
      const style = getComputedStyle(el!);
      const grey = style.getPropertyValue("--line-strong");
      const navy = style.getPropertyValue("--navy");
      const size = pitch - (pitch < 6 ? 1.4 : 2);
      let k = 0;
      counts.forEach((n, i) => {
        x!.fillStyle = i === enacted ? navy : grey;
        for (let j = 0; j < n; j++, k++) {
          const q = easeInOut(clamp(p * 1.7 - lag[k]! * 0.45 - i * 0.035));
          x!.fillRect(mix(from[k * 2]!, to[k * 2]!, q), mix(from[k * 2 + 1]!, to[k * 2 + 1]!, q), size, size);
        }
      });
      el!.style.setProperty("--in", clamp(p * 3 - 2).toFixed(3));
      if (p !== goal) kick();
    }

    lay();
    const resized = new ResizeObserver(() => {
      lay();
      kick();
    });
    resized.observe(el);
    const visible = new IntersectionObserver(([e]) => {
      seen = e?.isIntersecting ?? false;
      kick();
    }, { rootMargin: "80px" });
    visible.observe(el);
    window.addEventListener("scroll", kick, { passive: true });
    const scheme = window.matchMedia("(prefers-color-scheme: dark)");
    scheme.addEventListener("change", kick);
    const themed = new MutationObserver(kick);
    themed.observe(document.documentElement, { attributeFilter: ["data-theme"] });
    return () => {
      loop.stop();
      resized.disconnect();
      visible.disconnect();
      themed.disconnect();
      window.removeEventListener("scroll", kick);
      scheme.removeEventListener("change", kick);
    };
  }, [counts, enacted]);

  return (
    <div ref={box} className="stages">
      <canvas ref={canvas} aria-hidden="true" />
      {children}
    </div>
  );
}
