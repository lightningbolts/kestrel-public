"use client";
// Keyboard shortcuts and the search dialog for the public site and the workspace (design spec
// section 10; K-34, decision 0041). One listener on the document reads each key through
// lib/keys.ts, which ignores keys typed into a field. SearchButton opens the same dialog.
// Enter on a row J and K focused clicks its link, so it follows the "Open bills in" choice the way
// a click does (K-164, decision 0222): a bill opens as a full page, or in the preview when chosen.
import { usePathname, useRouter } from "next/navigation";
import { useEffect, useRef, useState, type ComponentType } from "react";
import { MODAL_SELECTOR, SEQUENCE_MS, interpretKey, modalOpen, nextRow, rowPickBox, rowPositionButton, shortcutsFor, workspaceBase } from "@/lib/keys";
import { parseRecentPath, watchRecentView } from "@/lib/recentPublic";
import { clickMode, type InputMode } from "@/lib/inputMode";
import { useSoftNav } from "@/lib/softNav";
import { useAssistantStore } from "./assistant/AssistantProvider";
import { useBillOpen } from "./BillOpenSwitch";
import { showPageLoading } from "./PageLoading";
import { closeDialog, useModal } from "./useModal";

const OPEN_SEARCH = "kestrel:open-search";

// The search dialog is 28 kB that no first view draws, so it leaves the first load (K-930, decision
// 0831). It is fetched when the browser is idle, so Cmd-K and "/" still open it at once, and at the
// latest when it is first asked for.
// A plain import held in state, as AskAiMount does: next/dynamic would draw a placeholder of its own.
type SearchProps = { workspace: string | null; onClose: () => void; /** What opened it: a key opens it with no motion. */ by?: InputMode };
let Loaded: ComponentType<SearchProps> | null = null;
const loadSearch = () =>
  import("./SearchDialog").then((m) => {
    Loaded = m.SearchDialog;
    return m;
  });

/**
 * The search dialog, drawn once its script is here. When the script cannot load (a deploy in
 * between, or no network) the reader goes to the bill list, whose first field is a search.
 */
export function LazySearch(props: SearchProps) {
  const [Dialog, setDialog] = useState<ComponentType<SearchProps> | null>(() => Loaded);
  const { onClose } = props;
  const go = useSoftNav();
  const giveUp = useRef(() => {});
  useEffect(() => {
    giveUp.current = () => {
      onClose();
      go("/bills");
    };
  });
  useEffect(() => {
    if (Dialog) return;
    let live = true;
    loadSearch().then(
      (m) => {
        if (live) setDialog(() => m.SearchDialog);
      },
      () => {
        if (live) giveUp.current();
      },
    );
    return () => {
      live = false;
    };
  }, [Dialog]);
  return Dialog ? <Dialog {...props} /> : null;
}

/** Fetch the dialog, and a workspace's recent bills for it, ahead of the first open. */
const warmSearch = (workspace: string | null) =>
  void loadSearch()
    .then((m) => (workspace ? m.prefetchRecentBills(workspace) : undefined))
    .catch(() => undefined);
/** What owns the keyboard while open; only a shown match counts (modalOpen in lib/keys.ts). */
export const MODAL_OPEN = MODAL_SELECTOR;

/** The rows J and K move through: table rows and [data-row] items with a link, in the page. */
function rows(): HTMLElement[] {
  return Array.from(document.querySelectorAll<HTMLElement>("main table.t tbody tr, main [data-row]")).filter(
    (r) => r.querySelector("a[href]") && r.getClientRects().length > 0,
  );
}

function moveRow(delta: 1 | -1) {
  const list = rows();
  const current = list.findIndex((r) => r.contains(document.activeElement));
  const i = nextRow(list.length, current, delta);
  if (i === null) return;
  const row = list[i]!;
  row.querySelector<HTMLElement>("a[href]")?.focus({ preventScroll: true });
  row.scrollIntoView({ block: "nearest" });
}

/** The workspace table row that holds focus, after J, K, or Tab. */
function focusedRow(): HTMLElement | null {
  return document.activeElement?.closest<HTMLElement>("main table.t tbody tr") ?? null;
}

/** X: a click on the row's box, so the bulk bar counts it as it counts any click. */
export function pickRow(row: HTMLElement | null): boolean {
  const box = row ? rowPickBox(row) : null;
  if (!box || box.disabled) return false;
  box.click();
  return true;
}

/**
 * P: focus the row's position menu and open it as the Down arrow does, on the grade the bill has
 * now. A click would open it on the first grade, one Enter away from setting it.
 */
export function openRowPosition(row: HTMLElement | null): boolean {
  const button = row ? rowPositionButton(row) : null;
  if (!button || button.disabled) return false;
  button.scrollIntoView({ block: "nearest", inline: "nearest" });
  button.focus({ preventScroll: true });
  if (button.getAttribute("aria-expanded") !== "true") {
    button.dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowDown", bubbles: true, cancelable: true }));
  }
  return true;
}

