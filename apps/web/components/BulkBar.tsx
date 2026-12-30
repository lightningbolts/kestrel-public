"use client";
// The list table's bulk bar (K-916, plan T4, decision 0817). The table's row checkboxes belong to
// this form by its id (BillTable `select`), so the form sends the ticked item ids with the chosen
// action: Assign owner, Set position, Add to list, Mark selected as seen, or Remove from list.
//
// With scripts the bar floats at the foot of the window once a bill is ticked and names how many;
// a click on the head's box ticks every row on the page, and Shift-click ticks the range from the
// last box clicked. Remove asks first in the site's confirm dialog, naming the positions it would
// delete, and sends that count. Without scripts the bar sits under the table, each button posts the form, and Remove
// lands on the list's own confirm step (BulkRemoveConfirm), which names the bills and the count.
import { AppRouterContext } from "next/dist/shared/lib/app-router-context.shared-runtime";
import Link from "next/link";
import { useContext, useEffect, useRef, useState, type MouseEvent as ReactMouseEvent } from "react";
import type { ConfirmAsk } from "./ConfirmButton";
import { NOTHING_LOST, NOT_CHECKED } from "@/lib/removal";
import { ConfirmDialog } from "./ConfirmDialog";
import { ActionForm, useScripted, type FormAction } from "./ActionForm";
import { MenuSelect, type MenuOption } from "./MenuSelect";
import { SubmitButton } from "./SubmitButton";
import { showToast } from "./Toast";
import { copyBriefing, type BriefingAnswer } from "@/lib/briefingCopy";

/** "1 bill" or "12 bills". */
export function billCount(n: number): string {
  return `${n.toLocaleString("en-US")} ${n === 1 ? "bill" : "bills"}`;
}

/** The boxes in [from, to], in either order, set to `checked`: what a Shift-click does. */
export function tickRange(boxes: readonly { checked: boolean }[], from: number, to: number, checked: boolean): void {
  const [a, b] = from <= to ? [from, to] : [to, from];
  for (let i = a; i <= b; i++) boxes[i]!.checked = checked;
}

function rowBoxes(form: string): HTMLInputElement[] {
  return [...document.querySelectorAll<HTMLInputElement>(`input[data-bulk-row][form="${CSS.escape(form)}"]`)];
}

/**
 * The head's box, which ticks every row on the page. Only a script can do that, so it is drawn
 * once the page has hydrated; without scripts the row boxes work on their own.
 */
export function SelectAll({ form }: { form: string }) {
  if (!useScripted()) return null;
  return (
    <label className="bulk-pick">
      <input type="checkbox" data-bulk-all={form} aria-label="Select every bill on this page" />
    </label>
  );
}

