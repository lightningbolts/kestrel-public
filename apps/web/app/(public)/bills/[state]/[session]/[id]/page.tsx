// Public bill page (spec section 17, design spec section 9): what it does, where it stands, how
// the reader's legislators voted, history, the text versions, votes, and comment and testimony
// links. The full text and what changed between versions have their own page, ./text (decisions
// 0056 and 0058), and long lists fold under "Show all". It hides every workspace tool (positions,
// clients, drafts).
import type { Metadata } from "next";
import Link from "next/link";
import { notFound, permanentRedirect } from "next/navigation";
import { cookies, headers } from "next/headers";
import { CURRENT_WORKSPACE_COOKIE, recordPublicView } from "@/lib/data/views";
import * as route from "@/lib/route";
import { legislatureName, placeLabel } from "@/lib/congress";
import { billTermRedirect, loadBill, loadBillStatutes, loadBillVersions, loadMemberCasts, loadVotePage } from "@/lib/data/pageLoads";
import { isBillRoute, sessionParam } from "@/lib/billRoute";
import { More } from "@/components/More";
import { SummaryLengthsBox, summaryChoices } from "@/components/SummaryLengths";
import { AddressForm } from "@/components/AddressForm";
import { PersonName } from "@/components/PersonName";
import { suffixDistrict } from "@/lib/chambers";
import { SourceLine } from "@/components/SourceLine";
import { billPageTitle } from "@/components/BillText";
import { billTextAdapter, legislatureNoun, capitalizeFirst, sourceName } from "@/lib/sources";
import { AskAiSection, previousWithText } from "@/lib/workspace-slots/server";
import { BillLobbying } from "@/components/lobbying/BillLobbying";
import { StageBar, stageMeaning, StageTrack } from "@/components/StageBar";
import { ShareButton } from "@/lib/workspace-slots/client";
import { PageShell } from "@/components/PageShell";
import { HistoryLog } from "@/components/HistoryLog";
import { VotePanel } from "@/components/VotePanel";
import { SeatChart } from "@/components/SeatChart";
import { VoteMark } from "@/components/Votes";
import { committeesFor, membersFor, type Member } from "@/lib/data/people";
import { jurisdiction, type HearingRow } from "@/lib/data/public";
import { AGENDA_KIND_WORDS, hearingHref, statusNote } from "@/lib/hearing-filters";
import {
  agendaKindPhrase,
  commentFormUrl,
  fillLink,
  nextAgendaItem,
  nextPublicHearing,
  withPublic,
} from "@/lib/data/public";
import { readDistrictCookie } from "@/lib/data/reps";
import { WeighIn, adoptedResolutionNotice, embedSnippet, type ReaderSeats } from "@/components/WeighIn";
import { closedBillNotice, seatsOn, sessionLawCitation, signInClose, type CommitteeSeat } from "@/lib/weighIn";
import { DescriptionText, cleanDescription } from "./WhatItDoes";
import { billIsSimpleResolution } from "./resolution";
import { holdBillPage } from "./bundle";
import { latestFloorRollCall, newestWithText } from "./picks";
import { loadSections } from "./sections";
import { siteUrl } from "@/lib/site";
import { currentUserId } from "@/lib/workspace-slots/server";
import { targetsForBill, trackTargetsOn, withoutNames } from "@/lib/data/track";
import { TrackButton } from "@/components/TrackButton";
import { VersionLabel } from "@/components/Define";
import { HearingDetails } from "@/components/HearingDetails";
import { LocalShortlist } from "@/components/LocalShortlist";
import { onOneConnection, publicConnection, type PublicConnection } from "@/lib/cache";
import { CopyCitationButton } from "@/components/CopyCitationButton";
import { formatCount, formatDate, plural, sponsorRole } from "@/lib/format";
import { isAdoptedResolution, isFinal, soleChamber, stageLabel } from "@/lib/stages";
import { billSocialMetadata, primarySponsor } from "@/lib/publicMetadata";
import { DetailedSummaryBox, RelatedBillsBox } from "@/components/MachineText";
import { loadBillFiscal, loadBillGraph, loadBillMachineText, loadBillSignIns } from "@/lib/data/pageLoads";
import { BillConnections } from "@/components/BillConnections";
import { parseBillLinksView } from "@/lib/bills/graphView";
import { asUser } from "@/lib/db";
import { runInBackground } from "@/lib/waitUntil";
import { lawWorkspaceOn } from "@/lib/data/statuteOverlay";
import { billGraphOverlay } from "@/lib/data/billGraphOverlay";
import { FiscalNotes } from "@/components/FiscalNotes";
import { fiscalEmpty } from "@/lib/data/fiscalNotes";
import { WhoSignedIn } from "@/components/WhoSignedIn";
import { testimonyEmpty } from "@/lib/data/testimony";
import { OutLink } from "@/components/OutLink";
import { PolicySpread } from "@/components/Compare";
import { compareHref, loadPolicySpread, MAX_BILLS } from "@/lib/data/compare";
import { BillCodeChanges } from "@/components/BillCodeChanges";
import { RulesForBill } from "@/components/rules/RulesForBill";
import { statesPositions } from "@/lib/data/lobbyingLabels";

export const dynamic = "force-dynamic";

type Params = { state: string; session: string; id: string };

