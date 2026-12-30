"use client";
// A themed select for forms (design spec section 4): a custom menu with a check on the chosen
// item, arrow keys, Enter, and Esc, and optional help text on a second line. The value goes in a
// hidden input, so it works inside a plain <form>. `submitOnChange` submits that form on a choice,
// for a filter menu that needs no separate button. The closed button is as wide as its longest
// option, so choosing one never shifts the layout (design spec section 10).
//
// Until the page hydrates, and for good with scripts off, a native <select> with the same name,
// options, and value lies over the closed button and fills it exactly, so the control keeps its
// width, height, and look and still submits its form. Only one of the two carries the name at a
// time. A native choice submits nothing on its own, so a form whose menus submit on change also
// needs a submit button for readers without scripts, such as one in a <noscript> (decision 0067).
//
// Both forms carry data-toggle (K-645, lib/toggleGuard.ts): a choice made on the native select
// before the page hydrates is kept, and the hydrated menu applies it as if chosen there, so a menu
// that changes the view does so through the router instead of being lost.
import { useEffect, useId, useLayoutEffect, useRef, useState, useSyncExternalStore } from "react";
import { placeMenu } from "@/lib/menuPlacement";
import { useListGlide } from "@/lib/glide";
import { useExitRef } from "@/lib/menuExit";
import { scrollWithin } from "@/lib/scrollWithin";
import { sizerLabels } from "@/lib/selSizer";
// Only the guard's type: the guard itself is the head script's window.__kToggle, so reading it here
// keeps lib/toggleGuard's script text out of every page that draws a menu (K-964).
import type { ToggleGuardApi } from "@/lib/toggleGuard";

const toggleGuard = (): ToggleGuardApi | undefined =>
  typeof window === "undefined" ? undefined : (window as unknown as { __kToggle?: ToggleGuardApi }).__kToggle;

export type MenuOption = { value: string; label: string; help?: string };

const noSubscribe = () => () => {};
/** False on the server and while hydrating, true once the page's scripts run. */
export function useHydrated(): boolean {
  return useSyncExternalStore(
    noSubscribe,
    () => true,
    () => false,
  );
}

/**
 * The next option after index `from` whose label starts with the typed key, or -1. `from` is -1
 * when nothing is chosen, so the search starts at the first option.
 */
export function nextStartingWith(options: MenuOption[], key: string, from: number): number {
  const k = key.toLowerCase();
  for (let step = 1; step <= options.length; step++) {
    const i = (from + step) % options.length;
    if (options[i]!.label.toLowerCase().startsWith(k)) return i;
  }
  return -1;
}