export function BulkBar({
  form,
  action,
  ask,
  owners,
  grades,
  holders,
  lists,
  briefing,
}: {
  /** The form's id, which the row checkboxes name. */
  form: string;
  action: FormAction;
  /** Reads what removing these items deletes, as they are ticked, so the confirm opens whole (K-1076). */
  ask: (itemIds: string[]) => Promise<ConfirmAsk>;
  /** Assign to me, Unassign, then each member who can own a bill. */
  owners: MenuOption[];
  grades: MenuOption[];
  /** The workspace and its clients, when it has clients: the position's holder must be chosen. */
  holders: MenuOption[] | null;
  /** The workspace's other open lists. */
  lists: MenuOption[];
  /** Reads the ticked bills for Copy briefing (K-940). Without it the button is not drawn. */
  briefing?: (itemIds: string[]) => Promise<BriefingAnswer>;
}) {
  const scripted = useScripted();
  const [count, setCount] = useState(0);
  // K-1044: the bar fades in and out only once it has settled after hydration, so the page's first
  // paint (the no-script bar becoming the hidden floating one) never animates.
  const [moving, setMoving] = useState(false);
  useEffect(() => {
    if (!scripted) return;
    // A timer stands in where there are no frames (a test's DOM), so the bar still settles.
    if (typeof requestAnimationFrame !== "function") {
      const t = setTimeout(() => setMoving(true), 32);
      return () => clearTimeout(t);
    }
    let f = requestAnimationFrame(() => (f = requestAnimationFrame(() => setMoving(true))));
    return () => cancelAnimationFrame(f);
  }, [scripted]);
  const [confirm, setConfirm] = useState<{ n: number; asked: ConfirmAsk } | null>(null);
  // The reader pressed Remove before the answer came: the button waits, and the dialog opens with it.
  const [waiting, setWaiting] = useState(false);
  // K-1091 (decision 0945): the first bill ticked with a mouse does not raise the bar until the pointer
  // leaves the column of boxes, so the bar never slides over the next box the reader is about to tick.
  const [held, setHeld] = useState(false);
  const last = useRef<number | null>(null);
  const asking = useRef(0);
  const answer = useRef<{ key: string; read: Promise<ConfirmAsk> } | null>(null);
  const picked = () => rowBoxes(form).filter((b) => b.checked).map((b) => b.value);
  const confirmed = useRef<HTMLButtonElement>(null);
  const dock = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const all = () => document.querySelector<HTMLInputElement>(`input[data-bulk-all="${CSS.escape(form)}"]`);
    const sync = () => {
      const boxes = rowBoxes(form);
      const n = boxes.filter((b) => b.checked).length;
      setCount(n);
      const head = all();
      if (head) {
        head.checked = n > 0 && n === boxes.length;
        head.indeterminate = n > 0 && n < boxes.length;
      }
    };
    const onClick = (e: MouseEvent) => {
      const t = e.target;
      if (!(t instanceof HTMLInputElement) || t.type !== "checkbox") return;
      if (t.dataset.bulkAll === form) {
        for (const b of rowBoxes(form)) b.checked = t.checked;
        last.current = null;
      } else if (t.hasAttribute("data-bulk-row") && t.getAttribute("form") === form) {
        const boxes = rowBoxes(form);
        const i = boxes.indexOf(t);
        // A tick from the keyboard, a finger or a script has no pointer to wait for.
        if (t.checked && (e as PointerEvent).pointerType === "mouse" && boxes.every((b) => b === t || !b.checked)) setHeld(true);
        if (e.shiftKey && last.current !== null && last.current < boxes.length) tickRange(boxes, last.current, i, t.checked);
        last.current = i;
      } else return;
      // A new selection closes a confirm that counted the old one, and drops one on its way.
      asking.current++;
      setWaiting(false);
      setConfirm(null);
      sync();
    };
    document.addEventListener("click", onClick);
    document.addEventListener("change", sync);
    const el = document.getElementById(form);
    const reset = () => setTimeout(sync);
    el?.addEventListener("reset", reset);
    // Rows come and go as the table refreshes after an action or a live notice.
    const table = document.querySelector(`[data-bulk-table="${CSS.escape(form)}"]`);
    const watch = new MutationObserver(sync);
    if (table) watch.observe(table, { childList: true, subtree: true });
    sync();
    return () => {
      document.removeEventListener("click", onClick);
      document.removeEventListener("change", sync);
      el?.removeEventListener("reset", reset);
      watch.disconnect();
    };
  }, [form]);

  useEffect(() => {
    if (!held) return;
    const show = () => setHeld(false);
    const onMove = (e: PointerEvent) => {
      const cell = e.target instanceof Element ? e.target.closest(".col-pick") : null;
      if (!cell?.closest(`[data-bulk-table="${CSS.escape(form)}"]`)) show();
    };
    const page = document.documentElement;
    document.addEventListener("pointermove", onMove);
    document.addEventListener("keydown", show);
    page.addEventListener("pointerleave", show);
    return () => {
      document.removeEventListener("pointermove", onMove);
      document.removeEventListener("keydown", show);
      page.removeEventListener("pointerleave", show);
    };
  }, [held, form]);

  // K-946: the dock starts under the table's column headings, and the zone keeps the bar's room under
  // the table, so the floating bar never rides over a heading or a filter and ticking moves nothing.
  useEffect(() => {
    const box = dock.current;
    const zone = box?.closest<HTMLElement>(".bulk-zone");
    if (!scripted || !box || !zone) return;
    const bar = box.querySelector<HTMLElement>(".bulk-bar");
    const table = zone.querySelector("table");
    const measure = () => {
      const head = table?.tHead;
      if (head) zone.style.setProperty("--bulk-head", `${Math.round(head.getBoundingClientRect().bottom - zone.getBoundingClientRect().top)}px`);
      if (bar) zone.style.setProperty("--bulk-room", `${Math.round(bar.offsetHeight) + 32}px`);
    };
    measure();
    const sizes = typeof ResizeObserver === "undefined" ? null : new ResizeObserver(measure);
    if (bar) sizes?.observe(bar);
    if (table) sizes?.observe(table);
    window.addEventListener("resize", measure);
    return () => {
      sizes?.disconnect();
      window.removeEventListener("resize", measure);
      zone.style.removeProperty("--bulk-head");
      zone.style.removeProperty("--bulk-room");
    };
  }, [scripted]);

  /** What removing `ids` deletes: the read already on its way for them, or a new one. */
  function effect(ids: string[]): Promise<ConfirmAsk> {
    const key = ids.join();
    if (answer.current?.key !== key) {
      // A failed read still lets the reader go on: the server counts again and refuses a mismatch.
      answer.current = { key, read: ask(ids).then((r) => r ?? {}, () => ({})) };
    }
    return answer.current.read;
  }
  // Read once the ticking pauses, so the answer is here by the time Remove is pressed. `count` alone
  // misses a swap of one bill for another; pressing Remove then reads for the bills ticked now.
  const reads = useRef(effect);
  reads.current = effect;
  useEffect(() => {
    if (!scripted || count === 0) return;
    const t = setTimeout(() => void reads.current(rowBoxes(form).filter((b) => b.checked).map((b) => b.value)), 250);
    return () => clearTimeout(t);
  }, [scripted, count, form]);

  function clear() {
    asking.current++;
    answer.current = null;
    setWaiting(false);
    for (const b of rowBoxes(form)) b.checked = false;
    last.current = null;
    setConfirm(null);
    setCount(0);
    const head = document.querySelector<HTMLInputElement>(`input[data-bulk-all="${CSS.escape(form)}"]`);
    if (head) {
      head.checked = false;
      head.indeterminate = false;
    }
  }

  async function onCopyBriefing() {
    const ids = rowBoxes(form).filter((b) => b.checked).map((b) => b.value);
    if (ids.length === 0 || !briefing) return;
    const r = await copyBriefing(briefing(ids));
    showToast(r.ok ? `Copied a briefing of ${billCount(r.count)}` : r.message);
  }

  function openConfirm(e: ReactMouseEvent<HTMLButtonElement>) {
    // Without scripts the button posts "remove" and the list's confirm step asks instead.
    e.preventDefault();
    const ids = picked();
    if (ids.length === 0 || waiting) return;
    const n = ++asking.current;
    setWaiting(true);
    void effect(ids).then((asked) => {
      if (n !== asking.current) return;
      setWaiting(false);
      setConfirm({ n: ids.length, asked });
    });
  }

  const empty = scripted && (count === 0 || held);
  return (
    <div className="bulk-dock" data-floating={scripted ? "" : undefined} ref={dock}>
      <ActionForm
        id={form}
        action={action}
        className="bulk-bar"
        aria-label="Selected bills"
        data-empty={empty ? "" : undefined}
        data-floating={scripted ? "" : undefined}
        data-motion={moving ? "" : undefined}
        onSettled={(r) => {
          answer.current = null;
          setConfirm(null);
          if (r.ok) clear();
        }}
      >
        {/* K-946, K-1046: two balanced rows from 1280 px, each menu beside its own button: the count,
            Owner, List and Remove from list in the first; Position for, Position, Mark selected as
            seen and Copy briefing in the second. Below 1280 px the rows flow as one wrapped line,
            and on a phone both become one scrolling line. */}
        <span className="bulk-row">
          <span className="bulk-count" aria-live="polite">
            {scripted ? `${billCount(count)} selected` : "Tick bills in the table, then choose what to do with them."}
          </span>
          {scripted ? (
            <button type="button" className="btn small" onClick={clear}>
              Clear
            </button>
          ) : null}
          <span className="bulk-group">
            <MenuSelect name="assignee" label="Owner" placeholder="Owner" options={owners} />
            <button type="submit" className="btn small" name="op" value="assign">
              Assign owner
            </button>
          </span>
          {lists.length > 0 ? (
            <span className="bulk-group">
              <MenuSelect name="toList" label="List" placeholder="List" options={lists} />
              <button type="submit" className="btn small" name="op" value="copy">
                Add to list
              </button>
            </span>
          ) : null}
          <button type="submit" className="btn small danger" name="op" value="remove" aria-haspopup={scripted ? "dialog" : undefined} aria-busy={waiting || undefined} onClick={scripted ? openConfirm : undefined}>
            Remove from list
          </button>
          {confirm ? (
            <>
              {Object.entries(confirm.asked.fields ?? {}).map(([name, value]) => (
                <input key={name} type="hidden" name={name} value={value} />
              ))}
              {/* The submitter the dialog's yes sends the form with. */}
              <button ref={confirmed} type="submit" name="op" value="remove-confirmed" hidden tabIndex={-1} />
              <ConfirmDialog
                title={`Remove ${billCount(confirm.n)} from this list?`}
                detail={confirm.asked.detail ?? (confirm.asked.fields ? NOTHING_LOST : NOT_CHECKED)}
                action="Remove"
                onConfirm={() => {
                  const button = confirmed.current;
                  button?.form?.requestSubmit(button);
                }}
                onClose={() => setConfirm(null)}
              />
            </>
          ) : null}
        </span>
        <span className="bulk-row">
          <span className="bulk-group">
            {holders ? <MenuSelect name="holder" label="Position for" placeholder="Position for" options={holders} /> : null}
            <MenuSelect name="grade" label="Position" placeholder="Position" options={grades} />
            <button type="submit" className="btn small" name="op" value="position">
              Set position
            </button>
          </span>
          <button type="submit" className="btn small" name="op" value="seen">
            Mark selected as seen
          </button>
          {scripted && briefing ? (
            <button type="button" className="btn small" onClick={onCopyBriefing}>
              Copy briefing
            </button>
          ) : null}
        </span>
      </ActionForm>
    </div>
  );
}

