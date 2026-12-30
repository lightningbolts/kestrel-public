"use client";
// The global search dialog (design spec section 4, Search; K-34, decision 0041). A modal combobox:
// type, then Up and Down move through grouped results, Enter opens one, and Esc closes the dialog
// and puts focus back where it was. Typing waits 150 ms, and a newer query cancels the request
// for an older one.
//
// K-920 (decision 0821): before typing, and after a ">", the dialog also lists a few actions (the
// workspace's views and pages, and the color scheme). Cmd-Enter or Ctrl-Enter opens the chosen
// row's full page in a new tab (design spec section 10). A signed-out reader's recent pages come
// from this browser's own storage (lib/recentPublic.ts).
import Link from "next/link";
import { Fragment, useEffect, useId, useLayoutEffect, useMemo, useRef, useState } from "react";
import {
  MIN_QUERY,
  highlight,
  normalizeQuery,
  resultHref,
  type SearchGroup,
  type SearchItem,
  type SearchResponse,
} from "@/lib/search";
import { scrollWithin } from "@/lib/scrollWithin";
import { useMarkedGlide } from "@/lib/glide";
import { useInputMode, type InputMode } from "@/lib/inputMode";
import { useAssistantStore } from "@/components/assistant/AssistantProvider";
import { FollowButton } from "@/components/FollowButton";
import { TrackButton } from "@/components/TrackButton";
import { closeDialog, useModal } from "./useModal";
import { recentBillsAction } from "@/lib/actions/views";
import { trackLinkHref } from "@/lib/trackIntent";
import { isAskable } from "@/lib/assistant/askable";
import { openAsk } from "@/lib/assistant/open";
import { ASK_HEADER_COPY, fill } from "@/lib/assistant/header-copy";
import { FILTER_KEYS, FOLDER_VIEWS, VIEW_LABELS, type FolderView } from "@/lib/folderView";
import { readRecentPublic } from "@/lib/recentPublic";
import { THEME_KEY } from "@/lib/theme";

const DEBOUNCE_MS = 150;
const RECENT_FRESH_MS = 60_000;
const recentCache = new Map<string, { items: SearchItem[]; at: number }>();
const recentInflight = new Map<string, Promise<SearchItem[]>>();

function workspaceSlug(workspace: string | null): string | null {
  return workspace?.startsWith("/w/") ? workspace.slice(3) : null;
}

/**
 * Prefetches and caches a workspace's recently viewed bills in memory so the search dialog shows
 * them immediately on frame 0 instead of waiting for a round-trip after opening.
 */
export function prefetchRecentBills(workspace: string | null, force = false): Promise<SearchItem[]> {
  const slug = workspaceSlug(workspace);
  if (!slug) return Promise.resolve([]);
  const cached = recentCache.get(slug);
  if (!force && cached && Date.now() - cached.at < RECENT_FRESH_MS) return Promise.resolve(cached.items);
  const running = recentInflight.get(slug);
  if (running) return running;
  const p = recentBillsAction(slug)
    .then((items) => {
      recentCache.set(slug, { items, at: Date.now() });
      return items;
    })
    .catch(() => cached?.items ?? [])
    .finally(() => {
      recentInflight.delete(slug);
    });
  recentInflight.set(slug, p);
  return p;
}

type State =
  | { status: "idle" }
  | { status: "loading"; q: string; groups: SearchGroup[] }
  | { status: "done"; q: string; groups: SearchGroup[] }
  | { status: "error"; q: string; message: string };

function Hl({ text, q }: { text: string; q: string }) {
  return <Runs segments={highlight(text, q)} />;
}

function Runs({ segments }: { segments: { text: string; match: boolean }[] }) {
  return <>{segments.map((s, i) => (s.match ? <strong key={i} className="hit">{s.text}</strong> : s.text))}</>;
}

/**
 * K-1037 (decision 0907): above 900 px a result's title is one line, cut with an ellipsis. In the
 * 1440 px screenshot (k1037-screenshots.test.ts) the line beside a bill number held 72 characters
 * of a plain title; 48 leaves room for wide letters, so a first match ending past it may be cut.
 */