export function KeyboardShortcuts() {
  const router = useRouter();
  const pathname = usePathname() ?? "/";
  const [search, setSearch] = useState<InputMode | null>(null);
  const [help, setHelp] = useState(false);
  const pending = useRef<{ key: string; at: number } | null>(null);

  useEffect(() => {
    function onKey(e: KeyboardEvent) {
      if (e.defaultPrevented || e.isComposing) return;
      // An open dialog (this one or any other, or the open folder drawer) owns the keyboard.
      if (modalOpen(document)) return;
      const p = pending.current && Date.now() - pending.current.at < SEQUENCE_MS ? pending.current.key : null;
      const { action, pending: next } = interpretKey(e, p, { pathname });
      pending.current = next ? { key: next, at: Date.now() } : null;
      if (!action) return;
      if (action.type === "pick" || action.type === "position") {
        // A held key acts once, and with no such row in focus the key is left to the page.
        const done = !e.repeat && (action.type === "pick" ? pickRow : openRowPosition)(focusedRow());
        if (done) e.preventDefault();
        return;
      }
      e.preventDefault();
      if (action.type === "search") setSearch("keys");
      else if (action.type === "help") setHelp(true);
      else if (action.type === "row") moveRow(action.delta);
      else {
        showPageLoading(action.href);
        router.push(action.href);
      }
    }
    const open = (e: Event) => setSearch((e as CustomEvent<InputMode | null>).detail ?? "pointer");
    document.addEventListener("keydown", onKey);
    window.addEventListener(OPEN_SEARCH, open);
    return () => {
      document.removeEventListener("keydown", onKey);
      window.removeEventListener(OPEN_SEARCH, open);
    };
  }, [pathname, router]);

  const wsBase = workspaceBase(pathname);

  // A signed-out reader's last bills, votes, and legislators, kept in this browser for the search
  // dialog (K-920). The header marks a signed-in reader in its layout effect, before this runs.
  const assistant = useAssistantStore();
  useEffect(() => {
    if (!parseRecentPath(pathname) || assistant.signedIn) return;
    return watchRecentView(pathname);
  }, [pathname, assistant]);

  // Fetch the dialog, and the workspace's recently viewed bills, when idle so Search opens with them at once.
  useEffect(() => {
    const w = window as Window & {
      requestIdleCallback?: (cb: () => void, o?: { timeout: number }) => number;
      cancelIdleCallback?: (h: number) => void;
    };
    if (w.requestIdleCallback) {
      const h = w.requestIdleCallback(() => warmSearch(wsBase), { timeout: 3000 });
      return () => w.cancelIdleCallback?.(h);
    }
    const t = window.setTimeout(() => warmSearch(wsBase), 800);
    return () => window.clearTimeout(t);
  }, [wsBase]);

  return (
    <>
      {search ? <LazySearch workspace={wsBase} by={search} onClose={() => setSearch(null)} /> : null}
      {help ? <KeysHelp onClose={() => setHelp(false)} /> : null}
    </>
  );
}

/** The search button in both navigations, with the / hint. */
export function SearchButton() {
  const pathname = usePathname() ?? "/";
  const warm = () => warmSearch(workspaceBase(pathname));
  return (
    <button
      type="button"
      className="btn search-btn"
      aria-keyshortcuts="/ Meta+K Control+K"
      data-tip="Search (/)"
      onClick={(e) => window.dispatchEvent(new CustomEvent<InputMode>(OPEN_SEARCH, { detail: clickMode(e) }))}
      onPointerEnter={warm}
      onFocus={warm}
    >
      <svg aria-hidden="true" viewBox="0 0 16 16" width="14" height="14">
        <circle cx="7" cy="7" r="5" fill="none" stroke="currentColor" strokeWidth="1.6" />
        <path d="M11 11l3.5 3.5" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" />
      </svg>
      <span>Search</span>
      <kbd aria-hidden="true">/</kbd>
    </button>
  );
}

/** The Keyboard shortcuts dialog (?), exported so its markup can be tested. */
export function KeysHelp({ onClose }: { onClose: () => void }) {
  const ref = useModal(onClose);
  const billOpen = useBillOpen();
  const inWorkspace = workspaceBase(usePathname() ?? "/") !== null;
  return (
    <dialog ref={ref} className="modal keys-help" aria-labelledby="keys-help-title">
      <div className="keys-help-head">
        <h2 id="keys-help-title">Keyboard shortcuts</h2>
        <button type="button" className="btn link" onClick={() => closeDialog(ref.current, onClose)} autoFocus>
          Close
        </button>
      </div>
      <table className="t keys-table">
        <tbody>
          {shortcutsFor(billOpen, inWorkspace).map((s) => (
            <tr key={s.label}>
              <td className="nowrap">
                {s.keys.map((k) => (
                  <span key={k}>
                    {k.split(" ").map((part, i) => (
                      <span key={i}>
                        {/* "Cmd K" is pressed together; "G W" is one key, then the other. */}
                        {i > 0 ? <span className="keys-then">{k.startsWith("Cmd") ? " " : " then "}</span> : null}
                        <kbd>{part}</kbd>
                      </span>
                    ))}
                  </span>
                ))}
              </td>
              <td>{s.label}</td>
            </tr>
          ))}
        </tbody>
      </table>
      <p className="note keys-note">Shortcuts wait while you type in a field.</p>
    </dialog>
  );
}
