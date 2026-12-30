"use client";
// A themed menu that takes several values (design spec section 4), for list filters: a check on
// each chosen item, an "any" item that clears the choice, arrow keys, Enter or Space to toggle, and
// Esc to close. The menu stays open while the reader toggles, and each toggle goes to `onChange`
// at once, so a filter applies with no button to press. The closed button names the one choice,
// or counts several ("3 legislatures"), and is as wide as its longest text, so a choice never
// shifts the layout (design spec section 10). The value goes in a hidden input, comma-separated.
//
// Until the page hydrates, and for good with scripts off, a native single <select> with the same
// name lies over the closed button, as in MenuSelect (decision 0067). It shows and submits the
// first chosen value only: a reader without scripts picks one value at a time.
import { useEffect, useId, useLayoutEffect, useRef, useState, useSyncExternalStore } from "react";
import { MAX_FILTER_VALUES } from "@/lib/filter-values";
import { placeMenu } from "@/lib/menuPlacement";
import { useListGlide } from "@/lib/glide";
import { useExitRef } from "@/lib/menuExit";
import { scrollWithin } from "@/lib/scrollWithin";
import type { MenuOption } from "@/components/MenuSelect";
import { sizerLabels } from "@/lib/selSizer";

const noSubscribe = () => () => {};
function useHydrated(): boolean {
  return useSyncExternalStore(
    noSubscribe,
    () => true,
    () => false,
  );
}

/** The closed button's text: the "any" label, the one chosen label, or a count. */
export function multiLabel(options: MenuOption[], values: readonly string[], anyLabel: string, many: string): string {
  if (values.length === 0) return anyLabel;
  if (values.length === 1) return options.find((o) => o.value === values[0])?.label ?? anyLabel;
  return `${values.length} ${many}`;
}

/**
 * The choice after the reader toggles `value` ("" is the "any" item, which clears it), or null to
 * refuse. Values stay in the order the reader chose them: a new one goes last, so the first choice
 * stays first (the people page charts the first legislature chosen). A page that wants one address
 * per set of choices puts them in its own order (lib/bill-filters.ts). The address keeps at most
 * MAX_FILTER_VALUES, so a value past that is refused rather than pushing out an earlier one.
 */
export function toggleValue(chosen: readonly string[], value: string): string[] | null {
  if (value === "") return [];
  if (chosen.includes(value)) return chosen.filter((v) => v !== value);
  if (chosen.length >= MAX_FILTER_VALUES) return null;
  return [...chosen, value];
}