export const DIALOG_TITLE_CHARS = 48;

/**
 * The title from a word `lead` words before its first match, after an ellipsis; the title as it is
 * when the match is at its start or it has none.
 */
export function excerptSegments<T extends { text: string; match: boolean }>(segments: T[], lead: number): T[] {
  const first = segments.findIndex((s) => s.match);
  if (first <= 0) return segments;
  const before = segments.slice(0, first).map((s) => s.text).join("");
  const words = before.match(/\S+\s*/g) ?? [];
  if (words.length <= lead) return segments;
  const kept = words.slice(words.length - lead).join("");
  return [{ ...segments[first]!, text: `… ${kept}`, match: false }, ...segments.slice(first)];
}

/** Whether the first match of `segments` ends past what one title line shows above 900 px. */
function matchPastCut(segments: { text: string; match: boolean }[]): boolean {
  let at = 0;
  for (const s of segments) {
    at += s.text.length;
    if (s.match) return at > DIALOG_TITLE_CHARS;
  }
  return false;
}

/**
 * A bill title in the results (K-1037): the whole title, and when its first match is past the one
 * line shown above 900 px, the part holding it, shown there instead (CSS picks one, so a screen
 * reader meets one). Below 901 px the title wraps in full.
 */
function BillTitle({ text, q }: { text: string; q: string }) {
  const segments = highlight(text, q);
  if (!matchPastCut(segments)) return <Runs segments={segments} />;
  return (
    <>
      <span className="search-title-full">
        <Runs segments={segments} />
      </span>
      <span className="search-title-cut">
        <Runs segments={excerptSegments(segments, 2)} />
      </span>
    </>
  );
}

/** Where a bill matched when its title shows none of the words (K-1037), from the server. */
type BillMatch = { label: string; runs: { text: string; hit: boolean }[] };

/**
 * Groups with at least one result. An empty group draws no heading (audit 2026-12-06, finding 32).
 */
export function visibleGroups(groups: SearchGroup[]): SearchGroup[] {
  return groups.filter((g) => g.items.length > 0);
}

/** The question the Ask row would send, or null when the text is an ordinary search (K-765). */
export function askQuestion(text: string): string | null {
  const q = text.trim();
  return isAskable(q) ? q : null;
}

type Theme = "light" | "dark";

/** An action row: a page to go to, or the color scheme to switch to. */
export type SearchAction = { id: string; label: string } & ({ href: string } | { theme: Theme });

/** The text after a leading ">", which lists actions and searches nothing, or null without one. */
export function commandText(text: string): string | null {
  const t = text.trimStart();
  return t.startsWith(">") ? t.slice(1).trim() : null;
}

// The folders with a view switch: all tracked bills, a list, and a client (lib/folderView.ts).
const FOLDER = /^\/w\/[^/]+(?:\/(?:lists|clients)\/[0-9a-f-]{36})?$/i;

/** The open folder in `view`, with its filters kept, or all tracked bills from any other page. */
export function viewHref(workspace: string, view: FolderView, path: string, search: string): string {
  const here = FOLDER.test(path);
  const p = new URLSearchParams();
  if (here) {
    const now = new URLSearchParams(search);
    for (const k of ["chamber", "sort", "density", ...FILTER_KEYS]) {
      const v = now.get(k);
      if (v) p.set(k, v);
    }
  }
  p.set("view", view);
  return `${here ? path : workspace}?${p.toString()}`;
}

/** What the dialog reads from the page as it opens. */
export type SearchPlace = { path: string; search: string; theme: Theme; conflicts: boolean };

function readPlace(workspace: string | null): SearchPlace {
  const set = document.documentElement.dataset.theme;
  const theme = set === "light" || set === "dark" ? set : window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
  return {
    path: window.location.pathname,
    search: window.location.search,
    theme,
    // The workspace's own menu knows who may see client conflicts (a firm's members, never a guest).
    conflicts: workspace !== null && document.querySelector(`a[href="${CSS.escape(`${workspace}/conflicts`)}"]`) !== null,
  };
}

