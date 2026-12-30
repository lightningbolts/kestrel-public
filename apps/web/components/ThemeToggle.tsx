"use client";
// The color scheme switch (docs/decisions/0038-frame-and-formatting.md). "Device" follows the
// browser's prefers-color-scheme; "Light" and "Dark" override it with data-theme on <html>, which
// globals.css reads. The choice stays in this browser only (localStorage), so a page render never
// depends on it and the shared cache stays cookie-free.
import { useEffect, useState } from "react";
import { THEME_KEY as KEY } from "@/lib/theme";
import { SegThumb } from "@/components/SegThumb";

type Choice = "device" | "light" | "dark";

const CHOICES: { value: Choice; label: string }[] = [
  { value: "device", label: "Device" },
  { value: "light", label: "Light" },
  { value: "dark", label: "Dark" },
];

export function ThemeToggle() {
  const [choice, setChoice] = useState<Choice>("device");

  useEffect(() => {
    const t = document.documentElement.dataset.theme;
    // Reading the attribute the head script set is a sync from outside React, once.
    if (t === "light" || t === "dark") setChoice(t);
  }, []);

  function pick(next: Choice) {
    setChoice(next);
    const root = document.documentElement;
    try {
      if (next === "device") localStorage.removeItem(KEY);
      else localStorage.setItem(KEY, next);
    } catch {
      // Storage can be off; the choice then lasts for this page only.
    }
    if (next === "device") delete root.dataset.theme;
    else root.dataset.theme = next;
  }

  return (
    <div className="seg theme" role="group" aria-label="Color scheme">
      <SegThumb />
      {CHOICES.map((c) => (
        <button key={c.value} type="button" aria-pressed={choice === c.value} onClick={() => pick(c.value)}>
          {c.label}
        </button>
      ))}
    </div>
  );
}
