// The toolbar line "N bills, N new actions since you last looked" and Mark all as seen (design
// spec section 7). Marking writes the user's own last look at this folder (decision 0040).
//
// Caught up (K-917, decision 0818): with nothing new and a `triage` given, the line stays calm and
// keeps three things apart: unread activity ("No new activity"), outstanding work (positions to
// review), and deadlines (cutoffs and the next hearing). None of it is yellow, which means only
// "new since you last looked" (decision 0047). Every count links to what is behind it: straight to
// the one bill when it is one, else to the Needs attention list under the line, a native
// <details> that opens without scripts. A single cutoff shows its deadline, exemption note, and
// source in the open, since no list repeats them. A list past TRIAGE_ROWS links to all of it.
import Link from "next/link";
import type { ReactNode } from "react";
import { markSeenAction } from "@/lib/actions/track";
import { formatCount, plural } from "@/lib/format";
import { newHref, newPhrase } from "@/lib/data/seen";
import {
  attentionHref,
  hearingWhen,
  reviewHref,
  TRIAGE_ROWS,
  type AttentionList,
  type Triage,
} from "@/lib/data/triage";
import type { SeenKind } from "@kestrel/schema/app";
import { ActionForm } from "./ActionForm";
import { billHref, CutoffLine, ReviewLine, TriageSource } from "./TriageLines";

export function SeenBar({
  slug,
  kind,
  targetId,
  back,
  keep = {},
  bills,
  events,
  phrase,
  noun = "bill",
  triage,
  listed = false,
}: {
  slug: string;
  kind: Exclude<SeenKind, "bill">;
  targetId: string;
  back: string;
  /** The folder's view and page (view, page, before), kept on the way back; null or "" drops one. */
  keep?: Record<string, string | null | undefined>;
  /** How many bills (or legislators) the folder holds; null leaves the count out. */
  bills: number | null;
  events: number;
  /** The words for what is new, when the exact count is not known (K-1063). */
  phrase?: string;
  noun?: string;
  /** What needs attention once nothing is new (lib/data/triage.ts); left out, the line is as before. */
  triage?: Triage | null;
  /** The page lists every new action itself, so the line does not link to the page that does. */
  listed?: boolean;
}) {
  const count = bills === null ? null : `${formatCount(bills)} ${bills === 1 ? noun : `${noun}s`}`;
  if (events <= 0) {
    if (triage) return <CaughtUp slug={slug} count={count} empty={bills === 0} triage={triage} />;
    return count ? <p className="meta new-line">{bills === 0 ? `${count}.` : `${count}, nothing new since you last looked.`}</p> : null;
  }
  return (
    <div className="new-line meta seen-bar">
      <span>
        {count ? `${count}, ` : ""}
        {/* Yellow, because the phrase names only what is new since the last look (K-382). */}
        <span className="hl">{phrase ?? newPhrase(events)}</span>
      </span>
      <ActionForm action={markSeenAction.bind(null, slug)}>
        <input type="hidden" name="kind" value={kind} />
        <input type="hidden" name="targetId" value={targetId} />
        <input type="hidden" name="back" value={back} />
        {Object.entries(keep).map(([k, v]) => (v ? <input key={k} type="hidden" name={k} value={v} /> : null))}
        <button className="btn small" type="submit">
          Mark all as seen
        </button>
      </ActionForm>
      {/* Every one of them on one page, so no bill has to be opened to learn what changed (K-1068). */}
      {kind === "people" || listed ? null : (
        <Link className="btn small seen-all" href={newHref(slug, kind, targetId)}>
          See what is new
        </Link>
      )}
    </div>
  );
}

/** Under a list cut at TRIAGE_ROWS: the way to all of it, paged. */
function SeeAll({ slug, list, total, what }: { slug: string; list: AttentionList; total: number; what: string }) {
  return total > TRIAGE_ROWS ? (
    <li>
      <Link href={attentionHref(slug, list)}>{`See all ${formatCount(total)} ${what}`}</Link>
    </li>
  ) : null;
}