/** The actions for this page, in order. */
export function searchActions(workspace: string | null, place: SearchPlace): SearchAction[] {
  const next: Theme = place.theme === "dark" ? "light" : "dark";
  return [
    ...(workspace
      ? FOLDER_VIEWS.map((v) => ({ id: `view-${v}`, label: `Show ${VIEW_LABELS[v]} view`, href: viewHref(workspace, v, place.path, place.search) }))
      : []),
    { id: "hearings", label: "Go to Hearings", href: "/hearings" },
    ...(workspace && place.conflicts ? [{ id: "conflicts", label: "Go to Client conflicts", href: `${workspace}/conflicts` }] : []),
    ...(workspace
      ? [
          { id: "alerts", label: "Go to Your alerts", href: `${workspace}/settings/alerts` },
          { id: "reports", label: "Go to Reports", href: `${workspace}/reports` },
        ]
      : []),
    { id: "theme", label: `Switch to ${next} theme`, theme: next },
  ];
}

/** The actions whose label holds every word typed after the ">". */
export function matchActions(actions: SearchAction[], text: string): SearchAction[] {
  const words = text.toLowerCase().split(/\s+/).filter(Boolean);
  return actions.filter((a) => words.every((w) => a.label.toLowerCase().includes(w)));
}

/**
 * Switch the color scheme with the footer's own switch, so it shows the new choice too. A page
 * without that switch gets the same saved choice (components/ThemeToggle.tsx).
 */
export function switchTheme(next: Theme): void {
  const own = Array.from(document.querySelectorAll<HTMLButtonElement>(".seg.theme button")).find(
    (b) => b.textContent?.trim().toLowerCase() === next,
  );
  if (own) return own.click();
  try {
    localStorage.setItem(THEME_KEY, next);
  } catch {
    // Storage can be off; the choice then lasts for this page only.
  }
  document.documentElement.dataset.theme = next;
}

/** One row in the dialog's listbox: a result, the Ask row after the results, or an action. */
export type SearchChoice =
  | { kind: "item"; item: SearchItem }
  | { kind: "ask"; question: string }
  | { kind: "action"; action: SearchAction };

/** Every row in order: the grouped results, any actions, then the Ask row for a question. */
export function searchChoices(text: string, groups: SearchGroup[], actions: SearchAction[] = []): SearchChoice[] {
  const choices: SearchChoice[] = groups.flatMap((g) => g.items.map((item) => ({ kind: "item" as const, item })));
  choices.push(...actions.map((action) => ({ kind: "action" as const, action })));
  const question = askQuestion(text);
  if (question) choices.push({ kind: "ask", question });
  return choices;
}

/** Where a key moves the active row, or which row Enter chooses. Pure, so a test reads it directly. */
export type SearchMove = { active: number } | { choose: number };

export function searchMove(key: string, ctrlKey: boolean, active: number, total: number): SearchMove | null {
  if (total === 0) return null;
  if (key === "ArrowDown") return { active: (active + 1) % total };
  if (key === "ArrowUp") return { active: (active - 1 + total) % total };
  if (key === "Home" && ctrlKey) return { active: 0 };
  if (key === "End" && ctrlKey) return { active: total - 1 };
  if (key === "Enter") return { choose: active };
  return null;
}

/** The page a row opens, or null for one with no page (the Ask row, the color scheme). */
export function choiceHref(choice: SearchChoice | undefined, workspace: string | null): string | null {
  if (choice?.kind === "item") return resultHref(choice.item, workspace);
  return choice?.kind === "action" && "href" in choice.action ? choice.action.href : null;
}

/** A row's own name, the same wherever it is in the list, so late results never change the choice. */
export function choiceKey(choice: SearchChoice): string {
  if (choice.kind === "item") return `item-${choice.item.kind}-${choice.item.id}`;
  return choice.kind === "action" ? `action-${choice.action.id}` : "ask";
}

/** What a chosen row does: open the result, ask Kestrel, or run the action. */
export function chooseSearchChoice(
  choice: SearchChoice | undefined,
  actions: { open: (item: SearchItem) => void; ask: (question: string) => void; act?: (action: SearchAction) => void },
): void {
  if (!choice) return;
  if (choice.kind === "ask") actions.ask(choice.question);
  else if (choice.kind === "action") actions.act?.(choice.action);
  else actions.open(choice.item);
}

