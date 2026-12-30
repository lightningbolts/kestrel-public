"use client";
// The changes between two versions of a bill (K-194, decision 0282), drawn the way a code review
// draws a diff, in Kestrel's own marks: inserted words underlined on a pale green ground, removed
// words struck through and muted on a gray one (design spec section 8). Party red and blue, navy,
// and amber keep their meanings (AGENTS.md section 8). A sticky toolbar holds the word counts, the
// layout switch (side by side, or one column with the changes inline), the change in view, and
// Previous change and Next change; J and K do the same from the keyboard. Each change names where
// it starts on each version's printed pages, and a long unchanged run inside it is folded.
//
// In the workspace, a change carries the workspace's notes on it and an "Add note" form (`notes`),
// written in the shared Markdown editor and drawn from their Markdown (K-213).
// The public page passes no notes. Without scripts every change shows side by side, folded runs
// stay folded, and the "Go to change" links above still reach each change.
import { useActionState, useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState, useSyncExternalStore, type ReactNode } from "react";
import { ConfirmButton } from "./ConfirmButton";
import { GrowList, GrowWhen } from "@/components/GrowList";
import { Grow } from "@/components/Unfold";
import { holdFold, playFold } from "@/lib/foldText";
import { formatDate, plural } from "@/lib/format";
import { isTypingTarget, modalOpen } from "@/lib/keys";
import { Markdown } from "@/components/Markdown";
import { MarkdownEditor } from "@/components/MarkdownEditor";
import type { Hunk } from "@/lib/data/versions";
import { foldSegments, matchNotes, notePlace, stepChange, type Piece } from "@/lib/diffView";
import type { NoteFormState } from "@/lib/actions/annotations";
import { SegThumb } from "@/components/SegThumb";
import { ActionForm } from "./ActionForm";
import { showToast } from "./Toast";
import { copyToClipboard } from "@/lib/assistant/client/clipboard";

export type DiffLayout = "split" | "inline";

/** A workspace note as the view gets it: the date as an ISO string, so it crosses to the client. */
export type ViewNote = {
  id: string;
  versionId: string;
  page: number | null;
  line: number | null;
  quote: string | null;
  body: string;
  authorName: string | null;
  createdAt: string;
  canDelete: boolean;
};

export type ViewNotes = {
  list: ViewNote[];
  canEdit: boolean;
  add: (prev: NoteFormState | undefined, form: FormData) => Promise<NoteFormState>;
  remove: (form: FormData) => Promise<void>;
};

type Side = { id: string; label: string };

const LAYOUT_KEY = "kestrel:diff-layout";
const layoutListeners = new Set<() => void>();

function readLayout(): DiffLayout {
  try {
    return window.localStorage.getItem(LAYOUT_KEY) === "inline" ? "inline" : "split";
  } catch {
    return "split";
  }
}

function storeLayout(value: DiffLayout): void {
  try {
    window.localStorage.setItem(LAYOUT_KEY, value);
  } catch {
    // A private window or blocked storage keeps the choice for this page only.
  }
  layoutListeners.forEach((l) => l());
}

/** The reader's layout, kept in this browser. The server and the first render draw side by side. */
function useLayout(): [DiffLayout, (v: DiffLayout) => void] {
  const [own, setOwn] = useState<DiffLayout | null>(null);
  const stored = useSyncExternalStore(
    (l) => {
      layoutListeners.add(l);
      return () => layoutListeners.delete(l);
    },
    readLayout,
    () => "split" as DiffLayout,
  );
  const set = useCallback((v: DiffLayout) => {
    setOwn(v);
    storeLayout(v);
  }, []);
  return [own ?? stored, set];
}

/** "page 3, line 15", or the words for a version printed without line numbers. */
function at(loc: [number, number] | null): string {
  return loc ? `page ${loc[0]}, line ${loc[1]}` : "no line numbers";
}

