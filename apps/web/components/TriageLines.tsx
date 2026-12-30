// The rows behind the caught-up line's counts (K-917, decision 0818), shared by the line itself
// (SeenBar) and the full, paged lists at /w/[ws]/attention, so both say the same words.
import Link from "next/link";
import type { ReactNode } from "react";
import { formatAsOf } from "@/lib/format";
import { cutoffDay, daysLeftText, reviewHref, type CutoffBill, type StaleReview } from "@/lib/data/triage";

export const billHref = (slug: string, billId: string) => `/w/${slug}/bills/${billId}`;

/** One stale position, linked to its exact comparison. */
export function ReviewLine({ slug, r }: { slug: string; r: StaleReview }) {
  return (
    <li>
      <Link href={reviewHref(slug, r)}>{r.identifier}</Link>
      {`, ${r.clientName ?? "the workspace's own position"}: set on ${r.fromLabel ?? "no version"}, now ${r.toLabel}.`}
    </li>
  );
}

/** One cutoff line in the spec's words (design spec section 11): days left in --warn at 3 or fewer. */
export function CutoffLine({ slug, c, missed }: { slug: string; c: CutoffBill; missed: boolean }) {
  return (
    <li>
      <Link href={billHref(slug, c.billId)}>{c.identifier}</Link>
      {": "}
      <CutoffWhat c={c} missed={missed} />
    </li>
  );
}

function CutoffWhat({ c, missed }: { c: CutoffBill; missed: boolean }) {
  return (
    <>
      {missed ? (
        `Likely dead under the ${cutoffDay(c.on)} cutoff (${c.label}).`
      ) : (
        <>
          {`${c.label}, by ${cutoffDay(c.on, { weekday: true })} `}
          (<span className="warn-text">{daysLeftText(c.daysLeft)}</span>).
        </>
      )}
      {c.exemptNote ? <span className="note"> {c.exemptNote}</span> : null}
    </>
  );
}

/**
 * One row of the full Needs attention list (K-927): the bill, its title, what changed, and for an
 * editor a way to the position form in the bill page's Positions card.
 */
function AttentionRow(props: { slug: string; billId: string; identifier: string; title?: string; href: string; actionHref?: string; canEdit: boolean; children: ReactNode }) {
  return (
    <li>
      <div className="row-list-main">
        <Link href={props.href}>{props.identifier}</Link>
        {props.title ? <span className="row-list-title">{props.title}</span> : null}
        <p className="note">{props.children}</p>
      </div>
      {props.canEdit ? (
        <Link href={props.actionHref ?? `${billHref(props.slug, props.billId)}#positions`} className="btn small">
          Review position
        </Link>
      ) : null}
    </li>
  );
}

export function ReviewRow({ slug, r, canEdit }: { slug: string; r: StaleReview; canEdit: boolean }) {
  const href = reviewHref(slug, r);
  return (
    <AttentionRow slug={slug} billId={r.billId} identifier={r.identifier} title={r.title} href={href} actionHref={href} canEdit={canEdit}>
      {`${r.clientName ?? "The workspace's own position"}: set on ${r.fromLabel ?? "no version"}, now ${r.toLabel}.`}
    </AttentionRow>
  );
}

export function CutoffRow({ slug, c, missed, canEdit }: { slug: string; c: CutoffBill; missed: boolean; canEdit: boolean }) {
  return (
    <AttentionRow slug={slug} billId={c.billId} identifier={c.identifier} title={c.title} href={billHref(slug, c.billId)} canEdit={canEdit}>
      <CutoffWhat c={c} missed={missed} />
    </AttentionRow>
  );
}

export function TriageSource({ asOf }: { asOf: Date }) {
  return (
    <p className="source">
      As of {formatAsOf(asOf)}, from the workspace&apos;s positions, the legislatures&apos; session cutoffs, and hearing
      schedules.
    </p>
  );
}