/** A row's Track or Follow, with where the reader has it; a link on when that is not known. */
function RowAction({ item, workspace }: { item: SearchItem; workspace: string | null }) {
  const page = resultHref(item, workspace);
  const name = item.number ?? item.title;
  if (item.follow) {
    if (item.places) return <FollowButton small {...item.follow} name={name} back={page} places={item.places} />;
    return (
      <Link className="btn small" href={`/sign-in?redirect_url=${encodeURIComponent(page)}`} prefetch={false} aria-label={`Follow ${name}`}>
        Follow
      </Link>
    );
  }
  if (item.tracks) return <TrackButton small idle="Track" offer={false} billId={item.id} identifier={name} back={page} workspaces={item.tracks} />;
  return (
    <Link className="btn small" href={trackLinkHref(page, workspace !== null)} prefetch={false} aria-label={`Track ${name}`}>
      Track
    </Link>
  );
}

/**
 * The dialog's listbox. It is the same list as before K-765, with one plain button row at the end
 * when the text reads like a question. The row is in the listbox so the arrow keys reach it, and it
 * grows downward after the results, so typing never moves the field or a result above it.
 */
export function SearchList({
  id,
  groups,
  text,
  shownQ,
  active,
  onActive,
  onCloseClick,
  onAsk,
  listRef,
  loading,
  workspace,
  actions = [],
  onAction,
}: {
  id: string;
  groups: SearchGroup[];
  text: string;
  shownQ: string;
  active: number;
  onActive: (index: number) => void;
  onCloseClick: () => void;
  onAsk: (question: string) => void;
  listRef: React.RefObject<HTMLDivElement | null>;
  loading: boolean;
  workspace: string | null;
  /** The action rows (K-920), under any recent pages. */
  actions?: SearchAction[];
  onAction?: (action: SearchAction) => void;
}) {
  let index = -1;
  const question = askQuestion(text);
  return (
    <div
      ref={listRef}
      id={`${id}-list`}
      role="listbox"
      aria-label="Search results"
      aria-busy={loading}
      className="search-results"
    >
      {visibleGroups(groups).map((g) => (
        <div key={g.kind} role="group" aria-labelledby={`${id}-${g.kind}`} className="search-group">
          <div id={`${id}-${g.kind}`} className="search-group-head" role="presentation">
            {g.label}
          </div>
          {g.items.map((item) => {
            index += 1;
            const i = index;
            const match = (item as SearchItem & { match?: BillMatch }).match;
            const option = (
              <Link
                id={`${id}-opt-${i}`}
                role="option"
                aria-selected={i === active}
                tabIndex={-1}
                href={resultHref(item, workspace)}
                className="search-option"
                onMouseMove={() => i !== active && onActive(i)}
                onClick={(e) => {
                  if (e.metaKey || e.ctrlKey || e.shiftKey) return;
                  onCloseClick();
                }}
              >
                <span className="search-line">
                  {item.number ? (
                    <span className="bill-no">
                      <Hl text={item.number} q={shownQ} />
                    </span>
                  ) : null}
                  <span className="search-title">
                    {item.kind === "bills" ? <BillTitle text={item.title} q={shownQ} /> : <Hl text={item.title} q={shownQ} />}
                  </span>
                  {item.suffix ? <span className={`search-suffix ${item.party ?? "ind"}`}>{item.suffix}</span> : null}
                </span>
                {match && !highlight(item.title, shownQ).some((s) => s.match) ? (
                  <span className="search-match">
                    {match.label}: <Runs segments={match.runs.map((r) => ({ text: r.text, match: r.hit }))} />
                  </span>
                ) : null}
                <span className="search-context">{item.context}</span>
              </Link>
            );
            if (item.kind !== "bills" && !item.follow) return <Fragment key={`${item.kind}-${item.id}`}>{option}</Fragment>;
            // Track beside a bill (K-940, decision 0841), Follow beside anything that can be followed
            // (decision 0993). Outside the option, so the listbox keeps one choice per row; Tab reaches
            // it, and the option's own Enter still opens the page. A link in it leaves the dialog.
            return (
              <div key={`${item.kind}-${item.id}`} className="search-row">
                {option}
                <div
                  className="search-act"
                  onClick={(e) => {
                    // The recent bills kept in memory say where each was tracked before this press.
                    recentCache.clear();
                    if (e.metaKey || e.ctrlKey || e.shiftKey) return;
                    if (e.target instanceof Element && e.target.closest("a")) onCloseClick();
                  }}
                >
                  <RowAction item={item} workspace={workspace} />
                </div>
              </div>
            );
          })}
        </div>
      ))}
      {actions.length > 0 ? (
        <div role="group" aria-labelledby={`${id}-actions`} className="search-group">
          <div id={`${id}-actions`} className="search-group-head" role="presentation">
            Actions
          </div>
          {actions.map((action) => {
            index += 1;
            const i = index;
            const row = {
              id: `${id}-opt-${i}`,
              role: "option",
              "aria-selected": i === active,
              tabIndex: -1,
              className: "search-option",
              onMouseMove: () => i !== active && onActive(i),
            };
            const label = (
              <span className="search-line">
                <span className="search-title">{action.label}</span>
              </span>
            );
            return "href" in action ? (
              <Link
                key={action.id}
                {...row}
                href={action.href}
                prefetch={false}
                onClick={(e) => {
                  if (e.metaKey || e.ctrlKey || e.shiftKey) return;
                  onCloseClick();
                }}
              >
                {label}
              </Link>
            ) : (
              <button key={action.id} type="button" {...row} onClick={() => onAction?.(action)}>
                {label}
              </button>
            );
          })}
        </div>
      ) : null}
      {question ? (
        <button
          type="button"
          id={`${id}-opt-${index + 1}`}
          role="option"
          aria-selected={index + 1 === active}
          tabIndex={-1}
          className="search-option search-ask"
          onMouseMove={() => index + 1 !== active && onActive(index + 1)}
          onClick={() => onAsk(question)}
        >
          <span className="search-line">
            <span className="search-title">{fill(ASK_HEADER_COPY.ask_row, { text: question })}</span>
          </span>
        </button>
      ) : null}
    </div>
  );
}

