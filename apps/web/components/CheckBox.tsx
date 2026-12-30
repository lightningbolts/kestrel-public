// Kestrel's own check box (K-944): a real input, so it keeps its name, value, keyboard, label, and
// form submit with or without scripts, drawn by Kestrel instead of the browser. Server-safe.
import type { ComponentProps } from "react";

export function CheckBox(props: Omit<ComponentProps<"input">, "type" | "className">) {
  return (
    <span className="kbox">
      <input type="checkbox" {...props} />
      <svg viewBox="0 0 12 12" aria-hidden="true" focusable="false">
        <path d="M2.5 6.2 4.9 8.6 9.6 3.6" />
      </svg>
    </span>
  );
}
