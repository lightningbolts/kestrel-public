// The "How to weigh in" link card (spec section 18, B8; decision 0249): the bill page's box on a
// page of its own, with no site navigation, for a group to frame on its own site. It reads only
// public data; a reader's district cookie does not reach a frame on another site, so the card
// links to "Find your legislators" instead of naming them. It has no client script.
import type { Metadata } from "next";
import { notFound, permanentRedirect } from "next/navigation";
import * as route from "@/lib/route";
import { billTermRedirect, loadBill } from "@/lib/data/pageLoads";
import { commentFormUrl, fillLink, nextPublicHearing } from "@/lib/data/public";
import { WeighIn, adoptedResolutionNotice } from "@/components/WeighIn";
import { closedBillNotice, sessionLawCitation, signInClose } from "@/lib/weighIn";
import { siteUrl } from "@/lib/site";
import { isAdoptedResolution, isFinal } from "@/lib/stages";
import { billIsSimpleResolution } from "@/app/(public)/bills/[state]/[session]/[id]/resolution";

export const dynamic = "force-dynamic";

type Params = { state: string; session: string; id: string };

export const metadata: Metadata = { title: "How to weigh in", robots: { index: false } };

export default route.public(async function WeighInCard({ params }: { params: Promise<Params> }) {
  const { state, session, id } = await params;
  const shared = await loadBill(state, session, id);
  if (!shared) {
    // A year's address of a bill now kept under its two-year term (decision 0401).
    const moved = await billTermRedirect(state, session, id, "", {}, "/embed/bills");
    if (moved) permanentRedirect(moved);
    notFound();
  }
  const { bill, actions, stages, hearings, links, key, currentSessionIdentifier, lastRead } = shared;
  const hearing = nextPublicHearing(hearings, bill.id);
  const signup = links.find((l) => l.kind === "testimony_signup");
  // A one-chamber resolution's own chamber's passage is adoption, not a step toward a second one.
  const simpleResolution = await billIsSimpleResolution(bill.id);
  const closed =
    isFinal(bill.stage) || key.sessionEnded || (simpleResolution && isAdoptedResolution(bill.stage));
  const lastAction = actions[actions.length - 1];
  const closedOn =
    stages.find((s) => s.to === bill.stage && s.occurredOn)?.occurredOn ??
    lastAction?.actedOn ??
    bill.lastActionOn ??
    null;
  const adoptedOn =
    stages.find((s) => s.to === "passed_origin" && s.occurredOn)?.occurredOn ??
    lastAction?.actedOn ??
    bill.lastActionOn ??
    null;
  const closure =
    simpleResolution && isAdoptedResolution(bill.stage)
      ? adoptedResolutionNotice(adoptedOn)
      : closedBillNotice(bill.stage, closedOn, sessionLawCitation(actions));
  return (
    <main id="main" className="embed-card">
      <WeighIn
        card
        billIdentifier={bill.identifier}
        stateName={bill.jurisdictionName}
        closedNotice={closure}
        hearing={hearing}
        close={hearing ? signInClose(hearing) : null}
        signupUrl={
          hearing && signup
            ? fillLink(signup.urlPattern, { bill: key.baseNumber, session: key.session, hearing: hearing.sourceKey })
            : null
        }
        hasSignupLink={Boolean(signup)}
        commentUrl={closed ? null : commentFormUrl(links, key, currentSessionIdentifier, bill.stage)}
        seats={null}
        timeZone={bill.timeZone}
        fallback={lastRead}
        billUrl={`${siteUrl()}/bills/${bill.abbr}/${key.session}/${id}`}
      />
    </main>
  );
});