/** Rows shown before a list folds under "Show all" (decision 0058). */
const VOTES_SHOWN = 3;
const SPONSORS_SHOWN = 12;
const HEARINGS_SHOWN = 5;
/** With no companion on file, "Compare side by side" takes this many of the closest related bills. */
const COMPARE_RELATED = 2;

// The bill itself comes from the shared cache (lib/data/pageLoads.ts); the reader's own legislators
// depend on the district cookie and are read fresh.
export async function generateMetadata({ params }: { params: Promise<Params> }): Promise<Metadata> {
  const { state, session, id } = await params;
  await holdBillPage(state, session, id);
  const shared = await loadBill(state, session, id);
  if (!shared) return { title: "Bill not found" };
  const { bill } = shared;
  const simpleResolution = await billIsSimpleResolution(bill.id);
  const stage = stageLabel(bill.stage, bill.abbr, soleChamber(shared.chambers), simpleResolution);
  const prime = primarySponsor(shared.sponsors);
  const url = `${siteUrl()}/bills/${bill.abbr}/${shared.key.session}/${id.toLowerCase()}`;
  const social = billSocialMetadata({
    identifier: bill.identifier,
    title: bill.shortTitle ?? bill.title,
    stage,
    sponsor: prime ? { name: prime.name, party: prime.party, district: prime.district } : null,
    jurisdiction: placeLabel({ abbr: bill.abbr, name: bill.jurisdictionName }),
    session: bill.sessionName,
    url,
  });
  return {
    // A very long official title is cut for the tab, at 120 characters with an ellipsis (K-603).
    title: billPageTitle(bill.identifier, bill.shortTitle ?? bill.title, "", 120),
    description: social.description,
    openGraph: social.openGraph,
    twitter: social.twitter,
    alternates: social.alternates,
  };
}