function CaughtUp({ slug, count, empty, triage }: { slug: string; count: string | null; empty: boolean; triage: Triage }) {
  const { reviews, near, missed, hearing } = triage;
  const reviewBills = new Set(reviews.map((r) => r.billId)).size;
  const parts: ReactNode[] = [];
  if (reviews.length > 0) {
    const href = reviews.length === 1 ? reviewHref(slug, reviews[0]!) : "#attention-review";
    parts.push(
      <Link key="review" href={href}>
        {`${plural(reviews.length, "position")} ${reviews.length === 1 ? "needs" : "need"} review`}
        {reviews.length > 1 && reviewBills > 1 ? ` on ${plural(reviewBills, "bill")}` : ""}
      </Link>,
    );
  }
  if (near.length > 0) {
    parts.push(
      <Link key="near" href={near.length === 1 ? billHref(slug, near[0]!.billId) : "#attention-cutoffs"}>
        {`${plural(near.length, "bill")} near a cutoff`}
      </Link>,
    );
  }
  if (missed.length > 0) {
    parts.push(
      <Link key="missed" href={missed.length === 1 ? billHref(slug, missed[0]!.billId) : "#attention-cutoffs"}>
        {`${plural(missed.length, "bill")} past a cutoff`}
      </Link>,
    );
  }
  if (hearing) {
    const body = [hearing.chamberName, hearing.committeeName].filter(Boolean).join(" ");
    parts.push(
      <span key="hearing">
        Next hearing:{" "}
        <Link href={billHref(slug, hearing.billId)}>
          {`${hearingWhen(hearing.startsAt, hearing.timeZone)}${body ? `, ${body}` : ""} (${hearing.identifier})`}
        </Link>
      </span>,
    );
  }
  const lead = count ? (empty ? `${count}.` : `${count}, nothing new since you last looked.`) : "No new activity.";
  const cutoffs = near.length + missed.length;
  const listed = reviews.length > 1 || cutoffs > 1;
  const cutoffRows = (
    <ul className="plain-list">
      {near.slice(0, TRIAGE_ROWS).map((c) => (
        <CutoffLine key={`n:${c.billId}`} slug={slug} c={c} missed={false} />
      ))}
      <SeeAll slug={slug} list="near" total={near.length} what="bills near a cutoff" />
      {missed.slice(0, TRIAGE_ROWS).map((c) => (
        <CutoffLine key={`m:${c.billId}`} slug={slug} c={c} missed />
      ))}
      <SeeAll slug={slug} list="missed" total={missed.length} what="bills past a cutoff" />
    </ul>
  );
  return (
    <div className="new-line meta caught-up" id="needs-attention">
      <div>
        <p>
          {lead}{" "}
          {parts.length === 0
            ? "No positions to review, no cutoff within 3 days, and no hearing ahead."
            : parts.map((p, i) => (
                <span key={i}>
                  {i > 0 ? " · " : ""}
                  {p}
                </span>
              ))}
        </p>
        {cutoffs === 1 ? (
          <>
            {cutoffRows}
            <TriageSource asOf={triage.asOf} />
          </>
        ) : null}
      </div>
      {listed ? (
        <details className="more">
          <summary>Needs attention</summary>
          {reviews.length > 1 ? (
            <>
              <h3 className="label" id="attention-review">
                Positions to review
              </h3>
              <ul className="plain-list">
                {reviews.slice(0, TRIAGE_ROWS).map((r) => (
                  <ReviewLine key={`${r.billId}:${r.clientId ?? ""}`} slug={slug} r={r} />
                ))}
                <SeeAll slug={slug} list="reviews" total={reviews.length} what="positions to review" />
              </ul>
            </>
          ) : null}
          {cutoffs > 1 ? (
            <>
              <h3 className="label" id="attention-cutoffs">
                Cutoffs
              </h3>
              {cutoffRows}
            </>
          ) : null}
          {cutoffs === 1 ? null : <TriageSource asOf={triage.asOf} />}
        </details>
      ) : null}
    </div>
  );
}