export function MenuSelect({
  name,
  options,
  defaultValue,
  value: controlled,
  markClass,
  label,
  placeholder = "Choose",
  onChange,
  submitOnChange,
  form,
  disabled = false,
  id,
}: {
  /** The form field's name; a menu that only drives the page (a demo, a map) needs none. */
  name?: string;
  options: MenuOption[];
  defaultValue?: string;
  /**
   * K-964: the chosen value, for a menu something else can also set (the home map sets it when a
   * state is clicked). The menu shows it, and a choice calls onChange for the owner to store.
   */
  value?: string;
  /** K-964: a class for the closed button from the chosen value, such as the position mark's. */
  markClass?: (value: string) => string;
  label: string;
  placeholder?: string;
  onChange?: (value: string) => void;
  submitOnChange?: boolean;
  /** The id of the form the value belongs to, for a menu placed outside it. */
  form?: string;
  /** K-841: a menu that cannot change while its form is busy (the Ask panel's model picker). */
  disabled?: boolean;
  /** K-841: the id of the closed button, for a <label htmlFor>. */
  id?: string;
}) {
  const hydrated = useHydrated();
  const [own, setValue] = useState(controlled ?? defaultValue ?? "");
  const value = controlled ?? own;
  // A new default from the page (a link cleared the filters) replaces the chosen value.
  const [shownDefault, setShownDefault] = useState(defaultValue);
  if (shownDefault !== defaultValue) {
    setShownDefault(defaultValue);
    setValue(defaultValue ?? "");
  }
  const [open, setOpen] = useState(false);
  const [active, setActive] = useState(0);
  const root = useRef<HTMLDivElement>(null);
  const button = useRef<HTMLButtonElement>(null);
  const list = useRef<HTMLUListElement>(null);
  // The list fades out as it closes (K-473).
  const listRef = useExitRef(list);
  const input = useRef<HTMLInputElement>(null);
  const listId = useId();
  // The native select shown before hydration, kept after it is gone so its early choice can be taken.
  const native = useRef<HTMLSelectElement | null>(null);

  useEffect(() => {
    if (!open) return;
    const close = (e: MouseEvent) => {
      if (!root.current?.contains(e.target as Node)) setOpen(false);
    };
    document.addEventListener("mousedown", close);
    return () => document.removeEventListener("mousedown", close);
  }, [open]);

  // Open on the side with room, before paint, so the menu never runs off screen or gets clipped by a table.
  useLayoutEffect(() => {
    if (!open) return;
    const place = () => placeMenu(button.current, list.current, 320, { float: true });
    place();
    const onScroll = (e: Event) => {
      if (e.target instanceof Node && list.current?.contains(e.target)) return;
      place();
    };
    window.addEventListener("scroll", onScroll, true);
    window.addEventListener("resize", place);
    return () => {
      window.removeEventListener("scroll", onScroll, true);
      window.removeEventListener("resize", place);
    };
  }, [open]);
  // One highlight slides to the active option, as the segmented control's thumb does (K-463).
  useListGlide(list, open, active);

  // A long menu scrolls, so keep the active option in view.
  useEffect(() => {
    if (open) scrollWithin(list.current, list.current?.children[active]);
  }, [open, active]);

  // A choice made on the native select before hydration happens now, through the menu (K-645).
  const early = useRef(false);
  useEffect(() => {
    if (!hydrated || early.current) return;
    early.current = true;
    const v = toggleGuard()?.take(native.current) ?? null;
    if (v !== null && v !== value && options.some((o) => o.value === v)) apply(v);
  });

  function choose(next: string) {
    setOpen(false);
    button.current?.focus({ preventScroll: true });
    apply(next);
  }

  function apply(next: string) {
    setValue(next);
    onChange?.(next);
    if (submitOnChange && input.current && next !== value) {
      // Set the hidden input now: the state update lands after this handler returns.
      input.current.value = next;
      input.current.form?.requestSubmit();
    }
  }

  function onKey(e: React.KeyboardEvent) {
    const letter = e.key.length === 1 && /\S/.test(e.key) && !e.metaKey && !e.ctrlKey && !e.altKey;
    if (!open) {
      const chosen = options.findIndex((o) => o.value === value);
      if (["ArrowDown", "ArrowUp", "Enter", " "].includes(e.key)) {
        e.preventDefault();
        setActive(Math.max(0, chosen));
        setOpen(true);
      } else if (letter) {
        // Typing a letter on the closed menu opens it at the next option that starts with it. A
        // key no option starts with, such as / for search, is left to the page.
        const i = nextStartingWith(options, e.key, chosen);
        if (i < 0) return;
        e.preventDefault();
        setActive(i);
        setOpen(true);
      }
      return;
    }
    if (e.key === "Escape") {
      e.preventDefault();
      setOpen(false);
    } else if (e.key === "Tab") {
      // Tab moves on, as from a native select, and the list closes behind it (K-964 review).
      setOpen(false);
    } else if (e.key === "ArrowDown") {
      e.preventDefault();
      setActive((a) => (a + 1) % options.length);
    } else if (e.key === "ArrowUp") {
      e.preventDefault();
      setActive((a) => (a + options.length - 1) % options.length);
    } else if (e.key === "Enter" || e.key === " ") {
      e.preventDefault();
      const o = options[active];
      if (o) choose(o.value);
    } else if (letter) {
      // Typing a letter moves to the next option that starts with it.
      const i = nextStartingWith(options, e.key, active);
      if (i >= 0) setActive(i);
    }
  }

  const chosen = options.find((o) => o.value === value);
  const sizer = (
    <span className="sel-sizer">
      {sizerLabels([placeholder, ...options.map((o) => o.label)]).map((l, i) => (
        <span key={i} aria-hidden="true">
          {l}
        </span>
      ))}
      <span className="sel-current">{chosen?.label ?? placeholder}</span>
    </span>
  );
  if (!hydrated) {
    // The closed button only sizes and draws the box; the native select over it is the control.
    return (
      <div className="sel sel-static">
        <button type="button" tabIndex={-1} aria-hidden="true" className={markClass?.(value)}>
          {sizer}
        </button>
        <select
          ref={(el) => {
            if (el) native.current = el;
          }}
          name={name}
          form={form}
          aria-label={label}
          defaultValue={value}
          className="sel-native"
          data-toggle=""
        >
          {chosen ? null : <option value={value}>{placeholder}</option>}
          {options.map((o) => (
            <option key={o.value} value={o.value}>
              {o.label}
            </option>
          ))}
        </select>
      </div>
    );
  }
  return (
    <div
      className="sel"
      ref={root}
      onKeyDown={onKey}
      // Focus that moves to another control closes the list, so two menus are never open together.
      // A press on an option moves focus nowhere (relatedTarget null) and the click still lands.
      onBlur={(e) => {
        if (open && e.relatedTarget instanceof Node && !root.current?.contains(e.relatedTarget)) setOpen(false);
      }}
      data-toggle=""
    >
      <input ref={input} type="hidden" name={name} form={form} value={value} />
      <button
        ref={button}
        id={id}
        type="button"
        className={markClass?.(value)}
        disabled={disabled}
        aria-haspopup="listbox"
        aria-expanded={open}
        aria-controls={listId}
        aria-label={`${label}: ${chosen?.label ?? placeholder}`}
        onClick={() => setOpen((o) => !o)}
      >
        {sizer}
      </button>
      {open ? (
        <ul ref={listRef} role="listbox" id={listId} aria-label={label}>
          {options.map((o, i) => (
            <li
              key={o.value}
              role="option"
              aria-selected={o.value === value}
              className={i === active ? "active" : undefined}
              onMouseEnter={() => setActive(i)}
              onClick={() => choose(o.value)}
            >
              {o.label}
              {o.help ? <small>{o.help}</small> : null}
            </li>
          ))}
        </ul>
      ) : null}
    </div>
  );
}
