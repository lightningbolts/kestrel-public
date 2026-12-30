"use client";
// The connections explorer's record picker (K-884; K-1031, decision 0902): an ARIA combobox over the
// global search and the explorer's own rules and agencies, which are asked at the same time. The
// first answer shows at once. One highlight slides between the rows, across the headings, for the
// mouse and the arrow keys. While a newer search runs the old rows stay, dimmed.
import { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";
import type { EntityKind } from "@/lib/data/connections";
import { mergeRecent, orderOptions, readRecent, suggestionList, withRulePicks, type Picked } from "@/lib/connections/search";
import { PICKER_COPY } from "@/lib/connections/copy";
import { useMarkedGlide } from "@/lib/glide";
import { useExitRef } from "@/lib/menuExit";
import { scrollWithin } from "@/lib/scrollWithin";
import type { SearchResponse } from "@/lib/search";
import { ClearButton, Matched, SearchShimmer, SearchSpinner } from "./Searching";

export const KIND_LABELS: Record<EntityKind, string> = {
  bill: "Bill",
  person: "Legislator",
  committee: "Committee",
  statute: "Statute",
  organization: "Organization",
  lobbyist: "Lobbyist or firm",
  rule: "Rule",
  agency: "Agency",
};

const RECENT_KEY = "kestrel.connections.recent";
const WAIT_MS = 180;
/** The tallest the list grows, in pixels, where the window has the room. */
const TALLEST = 320;

function browserRecent(): Picked[] {
  try {
    return readRecent(localStorage.getItem(RECENT_KEY));
  } catch {
    return [];
  }
}

const shortLabel = (label: string) => (label.length > 64 ? `${label.slice(0, 63)}…` : label);
const keyOf = (p: Picked) => `${p.kind}:${p.id}`;

/**
 * The rows once another answer arrives. Before the reader is on a row they take the usual order;
 * after that nothing above or under the pointer moves, and what is new goes to the end.
 */
export function joinAnswers(shown: Picked[], search: Picked[] | null, rules: Picked[] | null, onRow: boolean): Picked[] {
  const all = withRulePicks(search ?? [], rules ?? []);
  if (!onRow) return all;
  const have = new Set(shown.map(keyOf));
  return [...shown, ...all.filter((p) => !have.has(keyOf(p)))];
}

type Found = { q: string; items: Picked[]; done: boolean; failed: boolean };

export function RecordPicker({
  id,
  label,
  placeholder,
  suggestions = [],
  value,
  other = null,
  onPick,
}: {
  id: string;
  label: string;
  placeholder: string;
  suggestions?: Picked[];
  value: Picked | null;
  /** The record picked in the other field: never suggested here. */
  other?: Picked | null;
  onPick: (picked: Picked | null) => void;
}) {
  const selectedLabel = shortLabel(value?.label ?? "");
  const [query, setQuery] = useState(selectedLabel);
  const [found, setFound] = useState<Found | null>(null);
  const foundRef = useRef(found);
  foundRef.current = found;
  const [busy, setBusy] = useState(false);
  const [recent, setRecent] = useState<Picked[]>([]);
  const [open, setOpen] = useState(false);
  const [active, setActive] = useState(-1);
  const activeRef = useRef(active);
  activeRef.current = active;
  const input = useRef<HTMLInputElement>(null);
  const panel = useRef<HTMLDivElement>(null);
  const list = useRef<HTMLDivElement>(null);
  const panelRef = useExitRef(panel);
  const listId = `${id}-options`;
  const q = query.trim();
  const { map, history } = suggestionList(q ? [] : suggestions, recent, [value, other]);
  const options = q ? (found?.items ?? []) : [...map, ...history];
  const expanded = open && (!q || q.length >= 2);
  const waiting = q.length >= 2 && (busy || found === null);
  // Rows of older words stay in view, dimmed, but nobody can choose one: the answer to what is typed
  // may put another record in its place.
  const stale = q.length >= 2 && found !== null && found.q !== q;
  const marked = stale ? -1 : active;
  const settled = q.length >= 2 && !busy && found !== null && found.q === q;
  const message = !q
    ? options.length ? "" : PICKER_COPY.hint
    : settled && found.failed ? PICKER_COPY.failed
    : settled && options.length === 0 ? PICKER_COPY.none(q)
    : "";

  useEffect(() => {
    setQuery(selectedLabel);
  }, [value?.kind, value?.id, selectedLabel]);

  // New words, or a closed list, mark no row. An arrow key that opens the list keeps the row it marks.
  useEffect(() => setActive(-1), [q]);
  useEffect(() => {
    if (!open) setActive(-1);
  }, [open]);

  // Two answers, asked for together. Old rows stay until one of them has something to show.
  useEffect(() => {
    if (q.length < 2) setFound(null);
    // The answer already here is not asked for again, as when the field gets its focus back.
    const known = foundRef.current;
    if (!open || q.length < 2 || (known?.q === q && known.done && !known.failed)) {
      setBusy(false);
      return;
    }
    const ctrl = new AbortController();
    setBusy(true);
    const timer = setTimeout(() => {
      let search: Picked[] | null = null;
      let rules: Picked[] | null = null;
      let failed = false;
      let left = 2;
      const arrived = () => {
        if (ctrl.signal.aborted) return;
        left -= 1;
        const done = left === 0;
        setFound((was) => {
          const mine = was?.q === q ? was.items : [];
          const items = joinAnswers(mine, search, rules, mine.length > 0 && activeRef.current >= 0);
          return items.length || done ? { q, items, done, failed } : was;
        });
        if (done) setBusy(false);
      };
      const get = async <T,>(url: string): Promise<T> => {
        const res = await fetch(url, { signal: ctrl.signal });
        if (!res.ok) throw new Error(String(res.status));
        return (await res.json()) as T;
      };
      get<SearchResponse>(`/api/search?q=${encodeURIComponent(q)}`)
        .then((body) => { search = orderOptions(body.groups.flatMap((g) => g.items), q); }, () => { failed = true; })
        .finally(arrived);
      // Rules and agencies have their own quick lookup by name, beside the global search.
      get<{ picks?: Picked[] }>(`/api/connections?q=${encodeURIComponent(q)}`)
        .then((body) => { rules = body.picks ?? []; }, () => undefined)
        .finally(arrived);
    }, WAIT_MS);
    return () => {
      clearTimeout(timer);
      ctrl.abort();
    };
  }, [q, open]);

  // The reader is on a row until the pointer leaves the list or new words clear the mark.
  const [left, setLeft] = useState(false);
  const on = marked >= 0 && !left;
  const half = q.length >= 2 && found?.q === q && !found.done;
  const stand = useRef({ on, half });
  stand.current = { on, half };
  const placeRef = useRef<(() => void) | null>(null);

  // The list opens on the side with room, and its height follows its rows.
  useLayoutEffect(() => {
    const el = panel.current;
    const inner = list.current?.parentElement;
    const field = input.current;
    if (!expanded || !el || !inner || !field) return;
    const place = () => {
      const rect = field.getBoundingClientRect();
      const below = window.innerHeight - rect.bottom;
      // The room above ends at the header that stays on screen, which would cover the first rows.
      const above = rect.top - (parseFloat(getComputedStyle(field).scrollMarginTop) || 0);
      const up = below < TALLEST + 8 && above > below;
      el.toggleAttribute("data-up", up);
      const room = Math.max(120, Math.min(TALLEST, (up ? above : below) - 12));
      const border = el.offsetHeight - el.clientHeight;
      // A list that opens upward stands on the field, so a new height moves its rows. It keeps the
      // height it has while the reader is on a row, and takes all its room between the two answers, so
      // the second fills in below. Once they have settled, its rows sit against the field.
      const { on, half } = stand.current;
      const now = parseFloat(el.style.height);
      const fit = Math.min(room, inner.offsetHeight + border);
      el.style.height = `${!up ? fit : on && now ? Math.min(now, room) : half ? room : fit}px`;
    };
    // The first height is set at once; the next ones glide.
    el.dataset.still = "";
    placeRef.current = place;
    place();
    void el.offsetHeight;
    delete el.dataset.still;
    const sizes = typeof ResizeObserver === "undefined" ? null : new ResizeObserver(place);
    sizes?.observe(inner);
    window.addEventListener("resize", place);
    window.addEventListener("scroll", place, true);
    return () => {
      placeRef.current = null;
      sizes?.disconnect();
      window.removeEventListener("resize", place);
      window.removeEventListener("scroll", place, true);
    };
  }, [expanded]);

  useLayoutEffect(() => placeRef.current?.(), [on, half]);

  // A row marked by the key that opened the list comes into view with it.
  useLayoutEffect(() => {
    if (expanded && activeRef.current >= 0) scrollWithin(panel.current, list.current?.querySelector('[aria-selected="true"]'));
  }, [expanded]);

  useMarkedGlide(list, '[aria-selected="true"]', `${expanded}:${marked}:${options.map(keyOf).join()}`);
  const optionId = useCallback((i: number) => `${listId}-${i}`, [listId]);

  function pick(opt: Picked) {
    const next = mergeRecent(browserRecent(), opt);
    setRecent(next);
    try {
      localStorage.setItem(RECENT_KEY, JSON.stringify(next));
    } catch {
      // Storage can be unavailable in private browsing.
    }
    onPick(opt);
    setQuery(shortLabel(opt.label));
    setOpen(false);
  }

  function clear() {
    setQuery("");
    onPick(null);
    setRecent(browserRecent());
    setOpen(true);
    input.current?.focus();
  }

  function move(index: number) {
    setLeft(false);
    setActive(index);
    // The first row brings its heading into view with it.
    if (index === 0 && panel.current) panel.current.scrollTop = 0;
    else scrollWithin(panel.current, document.getElementById(optionId(index)));
  }

  function onKeyDown(e: React.KeyboardEvent<HTMLInputElement>) {
    if (e.key === "Escape") {
      e.preventDefault();
      setOpen(false);
    } else if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      setOpen(true);
      if (!options.length || stale) return;
      move(e.key === "ArrowDown" ? (active + 1) % options.length : active <= 0 ? options.length - 1 : active - 1);
    } else if (e.key === "Enter" && expanded && options[marked]) {
      e.preventDefault();
      pick(options[marked]);
    }
  }

  const row = (opt: Picked, i: number) => (
    <div
      key={keyOf(opt)}
      id={optionId(i)}
      role="option"
      aria-selected={marked === i}
      aria-disabled={stale || undefined}
      className="conn-opt"
      // Movement marks a row; a list that changes under a resting pointer marks nothing.
      onMouseMove={() => {
        if (stale) return;
        setLeft(false);
        setActive(i);
      }}
      // Keep the focus in the field, so the click lands before the blur closes the list.
      onMouseDown={(e) => e.preventDefault()}
      onClick={() => !stale && pick(opt)}
    >
      <span className="conn-kind">{KIND_LABELS[opt.kind]}</span>
      <span className="conn-opt-label">
        {q ? <Matched text={opt.label} q={found?.q ?? q} /> : opt.label}
        <span className="conn-context">{opt.context}</span>
      </span>
    </div>
  );

  return (
    <div className="conn-picker">
      <label className="label-inline" htmlFor={id}>{label}</label>
      <div className="conn-picker-wrap">
        <input
          ref={input}
          id={id}
          type="text"
          inputMode="search"
          enterKeyHint="search"
          role="combobox"
          aria-autocomplete="list"
          aria-expanded={expanded}
          aria-controls={listId}
          aria-describedby={`${id}-context`}
          aria-activedescendant={expanded && options[marked] ? optionId(marked) : undefined}
          value={query}
          placeholder={placeholder}
          autoComplete="off"
          spellCheck={false}
          onFocus={() => {
            setRecent(browserRecent());
            setOpen(!value || query !== selectedLabel);
          }}
          onBlur={() => setOpen(false)}
          onChange={(e) => {
            setQuery(e.target.value);
            setOpen(true);
            if (!e.target.value.trim()) onPick(null);
          }}
          onKeyDown={onKeyDown}
        />
        <span className="conn-field-end">
          {expanded && waiting ? <SearchSpinner /> : null}
          {query ? <ClearButton label={PICKER_COPY.clear(label)} onClear={clear} /> : null}
        </span>
        <span className="sr-only" role="status">
          {expanded ? (waiting ? PICKER_COPY.searching : message || PICKER_COPY.count(options.length)) : ""}
        </span>
        {expanded ? (
          <div ref={panelRef} className="conn-suggest" onMouseLeave={() => setLeft(true)}>
            <div className="conn-suggest-in">
              <div ref={list} id={listId} role="listbox" aria-label={label} aria-busy={waiting} className="conn-suggest-list">
                {q ? options.map(row) : (
                  <>
                    {map.length ? (
                      <div role="group" aria-labelledby={`${listId}-map`}>
                        <div id={`${listId}-map`} role="presentation" className="conn-suggest-heading">{PICKER_COPY.fromMap}</div>
                        {map.map(row)}
                      </div>
                    ) : null}
                    {history.length ? (
                      <div role="group" aria-labelledby={`${listId}-recent`}>
                        <div id={`${listId}-recent`} role="presentation" className="conn-suggest-heading">{PICKER_COPY.recent}</div>
                        {history.map((opt, i) => row(opt, map.length + i))}
                      </div>
                    ) : null}
                  </>
                )}
              </div>
              {waiting && options.length === 0 ? <SearchShimmer /> : null}
              {message ? <p key={message} className="conn-suggest-note" aria-hidden="true">{message}</p> : null}
            </div>
          </div>
        ) : null}
      </div>
      <span id={`${id}-context`} className="conn-context" title={value?.context}>
        {query === selectedLabel ? value?.context : ""}
      </span>
    </div>
  );
}