export default route.public(async function PublicBillPage({
  params,
  searchParams,
}: {
  params: Promise<Params>;
  searchParams: Promise<Record<string, string | string[] | undefined>>;
}) {
  const { state, session, id } = await params;
  const query = await searchParams;
  // Addresses from before the text page (decision 0058) carried the version and the pair here.
  // Only a bill-shaped address is sent on, each part escaped (decision 0413).
  if (query.version || query.from || query.to) {
    if (!isBillRoute(state, session, id)) notFound();
    const keep = new URLSearchParams();
    for (const k of ["version", "from", "to"]) {
      const v = query[k];
      if (typeof v === "string") keep.set(k, v);
    }
    const path = [state, sessionParam(session), id].map(encodeURIComponent).join("/");
    permanentRedirect(`/bills/${path}/text?${keep.toString()}`);
  }
  // The shared bill, the reader's district, and the reader's id do not depend on each other.
  const [choice, shared, userId] = await Promise.all([
    readDistrictCookie(),
    // The page's shared reads come as one entry (bundle.ts); the loaders below then find them held.
    holdBillPage(state, session, id).then(() => loadBill(state, session, id)),
    currentUserId(),
  ]);
  if (!shared) {
    // A year's address of a bill now kept under its two-year term (decision 0401).
    const moved = await billTermRedirect(state, session, id, "", query);
    if (moved) permanentRedirect(moved);
    notFound();
  }
  // A saved address in another state has no legislators who vote on a state bill.
  const otherState =
    choice && shared.bill.abbr !== "us" && choice.stateAbbr.toLowerCase() !== shared.bill.abbr.toLowerCase()
      ? choice.stateAbbr.toLowerCase()
      : null;
  const cookieSlug = userId ? ((await cookies()).get(CURRENT_WORKSPACE_COOKIE)?.value ?? null) : null;
  const linksView = parseBillLinksView(query.links);
  const linksMine = query.mine === "1";
  // The five shared reads that follow the bill take turns on one connection, opened only if one of
  // them misses its cache entry (decisions 0831 and 0833: the web pool holds 30).
  const trailing = publicConnection({ pipeline: true });
  const [
    [readerMembers, addressPlace], textData, [tracks, activeWorkspace], simpleResolution,
    [machine, spread, fiscal, signIns, graph],
  ] = await Promise.all([
    choice
      ? withPublic((client) => Promise.all([
          membersFor(client, choice),
          otherState ? jurisdiction(client, otherState) : null,
        ]))
      : [[], null] satisfies [Member[], null],
    loadBillVersions(shared.bill.id),
    // Both reads are private to the reader and share one transaction, outside the cache.
    userId
      ? asUser(
          userId,
          (_db, client) => Promise.all([
            trackTargetsOn(client, userId, [shared.bill.id]),
            lawWorkspaceOn(client, userId, cookieSlug),
          ]),
          { readOnly: true },
        )
      : [null, null] as const,
    billIsSimpleResolution(shared.bill.id),
    // The five trailing reads close their connection as soon as they settle, not when the slower
    // reads above and below them do.
    onOneConnection(trailing, [
      // The detailed summary and related bills (K-54): precomputed by the text worker.
      loadBillMachineText(shared.bill.id, trailing),
      // Similar bills in other legislatures, in the order they were introduced (K-58).
      loadPolicySpread(shared.bill.id, trailing),
      // OFM's fiscal notes (spec section 18, decision 0112).
      loadBillFiscal(shared.bill.id, trailing),
      // Who signed in at the bill's hearings: organizations and counts, never names (decision 0524).
      loadBillSignIns(shared.bill.id, trailing),
      // Connected bills: companions, earlier sessions, replacements, and top text matches (K-576).
      loadBillGraph(shared.bill.id, trailing),
    ]),
    // A signed-in reader's visit goes into their view history (K-159, decision 0155). A prefetch
    // is not a visit. It never throws.
    userId && !route.isPrefetch(await headers())
      ? runInBackground(() => recordPublicView(userId, shared.bill.id, cookieSlug))
      : Promise.resolve(),
  ]);
  const graphOverlay =
    userId && linksMine && activeWorkspace && graph && graph.edges.length > 0
      ? await billGraphOverlay(
          userId,
          activeWorkspace.slug,
          graph.nodes.map((n) => n.id),
        )
      : null;
  const data = { ...shared, members: readerMembers };
  const { bill, actions, stages, chambers, votes, sponsors, hearings, links, key, members, currentSessionIdentifier, lastRead } = data;
  // Every bill names the stored code sections its latest version changes: the U.S. Code for
  // Congress (K-574), the RCW for Washington, and any code stored later (K-593, decision 0621).
  const latestVersion = textData.versions[textData.versions.length - 1] ?? null;
  // Every hearing with this bill on its agenda (K-450): the ones ahead, soonest first, then the ones
  // that already happened, newest first. An older cache entry has no past list.
  const billHearings = [
    ...hearings.map((h) => ({ h, past: false })),
    ...(data.pastHearings ?? []).map((h) => ({ h, past: true })),
  ];
  const chamberName = new Map(chambers.map((c) => [c.id, c.name]));
  const source = [{ adapter: bill.adapter, asOf: bill.asOf }];
  const commentUrl = commentFormUrl(links, key, currentSessionIdentifier, bill.stage);
  // A final bill, one whose session has ended, or an adopted simple resolution takes no comments:
  // the panel is left out (owner decision, docs/decisions/0121-comment-link-once-final.md; K-603).
  const closed =
    isFinal(bill.stage) || key.sessionEnded || (simpleResolution && isAdoptedResolution(bill.stage));
  const pastSession = currentSessionIdentifier !== null && key.session !== currentSessionIdentifier;
  const signup = links.find((l) => l.kind === "testimony_signup");
  // The next time the bill is on any agenda feeds "Where it stands"; only a meeting where this
  // bill's own item is a public hearing feeds the testimony sidebar.
  const nextItem = nextAgendaItem(hearings, bill.id);
  const nextHearing = nextPublicHearing(hearings, bill.id);
  const close = nextHearing ? signInClose(nextHearing) : null;
  const signupUrl =
    nextHearing && signup
      ? fillLink(signup.urlPattern, { bill: key.baseNumber, session: key.session, hearing: nextHearing.sourceKey })
      : null;
  // Which of the reader's legislators sit on the hearing's committee (K-69): their newest seats.
  // A saved address in another state names no one on a state committee, so the line is left out.
  const withText = textData.versions.filter((v) => v.hasText);
  const newestText = newestWithText(textData.versions);
  // Load the most recent floor roll-call vote's seats so the bill page shows an inline chamber view.
  const latestRollCall = latestFloorRollCall(shared.votes.votes);
  // Five reads that need only what is already known, started together instead of one after another
  // (K-930, decision 0831): the code sections, the committee seats, the reader's legislators' casts
  // (the bill's data holds counts, not names, K-411), the section headings, and the vote's chamber.
  // All five are public reads, so they take turns on ONE connection (opened by the first that
  // misses its cache entry) instead of up to five at once; none needs the reader's own connection,
  // and the connection ends as soon as the five settle.
  const rest = publicConnection({ pipeline: true });
  const [codeChanges, seatRows, myCasts, sections, latestVoteData] = await onOneConnection(rest, [
    latestVersion ? loadBillStatutes(bill.id, latestVersion.id, rest) : [],
    nextHearing?.committeeId && !otherState && choice ? committeeSeats(members, nextHearing.committeeId, rest) : null,
    loadMemberCasts(bill.id, members.map((m) => m.personId), rest),
    newestText ? loadSections(bill.id, newestText.id, rest) : [],
    latestRollCall ? loadVotePage(latestRollCall.id, rest).catch(() => null) : null,
  ]);
  const seats: ReaderSeats = !nextHearing?.committeeId || otherState
    ? null
    : !choice
      ? { kind: "unknown" }
      : { kind: "known", seats: seatRows ?? [] };
  const myVotes = votes.votes
    .filter((v) => v.recordKind === "roll_call" && !v.committeeName)
    .map((v) => ({ vote: v, casts: myCasts.filter((c) => c.voteId === v.id) }))
    .filter((x) => x.casts.length > 0);
  const lastAction = actions[actions.length - 1];
  const here = `/bills/${bill.abbr}/${key.session}/${id}`;
  const citation = {
    jurisdiction: placeLabel({ abbr: bill.abbr, name: bill.jurisdictionName }),
    session: bill.sessionName,
    label: bill.identifier,
    title: bill.shortTitle ?? bill.title,
    versionLabel: latestVersion?.label ?? null,
    status: stageLabel(bill.stage, bill.abbr, soleChamber(chambers), simpleResolution),
    source: latestVersion?.url ?? null,
    url: `${siteUrl()}${here}`,
  };
  // No names: the button's props are printed in the page's HTML (K-919).
  const targets = tracks ? withoutNames(targetsForBill(tracks, bill.id)) : null;
  const textReads = withText.filter((v) => v.readAt).map((v) => ({ adapter: billTextAdapter(bill.abbr), asOf: v.readAt ?? null }));
  // What "Compare side by side" opens: the bill's companions, else its closest related bills.
  const companionIds = (graph?.edges ?? [])
    .filter((e) => e.kind === "companion" && (e.from === bill.id || e.to === bill.id))
    .map((e) => (e.from === bill.id ? e.to : e.from));
  const companions = (graph?.nodes ?? []).filter((n) => companionIds.includes(n.id));
  const compareWith = (
    companions.length > 0
      ? companions.map((n) => ({ id: n.id, identifier: n.identifier, abbr: n.abbr }))
      : machine.related.slice(0, COMPARE_RELATED).map((r) => ({ id: r.billId, identifier: r.identifier, abbr: r.abbr }))
  ).slice(0, MAX_BILLS - 1);
  // The newest version with a stored plain summary or summary length (decisions 0064 and 0072),
  // with every length stored for it; none, and the box is left out.
  const summary = summaryChoices(textData.versions, textData.summaries, machine.lengths);
  const askedLength = typeof query.summary === "string" ? query.summary : null;
  // The Ask AI panel's version (K-701, decision 0682): the summary's, else the newest with text,
  // else the newest. From the versions already read; the panel reads its own data in the browser.
  const askVersion = summary?.version ?? withText[withText.length - 1] ?? latestVersion;
  const askEarlier = askVersion ? previousWithText(textData.versions, askVersion) : null;
  const sponsorItem = (s: (typeof sponsors)[number], i: number) => (
    <li key={`${s.personId ?? s.name}-${i}`}>
      <PersonName id={s.personId} name={s.name} party={s.party} district={s.district} />
      {sponsorRole(s.kind) ? <span className="note">, {sponsorRole(s.kind)}</span> : null}
    </li>
  );
  const votePanel = (v: (typeof votes.votes)[number]) => (
    <VotePanel
      key={v.id}
      vote={v}
      casts={votes.counts.filter((c) => c.voteId === v.id)}
      chamberHref={v.recordKind === "roll_call" ? `/votes/${v.id}#seats` : undefined}
      rollHref={v.recordKind === "roll_call" ? `/votes/${v.id}#roll-call` : `/votes/${v.id}`}
      chamberChart={
        latestRollCall && v.id === latestRollCall.id && latestVoteData && latestVoteData.seats.length > 0 ? (
          <SeatChart
            seats={latestVoteData.seats}
            mode="party_vote"
            label={`${latestVoteData.head.chamberName} seats`}
          />
        ) : undefined
      }
      timeZone={bill.timeZone}
    />
  );
  // The lede under the title (K-379): the board's first sentence, "Introduced <day> by <sponsor>.",
  // from the bill's own introduced day and first prime sponsor; left out when either is missing.
  const prime = primarySponsor(sponsors);
  const lede =
    bill.introducedOn && prime ? (
      <p className="lede bill-lede">
        Introduced {longDate(bill.introducedOn)} by{" "}
        <PersonName id={prime.personId} name={prime.name} party={prime.party} district={prime.district} />.
      </p>
    ) : null;
  const final = isFinal(bill.stage) && bill.stage !== "enacted";
  // A stored description that is only an enacting clause or a section list is cleaned, and one
  // that repeats the title is left out (findings #10 and W14).
  const description = cleanDescription(bill.description, bill.shortTitle ?? bill.title);
  // A bill that can no longer move says so in place of the weigh-in actions (finding #9).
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
  // The sections on this page, in reading order, for the jump links under the stage track (K-967).
  // Only the ids already on the page are used; a section that is absent gets no link.
  const sectionLinks: { href: string; label: string }[] = [
    ...(bill.description && !description ? [] : [{ href: "#does-h", label: "What it does" }]),
    ...(codeChanges.length > 0 ? [{ href: "#code-changes", label: "Code sections" }] : []),
    ...(summary ? [{ href: "#summary", label: "Plain-English summary" }] : []),
    ...(askVersion ? [{ href: "#ask-ai", label: "Ask AI" }] : []),
    { href: "#stands-h", label: "Where it stands" },
    ...(machine.detail ? [{ href: "#detailed-summary", label: "Detailed summary" }] : []),
    ...(spread.length > 0 ? [{ href: "#spread", label: "Where this policy spread" }] : []),
    { href: "#my-votes", label: "How your legislators voted" },
    { href: "#votes", label: "Votes" },
    ...(graph && graph.edges.length > 0 ? [{ href: "#connections", label: "Connections" }] : []),
    { href: "#history-h", label: "History" },
    ...(billHearings.length > 0 ? [{ href: "#hearings", label: "Hearings" }] : []),
    { href: "#text", label: "Bill text" },
    ...(simpleResolution
      ? []
      : [
          { href: "#fiscal", label: "Fiscal note" },
          { href: "#who-signed-in", label: "Who signed in" },
        ]),
    ...(bill.lobbyNamed || bill.abbr === "wa" || bill.abbr === "us" ? [{ href: "#lobbying", label: "Lobbying" }] : []),
  ];
  const jumpLinks = sectionLinks.map((s) => (
    <a key={s.href} href={s.href}>
      {s.label}
    </a>
  ));
  const closure =
    simpleResolution && isAdoptedResolution(bill.stage)
      ? adoptedResolutionNotice(adoptedOn)
      : closedBillNotice(bill.stage, closedOn, sessionLawCitation(actions));
  return (
    <PageShell
      subjectId={bill.id}
      crumbs={
        <>
          <Link href="/">Kestrel</Link> / <Link href={`/dashboards/${bill.abbr}`}>{legislatureName({ abbr: bill.abbr, name: bill.jurisdictionName })}</Link> /{" "}
          <Link href={`/bills?state=${bill.abbr}`}>Bills</Link> / {bill.identifier}
        </>
      }
      eyebrow={[<span key="no" className="bill-no"><VersionLabel label={bill.identifier} /></span>, bill.sessionName]}
      title={<span className="bill-title-clamp">{bill.shortTitle ?? bill.title}</span>}
      meta={subtitle(bill)}
      below={lede}
      actions={
        <>
          <TrackButton billId={bill.id} identifier={bill.identifier} back={here} workspaces={targets} />
          <CopyCitationButton citation={citation} />
          <ShareButton
            target={{
              type: "bill",
              id: bill.id,
              url: here,
              title: bill.shortTitle ?? bill.title,
              identifier: bill.identifier,
              jurisdiction: placeLabel({ abbr: bill.abbr, name: bill.jurisdictionName }),
            }}
          />
          <LocalShortlist
            signedIn={userId !== null}
            bill={{ billId: bill.id, identifier: bill.identifier, title: bill.shortTitle ?? bill.title, href: here }}
          />
        </>
      }
    >
      <div className="bill-area bill-page">
        <div data-track-upgrade-slot="" />
        <StageTrack
          stage={bill.stage}
          lastLive={bill.lastLive}
          abbr={bill.abbr}
          sole={soleChamber(chambers)}
          introducedOn={bill.introducedOn}
          changes={stages}
          simpleResolution={simpleResolution}
        />
        {/* An open row on wide screens and a disclosure on phones; CSS shows one of the two, so
            neither needs a script or ::details-content (decision 0525). */}
        <nav className="jump-links bill-jump-row" aria-label="Sections on this page">
          {jumpLinks}
        </nav>
        <details className="bill-jump-fold">
          <summary>Sections on this page</summary>
          <nav className="jump-links bill-jump" aria-label="Sections on this page">
            {jumpLinks}
          </nav>
        </details>

        <div className="bands">
        <div className="aside-layout bill-cols">
          <div>
            {bill.description && !description ? null : (
              <section className="section" aria-labelledby="does-h">
                <div className="section-head">
                  <h2 id="does-h">What it does</h2>
                  <SourceLine sources={source} timeZone={bill.timeZone} />
                </div>
                <div className="box pad">
                  {/* With no stored description, the full official title stands in for it (K-603). */}
                  {description ? (
                    <DescriptionText description={description} />
                  ) : (
                    <DescriptionText description={{ text: bill.title, amend: null }} />
                  )}
                </div>
              </section>
            )}

            <BillCodeChanges abbr={bill.abbr} changes={codeChanges} sources={source} timeZone={bill.timeZone} />

            {summary ? (
              <section className="section" id="summary">
                <h2>Plain-English summary</h2>
                <SummaryLengthsBox
                  version={summary.version}
                  choices={summary.choices}
                  asked={askedLength}
                  href={here}
                  timeZone={bill.timeZone}
                />
              </section>
            ) : null}

            {askVersion ? (
              <AskAiSection
                subject={{
                  kind: "bill_version",
                  version: askVersion,
                  compare: askEarlier ? { version: askVersion, earlier: askEarlier } : null,
                  textSource: sourceName(billTextAdapter(bill.abbr)),
                  votesHref: "#votes",
                }}
                timeZone={bill.timeZone}
              />
            ) : null}

            <section className="section" aria-labelledby="stands-h">
              <div className="section-head">
                <h2 id="stands-h">Where it stands</h2>
                <SourceLine sources={source} timeZone={bill.timeZone} />
              </div>
              <div className="box pad box-stack">
                {/* The track above names every stage the bill reached; a vetoed or dead bill's end
                    is named here, by the stage bar, since the track has no step for it. */}
                {final ? (
                  <p className="m-0">
                    <StageBar stage={bill.stage} lastLive={bill.lastLive} abbr={bill.abbr} simpleResolution={simpleResolution} />
                  </p>
                ) : null}
                {lastAction || nextItem ? (
                  <p className="m-0">
                    {lastAction ? `The last action was on ${formatDate(lastAction.actedOn)}: ${sentenceEnd(lastAction.description)}` : ""}
                    {lastAction && nextItem ? " " : ""}
                    {nextItem
                      ? `Next: ${agendaKindPhrase(nextItem.kind)} on ${formatDate(nextItem.hearing.day, { weekday: true })} at ${nextItem.hearing.time}${nextItem.hearing.committeeName ? `, ${nextItem.hearing.committeeName}` : ""}.`
                      : ""}
                  </p>
                ) : !final ? (
                  <p className="m-0">
                    <StageBar stage={bill.stage} lastLive={bill.lastLive} abbr={bill.abbr} simpleResolution={simpleResolution} />
                  </p>
                ) : null}
                {/* The stage in plain words, on the page itself so touch and screen readers get it (K-919). */}
                <p className="note m-0">
                  {stageLabel(bill.stage, bill.abbr, soleChamber(chambers), simpleResolution)}:{" "}
                  {stageMeaning(bill.stage, bill.abbr, soleChamber(chambers), simpleResolution)}
                </p>
              </div>
            </section>

            {machine.detail ? (
              <section className="section" id="detailed-summary">
                <h2>Detailed summary</h2>
                <DetailedSummaryBox summary={machine.detail} timeZone={bill.timeZone} />
              </section>
            ) : null}

            {spread.length > 0 ? (
              <section className="section" id="spread">
                <h2>Where this policy spread</h2>
                <PolicySpread billId={bill.id} spread={spread} timeZone={bill.timeZone} />
              </section>
            ) : null}

            <section className="section" id="my-votes">
              <div className="section-head">
                <h2 id="my-votes-h">How your legislators voted</h2>
                {choice && !otherState ? (
                  <SourceLine sources={myVotes.length > 0 ? myVotes.map((x) => x.vote) : []} fallback={lastRead} timeZone={bill.timeZone} />
                ) : null}
              </div>
              {!choice ? (
                <div className="box pad">
                  <AddressForm back={`${here}#my-votes`} state={bill.abbr === "us" ? undefined : bill.abbr.toLowerCase()} />
                </div>
              ) : otherState ? (
                <p className="empty">
                  Your saved address is in {addressPlace?.name ?? otherState.toUpperCase()}, so your legislators do not
                  vote on this {bill.jurisdictionName} bill. <Link href="/reps">Change your address or see your legislators</Link>.
                </p>
              ) : myVotes.length === 0 ? (
                <p className="empty">
                  None of your legislators has a recorded floor vote on this bill yet. <Link href="/reps">See your legislators</Link>.
                </p>
              ) : (
                <div className="box scroll-x">
                  <table className="t">
                    <thead>
                      <tr>
                        <th>Vote</th>
                        {members.filter((m) => myVotes.some((x) => x.casts.some((c) => c.personId === m.personId))).map((m) => (
                          <th key={m.personId}>
                            <PersonName id={m.personId} name={m.name} party={m.party} district={suffixDistrict(m)} />
                          </th>
                        ))}
                      </tr>
                    </thead>
                    <tbody>
                      {myVotes.map(({ vote, casts }) => (
                        <tr key={vote.id}>
                          <td>
                            <Link href={`/votes/${vote.id}`}>{vote.motion}</Link>
                            <div className="note">
                              {vote.chamberName} floor, {formatDate(vote.votedOn)}
                            </div>
                          </td>
                          {members.filter((m) => myVotes.some((x) => x.casts.some((c) => c.personId === m.personId))).map((m) => {
                            const c = casts.find((x) => x.personId === m.personId);
                            return (
                              <td key={m.personId}>
                                {c ? (
                                  <VoteMark position={c.position} />
                                ) : (
                                  <span className="note">{m.chamberId !== vote.chamberId ? "Different chamber" : "Not on this roll call"}</span>
                                )}
                              </td>
                            );
                          })}
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </section>
          </div>

          <aside className="aside cards" aria-label="Sponsors and related bills">
            {/* Sponsors and related bills beside the top of the page, the way in beside the history (owner, K-617). */}
            <div className="box pad">
              <h3>Sponsors</h3>
              {sponsors.length === 0 ? (
                <p className="note m-0">No sponsors are recorded.</p>
              ) : (
                <>
                  <ul>{sponsors.slice(0, SPONSORS_SHOWN).map(sponsorItem)}</ul>
                  {sponsors.length > SPONSORS_SHOWN ? (
                    <More label={`Show all ${formatCount(sponsors.length)} sponsors`}>
                      <ul>{sponsors.slice(SPONSORS_SHOWN).map(sponsorItem)}</ul>
                    </More>
                  ) : null}
                </>
              )}
              <SourceLine sources={source} timeZone={bill.timeZone} />
            </div>

            <RelatedBillsBox related={machine.related} title={bill.shortTitle ?? bill.title} jurisdictionName={bill.jurisdictionName} timeZone={bill.timeZone} />
            {compareWith.length > 0 ? (
              <p className="m-0">
                <Link className="btn small" href={compareHref([bill.id, ...compareWith.map((b) => b.id)])} prefetch={false}>
                  Compare side by side
                </Link>
                <span className="note block mt-2">
                  With {compareWith.map((b) => (b.abbr === bill.abbr ? b.identifier : `${b.abbr.toUpperCase()} ${b.identifier}`)).join(", ")}.
                </span>
              </p>
            ) : null}
          </aside>
        </div>

        {/* Votes sit on a white band across the page, as the board draws them. */}
        <section className="section" id="votes" aria-labelledby="votes-h">
          <div className="section-head">
            <h2 id="votes-h">Votes</h2>
            {votes.votes.length > 0 ? <span className="note head-count">{plural(votes.votes.length, "recorded vote")}</span> : null}
            <SourceLine sources={votes.votes} fallback={lastRead} timeZone={bill.timeZone} />
          </div>
          {votes.votes.length === 0 ? (
            <p className="empty">No votes on this bill yet.</p>
          ) : (
            <>
              {votes.votes.slice(0, VOTES_SHOWN).map(votePanel)}
              {votes.votes.length > VOTES_SHOWN ? (
                <More label={`Show all ${formatCount(votes.votes.length)} votes`}>
                  {votes.votes.slice(VOTES_SHOWN).map(votePanel)}
                </More>
              ) : null}
            </>
          )}
        </section>

        <BillConnections
          graph={graph}
          billPath={here}
          view={linksView}
          mine={linksMine}
          // The toggle prints this name, and a public page never prints a workspace's own (K-919).
          workspace={activeWorkspace ? { slug: activeWorkspace.slug, name: "Your workspace" } : null}
          overlay={graphOverlay}
          billSource={{ adapter: bill.adapter, asOf: bill.asOf }}
          fallbackRead={lastRead}
          timeZone={bill.timeZone}
          expected={bill.lobbyRulesCounts ? { ...bill.lobbyRulesCounts, states: statesPositions(bill.abbr) } : null}
          lobbyingOnPage={Boolean(bill.lobbyNamed || bill.abbr === "wa" || bill.abbr === "us")}
          signedOnPage={!simpleResolution}
        />

        <div className="aside-layout bill-cols">
          <div>
            <section className="section" aria-labelledby="history-h">
              <div className="section-head">
                <h2 id="history-h">History</h2>
                {actions.length > 0 ? <span className="note head-count">{plural(actions.length, "action")}</span> : null}
                <SourceLine sources={source} timeZone={bill.timeZone} />
              </div>
              {actions.length === 0 ? (
                <p className="empty">No actions are recorded yet.</p>
              ) : (
                <HistoryLog actions={actions} originChamberId={bill.originChamberId} abbr={bill.abbr} chamberName={chamberName} />
              )}
            </section>

            {billHearings.length > 0 ? (
              <section className="section" id="hearings" aria-labelledby="hearings-h">
                <div className="section-head">
                  <h2 id="hearings-h">Hearings</h2>
                  <span className="note head-count">{plural(billHearings.length, "hearing")}</span>
                  <SourceLine sources={billHearings.map((x) => x.h)} timeZone={bill.timeZone} />
                </div>
                {nextItem ? (
                  <HearingDetails
                    hearing={nextItem.hearing}
                    billIdentifier={bill.identifier}
                    signupUrl={
                      nextItem.kind === "public_hearing" && signup && nextHearing?.id === nextItem.hearing.id ? signupUrl : null
                    }
                    hasSignupLink={Boolean(signup)}
                    timeZone={bill.timeZone}
                  />
                ) : null}
                <BillHearingTable rows={billHearings.slice(0, HEARINGS_SHOWN)} billId={bill.id} />
                {billHearings.length > HEARINGS_SHOWN ? (
                  <More label={`Show all ${formatCount(billHearings.length)} hearings`}>
                    <BillHearingTable rows={billHearings.slice(HEARINGS_SHOWN)} billId={bill.id} />
                  </More>
                ) : null}
              </section>
            ) : null}

          </div>

          <aside className="aside cards" aria-label="Weigh in">
            <WeighIn
              billIdentifier={bill.identifier}
              stateName={bill.jurisdictionName}
              hearing={nextHearing}
              close={close}
              signupUrl={signupUrl}
              hasSignupLink={Boolean(signup)}
              commentUrl={closed ? null : commentUrl}
              seats={seats}
              timeZone={bill.timeZone}
              fallback={lastRead}
              embedSnippet={embedSnippet(`${siteUrl()}/embed${here}`, `${siteUrl()}${here}`, bill.identifier, bill.jurisdictionName)}
              closedNotice={closure}
            />

            {closed ? null : (
              <div className="box pad">
                <h3>Have your say</h3>
                {commentUrl ? (
                  <p className="m-0">
                    <a className="btn primary" href={commentUrl} rel="noopener">
                      Open official comment form
                    </a>
                    <span className="note block mt-2">
                      Opens {legislatureNoun(bill.abbr)}&apos;s own comment form for {bill.identifier}.
                    </span>
                  </p>
                ) : pastSession ? (
                  <p className="note m-0">
                    This bill is from the {key.session} session. {capitalizeFirst(legislatureNoun(bill.abbr))} takes comments only on bills of the current session.
                  </p>
                ) : (
                  <p className="note m-0">We have no official comment form on file for {bill.jurisdictionName} yet.</p>
                )}
              </div>
            )}
          </aside>
        </div>

        <section className="section band-main" id="text" aria-labelledby="text-h">
          <div className="section-head">
            <h2 id="text-h">Bill text</h2>
            {textData.versions.length > 0 ? <span className="note head-count">{plural(textData.versions.length, "version")}</span> : null}
            {/* The list of versions comes with the bill; the text itself from each version's own fetch. */}
            <SourceLine sources={[...source, ...textReads]} timeZone={bill.timeZone} />
          </div>
          {textData.versions.length === 0 ? (
            <p className="empty">No text versions are published yet.</p>
          ) : (
            <div className="box scroll-x">
              <table className="t versions">
                <thead>
                  <tr>
                    <th>Version</th>
                    <th>Date</th>
                    <th>Text</th>
                  </tr>
                </thead>
                <tbody>
                  {[...textData.versions].reverse().map((v) => (
                    <tr key={v.id}>
                      <td>
                        {/* A version with no text yet opens too: the text page fetches it (decision 0221). */}
                        <Link href={`${here}/text?version=${v.id}#text`}><VersionLabel label={v.label} /></Link>
                      </td>
                      <td className="nowrap">{v.versionDate ? formatDate(v.versionDate) : ""}</td>
                      <td>
                        {/* Only an http or https address is linked (decision 0392). */}
                        <OutLink href={v.url}>Official text</OutLink>
                        {v.pageCount ? <span className="note">, {plural(v.pageCount, "page")}</span> : null}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
          {textData.versions.length > 0 ? (
            <p className="row-actions">
              <Link className="btn primary" href={`${here}/text#text`}>
                Read the full text
              </Link>
              {withText.length > 1 ? (
                <Link className="btn" href={`${here}/text#diff`}>
                  What changed between versions
                </Link>
              ) : null}
            </p>
          ) : null}
          {/* Each section's own address on this page, #sec-<n>, the same number the text page uses. */}
          {newestText && sections.length > 0 ? (
            <More label={`Sections of ${newestText.label} (${formatCount(sections.length)})`}>
              <ul className="plain-list">
                {sections.map((s) => (
                  <li key={s.ordinal} id={`sec-${s.ordinal}`}>
                    <Link href={`${here}/text?version=${newestText.id}#sec-${s.ordinal}`} prefetch={false}>
                      {s.heading.trim() || `Section ${s.ordinal}`}
                    </Link>
                  </li>
                ))}
              </ul>
            </More>
          ) : null}
        </section>

        {/* A simple resolution gets no fiscal note and no testimony sign-in panels (K-603). */}
        {simpleResolution ? null : (
          <section className="section band-main" id="fiscal">
            <h2>Fiscal note</h2>
            <FiscalNotes
              packages={fiscal.packages}
              timeZone={bill.timeZone}
              empty={fiscalEmpty(bill.abbr, bill.jurisdictionName, fiscal.read)}
              fallback={fiscal.read}
            />
          </section>
        )}

        {simpleResolution ? null : (
          <WhoSignedIn
            className="section band-main"
            hearings={signIns.hearings}
            timeZone={bill.timeZone}
            empty={testimonyEmpty(bill.abbr, bill.jurisdictionName, signIns.read)}
            read={signIns.read}
          />
        )}

        {/* Asked for after the page loads, so the first visit waits on no extra lookup (K-939). */}
        <BillLobbying billId={bill.id} abbr={bill.abbr} named={bill.lobbyNamed} className="section band-main" />

        {/* Last, and only once rulemakings are found, so nothing above it moves (K-941). */}
        <RulesForBill billId={bill.id} className="section band-main" expected={bill.lobbyRulesCounts?.rules ?? 0} />
        </div>
      </div>
    </PageShell>
  );
});

/**
 * A bill's hearings (K-450): the day, linked to the hearing on the hearings page; the committee,
 * linked to its page; what the agenda did with this bill; and the stored status, never a guessed one.
 */
function BillHearingTable({ rows, billId }: { rows: { h: HearingRow; past: boolean }[]; billId: string }) {
  const statusOf = (h: HearingRow, past: boolean) => statusNote(h.status) ?? (past ? null : "Scheduled");
  const hasStatus = rows.some(({ h, past }) => statusOf(h, past));
  return (
    <div className="box scroll-x">
      <table className="t bill-hearings stack">
        <thead>
          <tr>
            <th>Date</th>
            <th>Committee</th>
            <th>Type</th>
            {hasStatus ? <th>Status</th> : null}
          </tr>
        </thead>
        <tbody>
          {rows.map(({ h, past }) => {
            const kinds = [...new Set(h.items.filter((i) => i.billId === billId).map((i) => AGENDA_KIND_WORDS[i.kind] ?? i.kind))];
            const status = statusOf(h, past);
            return (
              <tr key={h.id}>
                <td className="nowrap">
                  <Link href={hearingHref(h, past)} prefetch={false}>
                    {formatDate(h.day)}
                  </Link>
                  {h.time ? <>{" "}<span className="when">{h.time}</span></> : null}
                </td>
                <td data-label="Committee">
                  {h.committeeId ? (
                    <Link href={`/committees/${h.committeeId}`} prefetch={false}>
                      {h.committeeName ?? "Floor session"}
                    </Link>
                  ) : (
                    (h.committeeName ?? "Floor session")
                  )}
                  {h.chamberName ? <div className="note">{h.chamberName}</div> : null}
                </td>
                <td data-label="Type">{kinds.join(", ")}</td>
                {hasStatus ? (
                  <td data-label="Status">
                    {status ? <span className={h.status === "cancelled" ? "result-bad" : undefined}>{status}</span> : null}
                  </td>
                ) : null}
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

/** The reader's legislators with a seat on one committee, officers first. */
async function committeeSeats(members: Member[], committeeId: string, on: PublicConnection): Promise<CommitteeSeat[]> {
  if (members.length === 0) return [];
  const byPerson = await on.use((client) => committeesFor(client, members.map((m) => m.personId)));
  return seatsOn(members, byPerson, committeeId);
}

/** The official title under the short one, unless the two say the same thing. */
function subtitle(bill: { title: string; shortTitle: string | null }): string | null {
  if (!bill.shortTitle) return null;
  const same = (s: string) => s.replace(/\s+/g, " ").replace(/[.\s]+$/, "").trim().toLowerCase();
  return same(bill.shortTitle) === same(bill.title) ? null : bill.title;
}

/** An action's description as a sentence's end: a period added when it has no closing mark. */
function sentenceEnd(description: string): string {
  const text = description.trim();
  return /[.!?]$/.test(text) ? text : `${text}.`;
}

/** A day with the month spelled out, as the lede writes it: "March 25, 2025". */
function longDate(day: string): string {
  const [y, m, d] = day.slice(0, 10).split("-").map(Number);
  return new Date(Date.UTC(y!, m! - 1, d!)).toLocaleDateString("en-US", { timeZone: "UTC", month: "long", day: "numeric", year: "numeric" });
}
