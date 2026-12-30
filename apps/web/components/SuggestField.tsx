"use client";
// A text field with a short list of suggestions (K-964): the site's own popover in place of the
// browser's <datalist>. It is an ARIA 1.2 combobox like the address box (AddressCombobox) and wears
// its menu card, rounded rows and sliding highlight. The list is fixed and local: it filters as the
// reader types, ArrowDown opens it, Enter takes the marked row, Escape closes it. Anything typed is
// kept, so a value not in the list is still the value (a model the list does not name yet).
import { useId, useRef, useState, type InputHTMLAttributes, type KeyboardEvent } from "react";
import { useMarkedGlide } from "@/lib/glide";
import { useExitRef } from "@/lib/menuExit";

/** The suggestions shown for what is typed: those that contain it, or all when it names one exactly. */
export function suggestionsFor(all: readonly string[], typed: string): string[] {
  const q = typed.trim().toLowerCase();
  if (!q || all.some((s) => s.toLowerCase() === q)) return [...all];
  return all.filter((s) => s.toLowerCase().includes(q));
}

type Props = Omit<InputHTMLAttributes<HTMLInputElement>, "value" | "onChange" | "list" | "role"> & {
  id: string;
  value: string;
  suggestions: readonly string[];
  onValue: (value: string) => void;
  /** The list's accessible name. */
  listLabel: string;
};

export function SuggestField({ id, value, suggestions, onValue, listLabel, onKeyDown, onBlur, onFocus, disabled, ...rest }: Props) {
  const listId = useId();
  const [open, setOpen] = useState(false);
  const [active, setActive] = useState(-1);
  const listEl = useRef<HTMLUListElement>(null);
  // The card fades out as it closes, as every menu does (K-1031).
  const pop = useRef<HTMLDivElement>(null);
  const popRef = useExitRef(pop);
  const shown = suggestionsFor(suggestions, value);
  const isOpen = open && !disabled && shown.length > 0;
  useMarkedGlide(listEl, '[aria-selected="true"]', `${isOpen}:${active}:${shown.length}`);
  const optionId = (i: number) => `${listId}-o${i}`;

  function choose(s: string) {
    onValue(s);
    setOpen(false);
    setActive(-1);
  }

  function onKey(e: KeyboardEvent<HTMLInputElement>) {
    onKeyDown?.(e);
    if (e.defaultPrevented) return;
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      if (shown.length === 0) return;
      e.preventDefault();
      if (!isOpen) {
        setOpen(true);
        setActive(e.key === "ArrowDown" ? 0 : shown.length - 1);
        return;
      }
      const step = e.key === "ArrowDown" ? 1 : -1;
      // -1 is the field itself; the arrows cycle through the list and back to it.
      setActive((i) => {
        const n = i + step;
        return n < -1 ? shown.length - 1 : n >= shown.length ? -1 : n;
      });
    } else if (e.key === "Enter") {
      if (isOpen && active >= 0 && shown[active] !== undefined) {
        e.preventDefault();
        choose(shown[active]!);
      }
    } else if (e.key === "Escape" && isOpen) {
      e.preventDefault();
      e.stopPropagation();
      setOpen(false);
      setActive(-1);
    }
  }

  return (
    <div className="addr-combo suggest-field">
      <input
        id={id}
        {...rest}
        type="text"
        role="combobox"
        aria-autocomplete="list"
        aria-expanded={isOpen}
        aria-controls={listId}
        aria-activedescendant={isOpen && active >= 0 ? optionId(active) : undefined}
        disabled={disabled}
        value={value}
        onChange={(e) => {
          onValue(e.target.value);
          setOpen(true);
          setActive(-1);
        }}
        onKeyDown={onKey}
        onClick={() => setOpen((o) => !o)}
        onFocus={onFocus}
        onBlur={(e) => {
          setOpen(false);
          setActive(-1);
          onBlur?.(e);
        }}
      />
      {/* The field always names a list that is in the page; the keys let the open one leave with its fade. */}
      <div key={isOpen ? "open" : "closed"} ref={isOpen ? popRef : undefined} className="addr-combo-pop" hidden={!isOpen}>
        <ul ref={listEl} id={listId} role="listbox" aria-label={listLabel}>
          {shown.map((s, i) => (
            <li
              key={s}
              id={optionId(i)}
              role="option"
              aria-selected={i === active}
              // Keep focus in the field, so the click lands before the blur closes the list.
              onMouseDown={(e) => e.preventDefault()}
              onMouseEnter={() => setActive(i)}
              onClick={() => choose(s)}
            >
              {s}
            </li>
          ))}
        </ul>
      </div>
    </div>
  );
}
