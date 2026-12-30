"use client";
// The upgrade offer at a point of friction (K-913, decision 0814): a gated dashboard, scheduled
// reports, and the Free plan's one list and 25 bills. A calm white band, not a marketing box: what
// the plan adds and costs (PLAN_OFFERS), then one action that fits the reader.
//
// - An owner with no running subscription gets a plain POST form to Stripe Checkout for the plan,
//   monthly or yearly, and a quiet link to compare plans. It works without scripts.
// - An owner with a running subscription changes plan in the Stripe portal, since a second
//   Checkout would bill twice.
// - Anyone else is asked to have an owner upgrade.
// - A reader the page has not identified (`viewer` null) gets the plan line and a link to Plan and
//   billing, which itself shows each role what it may do.
//
// Nothing here writes the plan: the Stripe webhook does (AGENTS.md rule 20). Every action lands
// back on the Plan and billing tab, a fixed place (lib/actions/billing.ts).
//
// A client module so a form can show the offer after an in-place refusal (LimitUpgradeForm). Only
// components are exported for server pages (K-270).
import Link from "next/link";
import { useState, type ReactNode } from "react";
import { MenuSelect } from "@/components/MenuSelect";
import { openPortalAction, startCheckoutAction } from "@/lib/actions/billing";
import { freeLimitPlan, PLAN_OFFERS, priceLine, type PaidPlan } from "@/lib/billing/plans";
import { limitReason, type Doing } from "@/lib/freeLimit";
import { hasRunningSubscription, type Billing } from "@/lib/data/billing";
import { ActionForm, type FormAction } from "./ActionForm";
import { SubmitButton } from "./SubmitButton";

/** Plan names as the offer says them ("Upgrade to Team"). */
const NAMES: Record<PaidPlan, string> = { advocate: "Advocate", team: "Team", firm: "Firm" };

/** Who is reading: an owner (with the workspace's billing row) or not. Null: not known here. */
export type UpgradeViewer = { owner: boolean; billing: Billing | null } | null;

export type UpgradePromptProps = {
  slug: string;
  targetPlan: PaidPlan;
  /** Why the offer shows, in one plain sentence. */
  reason: string;
  viewer: UpgradeViewer;
  /** A figure the page already holds, such as "25 of 25 bills tracked". */
  evidence?: string;
  /** The bills behind `evidence` (AGENTS.md section 8: every number links to its bills). */
  evidenceHref?: string;
  /** What the reader was doing when the limit stopped it, and where to go back to after Checkout (K-940). */
  doing?: Doing | null;
  /** An extra class on the band, such as "track-upgrade" to place it under the bill's actions (K-949). */
  className?: string;
};

export function UpgradePrompt({ slug, targetPlan, reason, viewer, evidence, evidenceHref, doing, className }: UpgradePromptProps) {
  const offer = PLAN_OFFERS[targetPlan];
  const name = NAMES[targetPlan];
  const billingHref = `/w/${slug}/settings/billing`;
  let action: ReactNode;
  if (!viewer) {
    action = (
      <p className="note">
        Owners can upgrade under <Link href={billingHref}>Plan and billing</Link>.
      </p>
    );
  } else if (!viewer.owner) {
    action = <p className="note">Ask an owner to upgrade.</p>;
  } else if (hasRunningSubscription(viewer.billing)) {
    action = (
      <form action={openPortalAction.bind(null, slug)}>
        <SubmitButton className="btn">Change plan in billing</SubmitButton>
      </form>
    );
  } else {
    action = (
      <div className="row">
        <form className="row" action={startCheckoutAction.bind(null, slug)}>
          <input type="hidden" name="plan" value={targetPlan} />
          {doing ? <input type="hidden" name="resume" value={doing.resume} /> : null}
          {doing ? <input type="hidden" name="what" value={doing.what} /> : null}
          <MenuSelect
            name="interval"
            label="Billing"
            defaultValue="monthly"
            options={[
              { value: "monthly", label: `${offer.monthly} a month` },
              { value: "yearly", label: `${offer.yearly} a year` },
            ]}
          />
          <SubmitButton className="btn primary">Upgrade to {name}</SubmitButton>
        </form>
        <Link href={billingHref}>Compare plans</Link>
      </div>
    );
  }
  return (
    <section className={`band pad${className ? ` ${className}` : ""}`} data-upgrade={targetPlan} aria-label={`The ${name} plan`}>
      <div className="plan-now">
        <div>
          <p className="plan-name">{doing ? limitReason(doing.what) : reason}</p>
          {doing ? <p className="note">{reason}</p> : null}
          <p className="note">
            {name}: {priceLine(targetPlan)}, {offer.seats.toLowerCase()}. {offer.adds}.
          </p>
          {evidence ? (
            <p className="note">{evidenceHref ? <Link href={evidenceHref}>{evidence}</Link> : evidence}</p>
          ) : null}
        </div>
        {action}
      </div>
    </section>
  );
}

const LIMIT_REASON = "The Advocate plan has unlimited lists and bills.";

/**
 * The offer under a refusal at a Free-plan limit: one whose message names it (a no-script ?error=,
 * or a track refusal), or one the caller already knows was a limit (`refused`, the bulk add's
 * structured `overLimit`). With `atLimit`, also whenever the workspace already holds the most the
 * Free plan allows. One band at most.
 */
export function LimitUpgrade({
  slug,
  message,
  viewer,
  refused = false,
  atLimit,
  doing,
  className,
}: {
  slug: string;
  message: string | undefined;
  viewer: UpgradeViewer;
  refused?: boolean;
  atLimit?: { evidence: string; evidenceHref: string } | null;
  /** What was being done when the limit stopped it; the offer names it and resumes it after Checkout. */
  doing?: Doing | null;
  className?: string;
}) {
  const plan = freeLimitPlan(message);
  if (!plan && !refused && !atLimit) return null;
  return (
    <UpgradePrompt
      slug={slug}
      targetPlan={plan ?? "advocate"}
      reason={LIMIT_REASON}
      viewer={viewer}
      evidence={atLimit?.evidence}
      evidenceHref={atLimit?.evidenceHref}
      doing={doing}
      className={className}
    />
  );
}

/**
 * An ActionForm that, after an in-place refusal naming a Free-plan limit, shows the offer under the
 * form (outside it: forms do not nest). Without scripts the action redirects with ?error= and the
 * page's LimitUpgrade shows the offer instead.
 */
export function LimitUpgradeForm({
  action,
  slug,
  viewer,
  className,
  children,
}: {
  action: FormAction;
  slug: string;
  viewer: UpgradeViewer;
  className?: string;
  children: ReactNode;
}) {
  const [refusal, setRefusal] = useState<string | null>(null);
  return (
    <>
      <ActionForm action={action} className={className} onSettled={(r) => setRefusal(r.ok ? null : r.message)}>
        {children}
      </ActionForm>
      {freeLimitPlan(refusal) ? <LimitUpgrade slug={slug} message={refusal ?? undefined} viewer={viewer} /> : null}
    </>
  );
}