/**
 * The dialog shows the first few matches of each kind; the bill list, the people directory and the
 * other full pages hold every match, with filters (K-337). Each link shows only when its kind has a
 * match, and they share one wrapping row so they never push the results off the screen (K-1026).
 */
export function SeeAll({ state, groups, onClose }: { state: { q: string }; groups: SearchGroup[]; onClose: () => void }) {
  const has = (...kinds: SearchGroup["kind"][]) => groups.some((g) => kinds.includes(g.kind) && g.items.length > 0);
  const q = encodeURIComponent(state.q);
  const links: [href: string, label: string][] = [];
  if (has("bills")) links.push([`/bills?q=${q}`, "See all bill results"]);
  if (has("legislators")) links.push([`/people?q=${q}`, "See all legislator results"]);
  if (has("statutes")) links.push([`/statutes?q=${q}`, "Search statutes and codes"]);
  if (has("orders")) links.push([`/executive-orders?q=${q}`, "See all executive order results"]);
  // Rules and lobbying link only to a list that shows the same matches again (K-1026 review): the
  // search gives that address, in the right jurisdiction and period, or none.
  const more = (kind: SearchGroup["kind"]) => groups.find((g) => g.kind === kind && g.items.length > 0)?.more;
  const rules = more("rules");
  if (rules) links.push([rules, "Search rule filings"]);
  const lobbying = more("lobbying");
  if (lobbying) links.push([lobbying, "Search lobbying"]);
  if (!links.length) return null;
  return (
    <p className="search-note search-more">
      {links.map(([href, label]) => (
        <Link key={href} href={href} onClick={onClose}>
          {label}
        </Link>
      ))}
    </p>
  );
}

