"use client";
// Bills saved in this browser (K-919, decision 0820). Signed out, a bill page offers a Save button,
// and once something is saved a quiet "Saved (N)" opens the list; from two bills it carries one line
// inviting a free sign-up. Signed in, the same place asks once whether to move the saved bills into
// the Watchlist: one POST the reader clicks, and only the bills the server says it moved leave this
// browser. The server draws none of the saved bills, so the page is one document for every
// signed-out reader. Everything here needs scripts; without them the page has Track, a plain link.
import Link from "next/link";
import { useRef, useState, useSyncExternalStore, useTransition } from "react";
import { Toast } from "@/components/Toast";
import { placeMenu } from "@/lib/menuPlacement";
import { COPY as ALERT_COPY } from "@/lib/alertEventCopy";
import {
  INVITE_AT,
  readShortlist,
  removeBills,
  saveBill,
  serverShortlist,
  SHORTLIST_LIMIT,
  subscribeShortlist,
  type SavedBill,
} from "@/lib/localShortlist";

/** What a move did: `done` are the bills to clear from this browser. */
export type ShortlistMove = { ok: boolean; message: string; done: string[] };

const NOT_REMOVED = "This browser did not allow the change";

export function LocalShortlist({
  signedIn,
  bill,
  move,
}: {
  signedIn: boolean;
  /** The bill this page shows, which a signed-out reader can save. */
  bill?: SavedBill;
  /** The server action that puts bills in the Watchlist. Left out, the drawer links to /bills. */
  move?: (billIds: string[]) => Promise<ShortlistMove>;
}) {
  const bills = useSyncExternalStore(subscribeShortlist, readShortlist, serverShortlist);
  const [said, setSaid] = useState<{ n: number; text: string } | null>(null);
  const [pending, start] = useTransition();
  const drawer = useRef<HTMLDetailsElement>(null);
  const say = (text: string) => setSaid((s) => ({ n: (s?.n ?? 0) + 1, text }));
  const saved = bill ? bills.some((b) => b.billId === bill.billId) : false;
  // Once this bill is saved its drawer names it; a second "Saved" button beside "Saved (N)" read as
  // two different things (K-946). The drawer's own Remove takes it out.
  const showSave = Boolean(bill && !signedIn && !(saved && bills.length > 0));
  const count = `${bills.length} browser-saved ${bills.length === 1 ? "bill" : "bills"}`;

  function toggle() {
    if (!bill) return;
    if (saved) {
      say(
        removeBills([bill.billId])
          ? `Removed ${bill.identifier} from this browser`
          : `${NOT_REMOVED}, so ${bill.identifier} is still saved.`,
      );
      return;
    }
    const result = saveBill(bill);
    say(
      result.saved
        ? `Saved ${bill.identifier} in this browser`
        : result.full
          ? `This browser holds up to ${SHORTLIST_LIMIT} saved bills. Remove one, or sign up free to track more.`
          : "This browser does not allow saving. Track the bill instead.",
    );
  }

  /** The removed row held the focus, so it goes to the drawer's button (gone too when none are left). */
  function drop(b: SavedBill) {
    if (removeBills([b.billId])) drawer.current?.querySelector("summary")?.focus({ preventScroll: true });
    else say(`${NOT_REMOVED}, so ${b.identifier} is still saved.`);
  }

  function promote() {
    if (!move) return;
    start(async () => {
      const result = await move(bills.map((b) => b.billId)).catch(
        (): ShortlistMove => ({ ok: false, message: "Something went wrong. Your saved bills are still here.", done: [] }),
      );
      const cleared = result.done.length === 0 || removeBills(result.done);
      say(cleared ? result.message : `${result.message} ${NOT_REMOVED}, so they are still saved here too.`);
    });
  }

  return (
    <>
      {showSave && bill ? (
        <button type="button" className="btn js-only" aria-pressed={saved} onClick={toggle}>
          {saved ? "Saved" : ALERT_COPY.saveButton}
          <span className="sr-only">: {bill.identifier}</span>
        </button>
      ) : null}
      {bills.length > 0 ? (
        <details
          ref={drawer}
          className="pick"
          data-shortlist=""
          onToggle={() => {
            const el = drawer.current;
            if (el?.open) placeMenu(el.querySelector("summary"), el.querySelector<HTMLElement>(".pick-menu"));
          }}
          onKeyDown={(e) => {
            if (e.key !== "Escape" || !drawer.current?.open) return;
            drawer.current.open = false;
            drawer.current.querySelector("summary")?.focus({ preventScroll: true });
          }}
        >
          <summary className="btn">Saved ({bills.length})</summary>
          <div className="pick-menu">
            {signedIn ? (
              <div className="pick-note">
                <p>Move your {count} into your Watchlist?</p>
                {move ? (
                  <button type="button" disabled={pending} onClick={promote}>
                    {pending ? "Moving" : "Move to Watchlist"}
                  </button>
                ) : (
                  <Link href="/bills">Move them from the bill list</Link>
                )}
              </div>
            ) : bills.length >= INVITE_AT ? (
              <p className="pick-note">
                Saved in this browser only.{" "}
                <Link href={`/sign-up?redirect_url=${encodeURIComponent("/bills")}`} prefetch={false}>
                  Sign up free
                </Link>{" "}
                to sync across devices and get alerts.
              </p>
            ) : (
              <p className="pick-note">Saved in this browser only.</p>
            )}
            {bills.map((b) => (
              <div key={b.billId} className="pick-note">
                <Link className="bill-no" href={b.href} prefetch={false} title={b.title || undefined}>
                  {b.identifier}
                </Link>
                <button type="button" disabled={pending} onClick={() => drop(b)}>
                  Remove<span className="sr-only"> {b.identifier}</span>
                </button>
              </div>
            ))}
          </div>
        </details>
      ) : null}
      {said ? <Toast key={said.n} message={said.text} /> : null}
    </>
  );
}