/**
 * The no-script confirm step of a bulk removal (K-916): the bills the address names, what removing
 * them deletes, and a required "Yes" box, so the reader agrees to the exact count before anything
 * goes. The form sends that count; the server counts again under its locks and refuses a change.
 */
export function BulkRemoveConfirm({
  action,
  items,
  line,
  positions,
  cancelHref,
}: {
  action: FormAction;
  items: { itemId: string; identifier: string }[];
  /** What the removal deletes, or null when it deletes no positions. */
  line: string | null;
  positions: number;
  cancelHref: string;
}) {
  const router = useContext(AppRouterContext);
  const n = billCount(items.length);
  return (
    <ActionForm
      action={action}
      className="box bulk-confirm"
      aria-label={`Remove ${n} from this list?`}
      onSettled={(r) => {
        if (r.ok) router?.replace(cancelHref, { scroll: false });
      }}
    >
      <p className="confirm-line">Remove {n} from this list?</p>
      <p className="note">{items.map((i) => i.identifier).join(", ")}</p>
      {line ? <p className="note confirm-detail">{line}</p> : null}
      {items.map((i) => (
        <input key={i.itemId} type="hidden" name="itemId" value={i.itemId} />
      ))}
      <input type="hidden" name="dropPositions" value={String(Math.max(positions, 0))} />
      <label className="check confirm-line">
        <input type="checkbox" name="_confirmed" value="1" required /> Yes, remove {n} from this list
      </label>
      <span className="confirm-buttons">
        <SubmitButton className="btn small danger" name="op" value="remove-confirmed">
          Remove
        </SubmitButton>
        <Link className="btn small" href={cancelHref} scroll={false}>
          Cancel
        </Link>
      </span>
    </ActionForm>
  );
}