function Pieces({
  pieces,
  hide,
  open,
  toggle,
}: {
  pieces: Piece[];
  hide: "+" | "-" | null;
  open: Set<number>;
  toggle: (id: number) => void;
}) {
  return (
    <>
      {pieces.map((p, i) => {
        if (p.kind === "fold") {
          const shown = open.has(p.id);
          return (
            <span key={i} className="fold" data-fold={p.id}>
              {shown ? <span>{p.text}</span> : null}
              <button type="button" className="fold-btn" aria-expanded={shown} onClick={() => toggle(p.id)}>
                {shown ? "Hide unchanged words" : `Show ${p.words} unchanged words`}
              </button>
              {shown ? null : " "}
            </span>
          );
        }
        if (p.op === hide) return null;
        if (p.op === "-") return <del key={i}>{p.text}</del>;
        if (p.op === "+") return <ins key={i}>{p.text}</ins>;
        return <span key={i}>{p.text}</span>;
      })}
    </>
  );
}

/** "Ann Lee, Nov 3, 2026", or just the date when the author is unknown (K-337). */
export function noteByline(author: string | null | undefined, createdAt: string): string {
  return [author, formatDate(createdAt)].filter(Boolean).join(", ");
}

/**
 * The shareable address of one change: the page's own address with explicit `from` and `to`
 * version ids (so a later version cannot change which comparison it resolves to), its other query
 * parameters kept, plus `#change-N` (K-921, decision 0822). Not `review`, which would replace the
 * pinned pair with the newest one (K-932).
 */
export function changeAnchorUrl(
  n: number,
  fromId: string,
  toId: string,
  loc: Pick<Location, "origin" | "pathname" | "search"> = window.location,
): string {
  const url = new URL(`${loc.origin}${loc.pathname}${loc.search}`);
  url.searchParams.delete("review");
  url.searchParams.set("from", fromId);
  url.searchParams.set("to", toId);
  url.hash = `change-${n}`;
  return url.toString();
}

function NoteItem({ note, remove, where }: { note: ViewNote; remove: ViewNotes["remove"]; where?: string }) {
  return (
    <>
      {where ? <p className="note">{where}</p> : null}
      <Markdown source={note.body} className="hunk-note-body" />
      <div className="note hunk-note-meta">
        <span>{noteByline(note.authorName, note.createdAt)}</span>
        {note.canDelete ? (
          <ActionForm remove action={remove} className="inline-form">
            <input type="hidden" name="id" value={note.id} />
            <ConfirmButton action="Delete" thing="this note" className="btn link" detail="The note is deleted for everyone who can read it.">Delete note</ConfirmButton>
          </ActionForm>
        ) : null}
      </div>
    </>
  );
}

function NoteForm({
  n,
  place,
  add,
  onDone,
}: {
  n: number;
  place: ReturnType<typeof notePlace>;
  add: ViewNotes["add"];
  onDone: () => void;
}) {
  const [state, action, pending] = useActionState(add, undefined);
  const seen = useRef(state?.saved);
  useEffect(() => {
    if (state?.saved && state.saved !== seen.current) onDone();
  }, [state, onDone]);
  return (
    <form action={action} className="hunk-note-form">
      <input type="hidden" name="versionId" value={place.versionId} />
      {place.at ? (
        <>
          <input type="hidden" name="page" value={place.at[0]} />
          <input type="hidden" name="line" value={place.at[1]} />
        </>
      ) : null}
      {place.quote ? <input type="hidden" name="quote" value={place.quote} /> : null}
      <MarkdownEditor
        name="body"
        rows={3}
        limit={2000}
        aria-label={`Note on change ${n}`}
        defaultValue={state?.body ?? ""}
        autoFocus
      />
      <p className="note">Up to 2,000 characters.</p>
      {state?.error ? (
        <p className="error" role="alert">
          {state.error}
        </p>
      ) : null}
      <p className="note">Visible only to members of this workspace, never to client guests or the public.</p>
      <div className="row">
        <button type="submit" className="btn primary" disabled={pending}>
          Save note
        </button>
        <button type="button" className="btn" onClick={onDone}>
          Cancel
        </button>
      </div>
    </form>
  );
}

// Layout effects measure before the first paint; on the server there is nothing to measure.
const useBeforePaint = typeof window === "undefined" ? useEffect : useLayoutEffect;