export function MultiMenuSelect({
  name,
  options,
  values,
  label,
  anyLabel,
  many,
  onChange,
  form,
}: {
  name: string;
  /** The choices, without the "any" item, which the menu adds first. */
  options: MenuOption[];
  /** The chosen values, as the address has them. */
  values: readonly string[];
  label: string;
  /** The first item, which clears the choice: "All legislatures". */
  anyLabel: string;
  /** The plural noun for a count on the closed button: "legislatures". */
  many: string;
  onChange?: (values: string[]) => void;
  form?: string;
}) {
  const hydrated = useHydrated();
  const known = values.filter((v) => options.some((o) => o.value === v));
  const [chosen, setChosen] = useState<string[]>(known);
  // New values from the page (Back, Clear filters) replace the reader's choice.
  const key = known.join(",");
  const [shownKey, setShownKey] = useState(key);
  if (shownKey !== key) {
    setShownKey(key);
    setChosen(known);
  }
  const [open, setOpen] = useState(false);
  const [active, setActive] = useState(0);
  const root = useRef<HTMLDivElement>(null);
  const button = useRef<HTMLButtonElement>(null);
  const list = useRef<HTMLUListElement>(null);
  // The list fades out as it closes (K-473).
  const listRef = useExitRef(list);
  const listId = useId();
  // Row 0 is the "any" item; row i + 1 is options[i].
  const rows = [{ value: "", label: anyLabel } as MenuOption, ...options];

  useEffect(() => {
    if (!open) return;
    const close = (e: MouseEvent) => {
      if (!root.current?.contains(e.target as Node)) setOpen(false);
    };
    document.addEventListener("mousedown", close);
    return () => document.removeEventListener("mousedown", close);
  }, [open]);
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
  useEffect(() => {
    if (open) scrollWithin(list.current, list.current?.children[active]);
  }, [open, active]);

  function toggle(value: string) {
    const next = toggleValue(chosen, value);
    if (next === null) return;
    setChosen(next);
    onChange?.(next);
  }

  function onKey(e: React.KeyboardEvent) {
    if (!open) {
      if (["ArrowDown", "ArrowUp", "Enter", " "].includes(e.key)) {
        e.preventDefault();
        setActive(chosen.length ? Math.max(0, options.findIndex((o) => o.value === chosen[0]) + 1) : 0);
        setOpen(true);
      }
      return;
    }
    if (e.key === "Escape" || e.key === "Tab") {
      if (e.key === "Escape") e.preventDefault();
      setOpen(false);
      if (e.key === "Escape") button.current?.focus({ preventScroll: true });
    } else if (e.key === "ArrowDown") {
      e.preventDefault();
      setActive((a) => (a + 1) % rows.length);
    } else if (e.key === "ArrowUp") {
      e.preventDefault();
      setActive((a) => (a + rows.length - 1) % rows.length);
    } else if (e.key === "Enter" || e.key === " ") {
      e.preventDefault();
      const r = rows[active];
      if (r) toggle(r.value);
    } else if (e.key.length === 1 && /\S/.test(e.key) && !e.metaKey && !e.ctrlKey) {
      const k = e.key.toLowerCase();
      for (let step = 1; step <= rows.length; step++) {
        const i = (active + step) % rows.length;
        if (rows[i]!.label.toLowerCase().startsWith(k)) {
          setActive(i);
          break;
        }
      }
    }
  }

  const text = multiLabel(options, chosen, anyLabel, many);
  // At the limit, the items not chosen are dimmed and refuse a click.
  const full = chosen.length >= MAX_FILTER_VALUES;
  const sizer = (
    <span className="sel-sizer">
      {sizerLabels([anyLabel, ...options.map((o) => o.label), ...(options.length > 1 ? [`${options.length} ${many}`] : [])]).map(
        (l, i) => (
          <span key={i} aria-hidden="true">
            {l}
          </span>
        ),
      )}
      <span className="sel-current">{text}</span>
    </span>
  );
  if (!hydrated) {
    return (
      <div className="sel sel-static">
        <button type="button" tabIndex={-1} aria-hidden="true">
          {sizer}
        </button>
        <select name={name} form={form} aria-label={label} defaultValue={chosen[0] ?? ""} className="sel-native">
          {rows.map((o) => (
            <option key={o.value} value={o.value}>
              {o.label}
            </option>
          ))}
        </select>
      </div>
    );
  }
  return (
    <div className="sel" ref={root} onKeyDown={onKey}>
      <input type="hidden" name={name} form={form} value={chosen.join(",")} />
      <button
        ref={button}
        type="button"
        aria-haspopup="listbox"
        aria-expanded={open}
        aria-controls={listId}
        aria-label={`${label}: ${text}`}
        onClick={() => setOpen((o) => !o)}
      >
        {sizer}
      </button>
      {open ? (
        <ul ref={listRef} role="listbox" id={listId} aria-label={label} aria-multiselectable="true">
          {rows.map((o, i) => (
            <li
              key={o.value || "(any)"}
              role="option"
              aria-selected={o.value === "" ? chosen.length === 0 : chosen.includes(o.value)}
              aria-disabled={full && o.value !== "" && !chosen.includes(o.value) ? true : undefined}
              className={i === active ? "active" : undefined}
              onMouseEnter={() => setActive(i)}
              onMouseDown={(e) => e.preventDefault()}
              onClick={() => toggle(o.value)}
            >
              {o.label}
              {o.help ? <small>{o.help}</small> : null}
            </li>
          ))}
          {full ? (
            <li role="presentation" className="note">
              Up to {MAX_FILTER_VALUES} can be selected. Clear one to pick another.
            </li>
          ) : null}
        </ul>
      ) : null}
    </div>
  );
}