export function SearchDialog({ onClose, workspace, by = "pointer" }: { onClose: () => void; workspace: string | null; by?: InputMode }) {
  const dialog = useModal(onClose);
  const inputMode = useInputMode(dialog);
  const input = useRef<HTMLInputElement>(null);
  const list = useRef<HTMLDivElement>(null);
  const [text, setText] = useState("");
  const [attempt, setAttempt] = useState(0);
  const [state, setState] = useState<State>({ status: "idle" });
  // The active row by name, not by place; null, or a row that is gone, is the first row.
  const [activeKey, setActiveKey] = useState<string | null>(null);
  const shownKey = useRef<string | null>(null);
  // Inside a workspace, the reader's recent bills show immediately from cache before they type (K-159, decision 0155).
  const [recent, setRecent] = useState<SearchItem[]>(() => {
    const slug = workspaceSlug(workspace);
    return slug ? (recentCache.get(slug)?.items ?? []) : [];
  });
  const id = useId();
  // A signed-in reader's Ask Kestrel chats are searched too, by title and message text (K-802).
  const signedIn = useAssistantStore().signedIn;

  // The page under the dialog and the signed-out reader's recent pages, read once before first paint.
  const [place, setPlace] = useState<SearchPlace | null>(null);
  const [local, setLocal] = useState<SearchItem[]>([]);
  useLayoutEffect(() => {
    if (typeof document === "undefined" || !document.documentElement) return;
    setPlace(readPlace(workspace));
    setLocal(readRecentPublic());
  }, [workspace]);

  // After a ">" the text picks an action, and nothing is searched.
  const command = commandText(text);
  const q = command === null ? normalizeQuery(text) : "";
  const requestClose = () => closeDialog(dialog.current, onClose);

  useEffect(() => {
    input.current?.focus();
  }, []);

  useEffect(() => {
    const slug = workspaceSlug(workspace);
    if (!slug) return;
    let live = true;
    prefetchRecentBills(workspace, true).then(
      (items) => {
        if (!live) return;
        // These rows go above the ones on screen: the row already marked, the first one too, stays
        // the row Enter opens.
        setActiveKey(shownKey.current);
        setRecent(items);
      },
      () => undefined,
    );
    return () => {
      live = false;
    };
  }, [workspace]);

  useEffect(() => {
    if (q.length < MIN_QUERY) {
      setState({ status: "idle" });
      return;
    }
    const ctrl = new AbortController();
    const timer = setTimeout(async () => {
      setState((s) => ({ status: "loading", q, groups: "groups" in s ? s.groups : [] }));
      try {
        const chats = signedIn
          ? import("@/lib/assistant/client/history")
              .then(({ loadThreadSearch }) => loadThreadSearch((input, init) => fetch(input, { ...init, signal: ctrl.signal }), q))
              .catch(() => [])
          : Promise.resolve([]);
        const slug = workspaceSlug(workspace);
        const res = await fetch(`/api/search?q=${encodeURIComponent(q)}${slug ? `&ws=${encodeURIComponent(slug)}` : ""}`, {
          signal: ctrl.signal,
          headers: { accept: "application/json" },
        });
        if (res.status === 429) throw new Error("Too many searches in one minute. Wait a moment, then try again.");
        if (!res.ok) throw new Error("Search took too long or couldn’t load results. Try again, or search by a bill number like HB 1427.");
        const body = (await res.json()) as SearchResponse;
        const found = await chats;
        if (ctrl.signal.aborted) return;
        const chatGroup: SearchGroup = {
          kind: "chats",
          label: "Your chats",
          items: found.slice(0, 4).map((chat) => ({
            kind: "chats",
            id: chat.id,
            href: `/assistant/${encodeURIComponent(chat.id)}`,
            title: chat.title,
            context: chat.snippet ?? "Ask Kestrel",
          })),
        };
        setState({ status: "done", q: body.q, groups: [...body.groups, chatGroup] });
        setActiveKey(null);
      } catch (error) {
        if (ctrl.signal.aborted) return;
        const message =
          error instanceof TypeError
            ? "Could not reach Kestrel. Check your connection, then try again."
            : error instanceof Error
              ? error.message
              : "Could not load search results right now.";
        setState({ status: "error", q, message });
      }
    }, DEBOUNCE_MS);
    return () => {
      clearTimeout(timer);
      ctrl.abort();
    };
  }, [q, attempt, signedIn, workspace]);

  const viewed = !workspace && !signedIn ? local : recent;
  const groups = useMemo(
    () =>
      visibleGroups(
        command !== null
          ? []
          : "groups" in state
            ? state.groups
            : state.status === "idle" && viewed.length > 0
              ? [{ kind: "bills" as const, label: "Recently viewed", items: viewed }]
              : [],
      ),
    [state, viewed, command],
  );
  const actions = useMemo(
    () => (place && (command !== null || text.trim() === "") ? matchActions(searchActions(workspace, place), command ?? "") : []),
    [place, command, text, workspace],
  );
  const flat = useMemo(() => groups.flatMap((g) => g.items), [groups]);
  const shownQ = "q" in state ? state.q : q;
  const optionId = (i: number) => `${id}-opt-${i}`;
  // The results, then the Ask row when the typed text reads like a question (K-765). The Ask row
  // appears at once and grows downward; typing never calls a model.
  const askText = command === null ? text : "";
  const choices = useMemo(() => searchChoices(askText, groups, actions), [askText, groups, actions]);
  const total = choices.length;
  const activeRow = Math.max(0, choices.findIndex((c) => choiceKey(c) === activeKey));
  shownKey.current = total > 0 ? choiceKey(choices[activeRow]!) : null;
  const setActive = (index: number) => setActiveKey(choices[index] ? choiceKey(choices[index]) : null);

  // One shade slides to the chosen row, as in the menus (K-473).
  useMarkedGlide(list, '[aria-selected="true"]', `${activeRow}:${total}:${shownQ}`);
  useEffect(() => {
    scrollWithin(list.current, list.current?.querySelector(`[id="${CSS.escape(optionId(activeRow))}"]`));
    // optionId depends only on id, which never changes.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [activeRow, choices]);

  function ask(question: string) {
    // Close first, then open the drawer, so the search dialog never sits over it.
    onClose();
    openAsk(question);
  }

  function act(action: SearchAction) {
    if (!("theme" in action)) return;
    onClose();
    switchTheme(action.theme);
  }

  function choose(index: number) {
    // Enter on a row with a page clicks that row's own link, so it opens where a click does: the
    // side panel for a person, a committee, or a bill in preview mode (components/SidePanel.tsx),
    // else the full page. The link's click handler closes this dialog.
    if (choiceHref(choices[index], workspace)) {
      list.current?.querySelector<HTMLElement>(`[id="${CSS.escape(optionId(index))}"]`)?.click();
      return;
    }
    chooseSearchChoice(choices[index], { open: () => undefined, ask, act });
  }

  function onKey(e: React.KeyboardEvent<HTMLInputElement>) {
    const move = searchMove(e.key, e.ctrlKey, activeRow, total);
    if (!move) return;
    e.preventDefault();
    if ("active" in move) return setActive(move.active);
    // Cmd-Enter or Ctrl-Enter opens the row's full page in a new tab, as Cmd-click does, and the
    // dialog stays (design spec section 10). A row with no page does what Enter does.
    const href = e.metaKey || e.ctrlKey ? choiceHref(choices[move.choose], workspace) : null;
    if (href) window.open(href, "_blank", "noopener");
    else choose(move.choose);
  }

  const results = flat.length;
  const counts = [
    results > 0 ? `${results} recently viewed ${workspace ? (results === 1 ? "bill" : "bills") : results === 1 ? "page" : "pages"}` : null,
    actions.length > 0 ? `${actions.length} ${actions.length === 1 ? "action" : "actions"}` : null,
  ].filter(Boolean);
  const noAction = command !== null && place !== null && actions.length === 0;
  const status =
    command !== null || state.status === "idle"
      ? counts.length > 0
        ? `${counts.join(" and ")}. Use the Up and Down arrows to move, Enter to choose.`
        : noAction
          ? "No actions match."
          : ""
      : state.status === "loading"
        ? "Searching."
        : state.status === "error"
          ? state.message
          : results === 0
            ? "No results."
            : `${results} ${results === 1 ? "result" : "results"}. Use the Up and Down arrows to move, Enter to open.`;

  return (
    <dialog ref={dialog} className="modal search" aria-labelledby={`${id}-label`} data-opened={by} data-by={by} {...inputMode}>
      <div className="search-field">
        <label id={`${id}-label`} htmlFor={`${id}-input`} className="sr-only">
          Search bills, votes, legislators, committees, hearings, executive orders, statutes, agency rules, lobbying, and
          Kestrel&rsquo;s pages
        </label>
        <svg aria-hidden="true" viewBox="0 0 16 16" width="18" height="18" className="search-icon">
          <circle cx="7" cy="7" r="5" fill="none" stroke="currentColor" strokeWidth="1.6" />
          <path d="M11 11l3.5 3.5" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" />
        </svg>
        <input
          ref={input}
          id={`${id}-input`}
          type="search"
          role="combobox"
          aria-expanded={total > 0}
          aria-controls={`${id}-list`}
          aria-autocomplete="list"
          aria-activedescendant={total > 0 ? optionId(activeRow) : undefined}
          autoComplete="off"
          spellCheck={false}
          enterKeyHint="go"
          maxLength={200}
          placeholder="Search bills, laws, rules, people, or groups"
          value={text}
          onChange={(e) => {
            setText(e.target.value);
            if (commandText(e.target.value) !== null) setActiveKey(null);
          }}
          onKeyDown={onKey}
        />
        {state.status === "loading" ? <span className="search-spinner" aria-hidden="true" /> : null}
        <button type="button" className="btn link search-close" onClick={requestClose}>
          Close
        </button>
      </div>
      <p className="sr-only" role="status" aria-live="polite">
        {status}
      </p>
      <SearchList
        id={id}
        groups={groups}
        text={askText}
        shownQ={shownQ}
        active={activeRow}
        // A row that slides under a resting mouse as the arrow keys scroll does not take the choice.
        onActive={(i) => dialog.current?.dataset?.by !== "keys" && setActive(i)}
        onCloseClick={onClose}
        onAsk={ask}
        listRef={list}
        loading={state.status === "loading"}
        workspace={workspace}
        actions={actions}
        onAction={act}
      />
      {/* A first search shows its status on screen too, so a slow answer never looks like nothing
          happened (K-433); the live region above already reads it out. */}
      {state.status === "loading" && groups.length === 0 ? (
        <p className="search-note search-loading" aria-hidden="true">
          <span className="search-spinner" aria-hidden="true" />
          {status}
        </p>
      ) : null}
      {state.status === "done" ? <SeeAll state={state} groups={groups} onClose={onClose} /> : null}
      {noAction ? <p className="search-note">No actions match &ldquo;{command}&rdquo;.</p> : null}
      {state.status === "idle" && command === null ? (
        <p className="search-note">
          Type a bill, law, or agency rule like HB 1427, RCW 82.04.272, or WAC 296-128-010. You can also search topics,
          legislators, committees, votes, or organizations like Microsoft.
        </p>
      ) : null}
      {state.status === "done" && total === 0 ? (
        <p className="search-note">
          Nothing matches &ldquo;{state.q}&rdquo;. Check the spelling, or try a bill number such as{" "}
          <span className="bill-no">HB 1427</span>.
        </p>
      ) : null}
      {state.status === "error" ? (
        <div className="search-note search-error-row">
          <span>{state.message}</span>
          <button type="button" className="btn small" onClick={() => setAttempt((n) => n + 1)}>
            Try again
          </button>
        </div>
      ) : null}
      <p className="search-keys" aria-hidden="true">
        <span>
          <kbd>Up</kbd> <kbd>Down</kbd> to move
        </span>
        <span>
          <kbd>Enter</kbd> to open
        </span>
        <span>
          <kbd>&gt;</kbd> for actions
        </span>
        <span>
          <kbd>Esc</kbd> to close
        </span>
      </p>
    </dialog>
  );
}
