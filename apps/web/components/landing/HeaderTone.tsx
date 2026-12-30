"use client";
// The public header takes a dark band's colors while it sits over one (decision 0857). The server
// sets data-head="dark" on <main>, so the first paint is right; this keeps it true on scroll. The
// attribute lives on the page's own <main>, so leaving the page clears it.
import { useEffect } from "react";

/** The header's height: a band counts once its edge passes under it. */
const HEAD = 57;

export function HeaderTone() {
  useEffect(() => {
    const main = document.querySelector<HTMLElement>("main#main[data-head]");
    if (!main) return;
    const bands = [...main.querySelectorAll<HTMLElement>(".dark-band")];
    let id = 0;
    const read = () => {
      id = 0;
      const dark = bands.some((b) => {
        const r = b.getBoundingClientRect();
        return r.top < HEAD + 1 && r.bottom > HEAD + 1;
      });
      const next = dark ? "dark" : "paper";
      if (main.dataset.head !== next) main.dataset.head = next;
    };
    const ask = () => {
      if (!id) id = requestAnimationFrame(read);
    };
    read();
    window.addEventListener("scroll", ask, { passive: true });
    window.addEventListener("resize", ask);
    return () => {
      cancelAnimationFrame(id);
      window.removeEventListener("scroll", ask);
      window.removeEventListener("resize", ask);
    };
  }, []);
  return null;
}
