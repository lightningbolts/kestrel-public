"use client";
// The address box with suggestions as the reader types (decision 0133). An ARIA 1.2 combobox: the
// text field owns a listbox of up to five full addresses, chosen with the mouse or with the arrow
// keys and Enter; Escape closes the list. Suggestions come from our own route
// (/api/address-suggestions), never from a third party in the browser, after MIN_SUGGEST
// characters and a 300 ms pause. Without JavaScript this is a plain text field.
//
// A pick fills the field with the full line and calls `onPick`. The hidden `suggested` field
// carries the pick (encodeSuggestion) to a form post, so the server can use the suggestion's
// point when the Census Geocoder cannot match the line.
import { useEffect, useId, useRef, useState, type KeyboardEvent } from "react";
import { flushSync } from "react-dom";
import { encodeSuggestion, MIN_SUGGEST, normalizeLine, type AddressSuggestion } from "@/lib/address-suggest";
import { SUGGEST_COPY } from "@/lib/finder-copy";
import { useMarkedGlide } from "@/lib/glide";
import { useExitRef } from "@/lib/menuExit";
import { SearchSpinner } from "./Searching";

const DELAY_MS = 300;

export type AddressComboboxProps = {
  id: string;
  name?: string;
  className?: string;
  placeholder?: string;
  /** The state the reader is looking at, to put its addresses first. A function is read per request. */
  state?: string | null | (() => string | null);
  /** Called after a pick fills the field. */
  onPick?: (s: AddressSuggestion) => void;
  /**
   * Close the suggestion popover, as when the page shows its own "Did you mean" list and the same
   * options must not appear twice (K-613, finding F21).
   */
  closeList?: boolean;
};

export function AddressCombobox({ id, name = "address", className, placeholder, state, onPick, closeList = false }: AddressComboboxProps) {
  const listId = useId();
  const [value, setValue] = useState("");
  const [list, setList] = useState<AddressSuggestion[]>([]);
  const [open, setOpen] = useState(false);
  const [active, setActive] = useState(-1);
  // One shade slides to the chosen suggestion, as in the menus (K-473).
  const listEl = useRef<HTMLUListElement>(null);
  // The card fades out as it closes, and the field shows a search under way (K-1031).
  const pop = useRef<HTMLDivElement>(null);
  const popRef = useExitRef(pop);
  const [busy, setBusy] = useState(false);
  const [picked, setPicked] = useState<AddressSuggestion | null>(null);
  // The line the reader last picked or asked about, so a pick does not ask again.
  const asked = useRef("");
  const stateRef = useRef(state);
  stateRef.current = state;

  // The page's "Did you mean" list replaced the popover (K-613, finding F21): close it so the same
  // options are not drawn in two places.
  useEffect(() => {
    if (!closeList) return;
    setOpen(false);
    setActive(-1);
  }, [closeList]);

  useEffect(() => {
    const q = normalizeLine(value);
    if (q.length < MIN_SUGGEST || q === asked.current) {
      if (q.length < MIN_SUGGEST) {
        setList([]);
        setOpen(false);
      }
      return;
    }
    const ctrl = new AbortController();
    const timer = setTimeout(async () => {
      asked.current = q;
      setBusy(true);
      const s = stateRef.current;
      const st = typeof s === "function" ? s() : s;
      try {
        // A POST body, so the typed line never lands in a URL, a log, or the browser's history or cache.
        const res = await fetch("/api/address-suggestions", {
          method: "POST",
          headers: { "content-type": "application/json" },
          body: JSON.stringify({ q, state: st ?? null }),
          signal: ctrl.signal,
        });
        const body = (await res.json()) as { suggestions?: AddressSuggestion[] };
        const next = Array.isArray(body.suggestions) ? body.suggestions : [];
        setList(next);
        setActive(-1);
        setOpen(next.length > 0);
      } catch {
        // Aborted, offline, or rate limited: no suggestions, and the box still submits.
      }
      if (!ctrl.signal.aborted) setBusy(false);
    }, DELAY_MS);
    return () => {
      clearTimeout(timer);
      ctrl.abort();
      setBusy(false);
    };
  }, [value]);

  function choose(s: AddressSuggestion) {
    asked.current = normalizeLine(s.line);
    // Render the filled field and the hidden pick now, so a form submitted from onPick sends them.
    flushSync(() => {
      setValue(s.line);
      setPicked(s);
      setOpen(false);
      setActive(-1);
    });
    onPick?.(s);
  }

  function onKeyDown(e: KeyboardEvent<HTMLInputElement>) {
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      if (list.length === 0) return;
      e.preventDefault();
      if (!open) {
        setOpen(true);
        setActive(e.key === "ArrowDown" ? 0 : list.length - 1);
        return;
      }
      const step = e.key === "ArrowDown" ? 1 : -1;
      setActive((i) => {
        // -1 is the text field itself; the arrows cycle through the list and back to it.
        const n = i + step;
        return n < -1 ? list.length - 1 : n >= list.length ? -1 : n;
      });
    } else if (e.key === "Enter") {
      if (open && active >= 0 && list[active]) {
        e.preventDefault();
        choose(list[active]);
      }
    } else if (e.key === "Escape") {
      if (open) {
        // Closing the list uses up the key: the map's own Escape handler must not also see it.
        e.preventDefault();
        e.stopPropagation();
        setOpen(false);
        setActive(-1);
      }
    }
  }

  const shown = open && list.length > 0;
  useMarkedGlide(listEl, '[aria-selected="true"]', `${shown}:${active}:${list.length}`);
  const optionId = (i: number) => `${listId}-o${i}`;
  return (
    <div className={`addr-combo${className ? ` ${className}` : ""}`}>
      <input
        id={id}
        name={name}
        type="text"
        role="combobox"
        aria-autocomplete="list"
        aria-expanded={shown}
        aria-controls={listId}
        aria-activedescendant={shown && active >= 0 ? optionId(active) : undefined}
        autoComplete="street-address"
        placeholder={placeholder}
        maxLength={200}
        value={value}
        onChange={(e) => {
          setValue(e.target.value);
          setPicked(null);
        }}
        onKeyDown={onKeyDown}
        onBlur={() => setOpen(false)}
        onFocus={() => setOpen(list.length > 0 && !picked)}
      />
      {picked ? <input type="hidden" name="suggested" value={encodeSuggestion(picked)} /> : null}
      {busy ? <span className="addr-combo-busy"><SearchSpinner /></span> : null}
      {/* The field always names a list that is in the page; the keys let the open one leave with its fade. */}
      <div key={shown ? "open" : "closed"} ref={shown ? popRef : undefined} className="addr-combo-pop" hidden={!shown}>
        <ul ref={listEl} id={listId} role="listbox" aria-label={SUGGEST_COPY.listLabel} aria-busy={busy}>
          {list.map((s, i) => (
            <li
              key={`${s.line}|${i}`}
              id={optionId(i)}
              role="option"
              aria-selected={i === active}
              // Keep focus in the field, so the click lands before the blur closes the list.
              onMouseDown={(e) => e.preventDefault()}
              onClick={() => choose(s)}
              onMouseEnter={() => setActive(i)}
            >
              {s.line}
            </li>
          ))}
        </ul>
        <p className="addr-combo-credit">{SUGGEST_COPY.attribution}</p>
      </div>
      <span className="sr-only" role="status" aria-live="polite">
        {shown ? (list.length === 1 ? SUGGEST_COPY.countOne : SUGGEST_COPY.countMany.replace("{n}", String(list.length))) : ""}
      </span>
    </div>
  );
}
