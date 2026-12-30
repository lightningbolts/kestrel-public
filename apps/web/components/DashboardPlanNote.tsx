import { UpgradePrompt, type UpgradeViewer } from "./UpgradePrompt";
import type { Billing } from "@/lib/data/billing";

// A Free workspace sees this note alone on its dashboard: it has no dashboard job, so the panels
// and counts would all be empty (UI test 2026-11-25, F-31). It offers the Team plan where the reader
// can take it (K-913, decision 0814); the link goes to the Plan and billing tab, not a #billing
// anchor on the settings page, which no longer holds billing.
export function DashboardPlanNote({
  owner,
  base,
  billing,
}: {
  owner: boolean;
  /** The workspace's path, `/w/<slug>`. */
  base: string;
  /** The workspace's billing row, read for an owner. Left out, an owner gets the link alone. */
  billing?: Billing | null;
}) {
  const slug = base.replace(/^\/w\//, "");
  const viewer: UpgradeViewer = !owner ? { owner: false, billing: null } : billing === undefined ? null : { owner: true, billing };
  return (
    <UpgradePrompt slug={slug} targetPlan="team" reason="Workspace dashboards require a Team or Firm plan." viewer={viewer} />
  );
}