function Change({
  hunk,
  n,
  from,
  to,
  layout,
  notes,
  matched,
}: {
  hunk: Hunk;
  n: number;
  from: Side;
  to: Side;
  layout: DiffLayout;
  notes: ViewNotes | null;
  matched: ViewNote[];
}) {
  const pieces = useMemo(() => foldSegments(hunk.segments), [hunk]);
  const [open, setOpen] = useState<Set<number>>(() => new Set());
  // The open note form, by its own id, and every form still on the page (one may be folding away).
  // Each Add note opens a new, empty form, even before the last one has gone (K-1048 review).
  const [writing, setWriting] = useState<number | null>(null);
  const [forms, setForms] = useState<number[]>([]);
  const formIds = useRef(0);
  const closers = useRef(new Map<number, () => void>());
  const closer = (id: number) => {
    let f = closers.current.get(id);
    if (!f) closers.current.set(id, (f = () => setWriting((w) => (w === id ? null : w))));
    return f;
  };
  const startNote = () => {
    const id = ++formIds.current;
    setForms((f) => [...f, id]);
    setWriting(id);
  };
  // K-1051: the words open inside the running text, so what follows them moves once (lib/foldText.ts).
  const article = useRef<HTMLElement>(null);
  const turned = useRef<{ id: number; held: ReturnType<typeof holdFold> } | null>(null);
  const toggle = useCallback((id: number) => {
    turned.current = { id, held: holdFold(article.current, id) };
    setOpen((s) => {
      const next = new Set(s);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  }, []);
  useBeforePaint(() => {
    if (turned.current) playFold(turned.current.held, turned.current.id);
    turned.current = null;
  }, [open]);
  const copyAnchor = useCallback(async () => {
    const copied = await copyToClipboard(changeAnchorUrl(n, from.id, to.id));
    showToast(copied ? `Link to change ${n} copied` : "Could not copy link");
  }, [n, from.id, to.id]);
  return (
    <article ref={article} className="hunk" id={`change-${n}`} tabIndex={-1} aria-labelledby={`change-${n}-h`}>
      <header className="hunk-head" id={`change-${n}-h`}>
        <span className="place-no">{`Change ${n}:`}</span>
        {` ${from.label} (${at(hunk.old_at)}) to ${to.label} (${at(hunk.new_at)})`}{" "}
        <button
          type="button"
          className="btn link small hunk-copy js-only"
          aria-label={`Copy link to change ${n}`}
          onClick={() => void copyAnchor()}
        >
          Copy link
        </button>
      </header>
      {layout === "split" ? (
        <div className="hunk-cols">
          <div className="hunk-side old" data-label={from.label}>
            <p className="redline">
              <Pieces pieces={pieces} hide="+" open={open} toggle={toggle} />
            </p>
          </div>
          <div className="hunk-side new" data-label={to.label}>
            <p className="redline">
              <Pieces pieces={pieces} hide="-" open={open} toggle={toggle} />
            </p>
          </div>
        </div>
      ) : (
        <div className="hunk-inline">
          <p className="redline">
            <Pieces pieces={pieces} hide={null} open={open} toggle={toggle} />
          </p>
        </div>
      )}
      {notes && (matched.length > 0 || notes.canEdit) ? (
        <div className="hunk-notes">
          <GrowList
            className="hunk-note-list"
            rowClassName="hunk-note"
            rows={matched.map((note) => ({ key: note.id, node: <NoteItem note={note} remove={notes.remove} /> }))}
          />
          {notes.canEdit ? (
            // K-1048: the button folds as the form unfolds, and back, in one move (components/Unfold.tsx).
            <>
              <Grow show={writing === null}>
                <button type="button" className="btn link" onClick={startNote}>
                  Add note
                </button>
              </Grow>
              {forms.map((id) => (
                <Grow
                  key={id}
                  show={writing === id}
                  appear
                  onGone={() => {
                    closers.current.delete(id);
                    setForms((f) => f.filter((x) => x !== id));
                  }}
                >
                  <NoteForm n={n} place={notePlace(hunk, from.id, to.id)} add={notes.add} onDone={closer(id)} />
                </Grow>
              ))}
            </>
          ) : null}
        </div>
      ) : null}
    </article>
  );
}

/** The zero-based index of `#change-N` in a comparison of `count` changes, or -1 (K-946). */
export function changeFromHash(hash: string, count: number): number {
  const m = /^#change-(\d+)$/.exec(hash);
  if (!m) return -1;
  const n = Number(m[1]);
  return Number.isInteger(n) && n >= 1 && n <= count ? n - 1 : -1;
}

/** The comparison's size. With steps it is the second line of the step's own summary (K-1180). */
export function DiffSum({ added, removed, places }: { added: number; removed: number; places: number }) {
  return (
    <span className="diff-sum">
      {plural(added, "word", "words")} added and {plural(removed, "word", "words")} removed, in {plural(places, "place", "places")}.
    </span>
  );
}

export function DiffView({
  from,
  to,
  hunks,
  wordsAdded,
  wordsRemoved,
  notes = null,
  steps = null,
}: {
  from: Side;
  to: Side;
  hunks: Hunk[];
  wordsAdded: number;
  wordsRemoved: number;
  notes?: ViewNotes | null;
  /** The step pager, carried in the sticky toolbar so a reader deep in the changes can reach it (K-719). */
  steps?: ReactNode;
}) {
  const [layout, setLayout] = useLayout();
  const [current, setCurrent] = useState(-1);
  const bar = useRef<HTMLDivElement>(null);
  const root = useRef<HTMLDivElement>(null);
  // Suppress scroll-spy overwrites right after a programmatic J/K jump so scrollIntoView landing
  // slightly below the sticky bar never resets `current` back to the previous change.
  const ignoreScrollUntil = useRef(0);
  const count = hunks.length;

  // Notes matched to each change by place (version and printed line, or the change's words), and
  // the notes on these two versions that sit at no change shown here.
  const { byChange, elsewhere } = useMemo(
    () => matchNotes(hunks, from.id, to.id, notes?.list ?? []),
    [hunks, notes, from.id, to.id],
  );

  const go = useCallback(
    (delta: 1 | -1) => {
      const i = stepChange(count, current, delta);
      if (i < 0) return;
      const target = document.getElementById(`change-${i + 1}`);
      if (!target) return;
      ignoreScrollUntil.current = Date.now() + 300;
      setCurrent(i);
      target.scrollIntoView({ block: "start" });
      target.focus({ preventScroll: true });
      window.history.replaceState(window.history.state, "", `#change-${i + 1}`);
    },
    [count, current],
  );

  // A change scrolled to lands just under the toolbar, whatever height the toolbar wraps to.
  useEffect(() => {
    const el = bar.current;
    if (!el || typeof ResizeObserver === "undefined") return;
    const ro = new ResizeObserver(() => root.current?.style.setProperty("--diff-bar-h", `${el.offsetHeight + 8}px`));
    ro.observe(el);
    return () => ro.disconnect();
  }, []);

  // The address names the change at once on load and when the hash changes (#change-N), so the
  // counter agrees with the highlighted change before scrolling settles (K-946).
  useEffect(() => {
    if (count === 0) return;
    const sync = () => {
      const i = changeFromHash(window.location.hash, count);
      if (i < 0) return;
      ignoreScrollUntil.current = Date.now() + 300;
      setCurrent(i);
    };
    sync();
    window.addEventListener("hashchange", sync);
    return () => window.removeEventListener("hashchange", sync);
  }, [count]);

  // The change in view: the last one whose top has passed under the toolbar (with a 24 px buffer
  // so a change resting at scroll-margin-top is counted as current).
  useEffect(() => {
    let frame = 0;
    const measure = () => {
      frame = 0;
      if (Date.now() < ignoreScrollUntil.current) return;
      const line = (bar.current?.getBoundingClientRect().bottom ?? 0) + 24;
      let seen = -1;
      for (let i = 0; i < count; i++) {
        const el = document.getElementById(`change-${i + 1}`);
        if (!el || el.getBoundingClientRect().top > line) break;
        seen = i;
      }
      setCurrent(seen);
    };
    const onScroll = () => {
      if (Date.now() < ignoreScrollUntil.current) return;
      if (!frame) frame = window.requestAnimationFrame(measure);
    };
    window.addEventListener("scroll", onScroll, { passive: true });
    return () => {
      window.removeEventListener("scroll", onScroll);
      if (frame) window.cancelAnimationFrame(frame);
    };
  }, [count]);

  // J and K move between changes while this comparison is on the page. The listener runs in the
  // capture phase, so the site's own J and K (rows in a list) see the key as handled and skip it.
  useEffect(() => {
    if (count === 0) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.defaultPrevented || e.isComposing || e.metaKey || e.ctrlKey || e.altKey) return;
      if (isTypingTarget(e.target) || modalOpen(document)) return;
      const k = e.key.toLowerCase();
      if (k !== "j" && k !== "k") return;
      // Not while this comparison is hidden (another tab of the bill page is open).
      if (!root.current?.isConnected || root.current.getClientRects().length === 0) return;
      e.preventDefault();
      go(k === "j" ? 1 : -1);
    };
    window.addEventListener("keydown", onKey, true);
    return () => window.removeEventListener("keydown", onKey, true);
  }, [count, go]);

  const shown = Math.max(current, 0) + 1;
  return (
    <div className="diffview" data-layout={layout} ref={root}>
      <div className="diff-bar" role="toolbar" aria-label="Comparison controls" ref={bar}>
        {steps ?? <DiffSum added={wordsAdded} removed={wordsRemoved} places={count} />}
        <div className="diff-tools">
          <div className="seg" role="group" aria-label="Comparison layout">
            <SegThumb />
            <button type="button" aria-pressed={layout === "split"} onClick={() => setLayout("split")}>
              Side by side
            </button>
            <button type="button" aria-pressed={layout === "inline"} onClick={() => setLayout("inline")}>
              Inline
            </button>
          </div>
          {count > 1 ? (
            <>
              <span className="diff-pos" aria-live="polite">{`Change ${shown} of ${count}`}</span>
              <span className="diff-nav">
                <button type="button" className="btn" onClick={() => go(-1)} disabled={current === 0}>
                  Previous change
                </button>
                <button type="button" className="btn" onClick={() => go(1)} disabled={current === count - 1}>
                  Next change
                </button>
              </span>
              <span className="note diff-keys">
                <kbd>J</kbd> next, <kbd>K</kbd> previous
              </span>
            </>
          ) : null}
        </div>
        {layout === "split" ? (
          <div className="diff-cols" aria-hidden="true">
            <span>{from.label}</span>
            <span>{to.label}</span>
          </div>
        ) : null}
      </div>
      {hunks.map((h, i) => (
        <Change key={i} hunk={h} n={i + 1} from={from} to={to} layout={layout} notes={notes} matched={byChange[i]!} />
      ))}
      {notes ? <NotesElsewhere notes={notes} list={elsewhere} from={from} to={to} /> : null}
    </div>
  );
}

/**
 * Notes on the two versions compared that sit at no change shown: their place is named. Also used
 * when the two versions have the same text, where every note on them is listed here.
 */
export function NotesElsewhere({
  notes,
  list,
  from,
  to,
}: {
  notes: ViewNotes;
  list: ViewNote[];
  from: { id: string; label: string };
  to: { id: string; label: string };
}) {
  const shown = list.filter((n) => n.versionId === from.id || n.versionId === to.id);
  return (
    <GrowWhen className="k-flow">
      {shown.length === 0 ? null : (
        <section className="hunk-elsewhere">
          <h3>Notes elsewhere in these versions</h3>
          <GrowList
            className="hunk-note-list"
            rowClassName="hunk-note"
            rows={shown.map((note) => {
              const version = note.versionId === from.id ? from.label : to.label;
              const where =
                note.page != null && note.line != null
                  ? `${version}, page ${note.page}, line ${note.line}`
                  : `${version}: "${note.quote ?? ""}"`;
              return { key: note.id, node: <NoteItem note={note} remove={notes.remove} where={where} /> };
            })}
          />
        </section>
      )}
    </GrowWhen>
  );
}
