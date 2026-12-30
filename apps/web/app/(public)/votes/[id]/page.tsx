// The public vote page (design spec section 5, K-40): did it pass and by how much, how each
// party voted, where the ayes and nays sit in the chamber, who broke from their party, who
// changed sides on the bill, the full roll call, and other votes on the bill. It reads no cookie,
// so the page comes from the shared cache (decision 0035), keyed by the vote; the seat view, color,
// highlighted committee, filter, and search only change what is drawn, and with scripts on they
// redraw in the browser from the same rows (VoteViews, K-326, decision 0399).
import Link from "next/link";
import type { Metadata } from "next";
import { notFound, permanentRedirect } from "next/navigation";
import * as route from "@/lib/route";
import { loadVotePage, loadVoteReplacement } from "@/lib/data/pageLoads";
import type { Cast } from "@/lib/data/bills";
import { one } from "@/lib/page";
import { tilesUrl } from "@/lib/map/tiles";
import { PageShell } from "@/components/PageShell";
import { resultWord, VotePanel, where } from "@/components/VotePanel";
import { amendmentTitle, BrokeWithParty, ChangedSidesTable, OtherVotes, parseVoteQuery } from "@/components/VoteDetail";
import { VoteViews } from "@/components/VoteViews";
import { More } from "@/components/More";
import { VoteMark } from "@/components/Votes";
import { AskAiSection } from "@/lib/workspace-slots/server";
import { CopyCitationButton } from "@/components/CopyCitationButton";
import { ShareButton } from "@/lib/workspace-slots/client";
import { newestAsOf } from "@/lib/workspace-slots/server";
import { placeLabel } from "@/lib/congress";
import { siteUrl } from "@/lib/site";
import { formatCount } from "@/lib/format";
import { partyTable, isReport, tally } from "@/lib/votes";
import { voteCitationStatus, voteSocialMetadata } from "@/lib/publicMetadata";

export const dynamic = "force-dynamic";

type Search = Record<string, string | string[] | undefined>;

export async function generateMetadata({ params }: { params: Promise<{ id: string }> }): Promise<Metadata> {
  const data = await loadVotePage((await params).id);
  if (!data) return { title: "Vote not found" };
  const { vote, head, seats } = data;
  const amended = amendmentTitle(vote.motion, vote.billIdentifier, head.memberTitle, head.motionKind);
  const casts = seats.map((s) => ({ position: s.position ?? "", party: s.party }));
  const result = resultWord(head)?.word ?? null;
  const report = isReport(head, casts);
  const counts = head.recordKind === "roll_call" && !report ? tally(head, casts) : null;
  const parties = partyTable(casts)
    .filter((p) => p.key !== "none" && p.aye + p.nay > 0)
    .map((p) => ({ name: p.name, aye: p.aye, nay: p.nay }));
  const label = vote.billIdentifier ?? amended ?? vote.motion;
  const social = voteSocialMetadata({
    label,
    motion: amended ?? vote.motion,
    result,
    tally: counts ? { aye: counts.aye, nay: counts.nay } : null,
    parties: head.recordKind === "roll_call" && !report ? parties : [],
    jurisdiction: placeLabel({ abbr: vote.abbr }),
    session: vote.sessionName,
    url: `${siteUrl()}/votes/${head.id}`,
  });
  return {
    title: amended ?? (vote.billIdentifier ? `${vote.billIdentifier}, ${vote.motion}` : vote.motion),
    description: social.description,
    openGraph: social.openGraph,
    twitter: social.twitter,
    alternates: social.alternates,
  };
}

export default route.public(async function VotePage({
  params,
  searchParams,
}: {
  params: Promise<{ id: string }>;
  searchParams: Promise<Search>;
}) {
  const { id } = await params;
  const sp = await searchParams;
  const data = await loadVotePage(id);
  if (!data) {
    // A retired copy of the roll call: send its link to the row that replaced it.
    const replacement = await loadVoteReplacement(id);
    if (replacement) permanentRedirect(`/votes/${replacement}`);
    notFound();
  }
  const { vote, head, seats, tiles, shapeMap, split, changed, others, committees, memberships } = data;
  const result = resultWord(head);
  // The server's view of the address: the no-script page, and the first frame with scripts.
  const initial = parseVoteQuery((k) => one(sp[k]) ?? null, committees);
  // The bill leads the page; the motion is its lede (finding #13). An amendment leads with the
  // amendment the clerk's code names (K-602), and a vote with no bill keeps the motion as the title.
  const amended = amendmentTitle(head.motion, vote.billIdentifier, head.memberTitle, head.motionKind);
  const title = amended ? (
    amended
  ) : vote.billIdentifier ? (
    <>
      <span className="bill-no">{vote.billIdentifier}</span>
      {vote.billTitle ? `, ${vote.billTitle}` : ""}
    </>
  ) : (
    head.motion
  );
  // The result box reads the same casts as the seats below.
  const casts: Cast[] = seats.map((s) => ({
    voteId: head.id,
    personId: s.personId,
    name: s.name,
    position: s.position ?? "",
    party: s.party,
    district: s.district,
  }));
  const report = isReport(head, casts);
  const counts = tally(head, casts);
  const citation = {
    jurisdiction: placeLabel({ abbr: vote.abbr }),
    session: vote.sessionName,
    label: vote.billIdentifier ?? amended ?? head.motion,
    title: vote.billIdentifier ? (vote.billTitle ?? amended ?? head.motion) : null,
    versionLabel: null,
    status: voteCitationStatus({
      recordKind: head.recordKind,
      result: result?.word ?? null,
      tally: { aye: counts.aye, nay: counts.nay },
      report,
    }),
    source: null,
    url: `${siteUrl()}/votes/${head.id}`,
  };
  // Each member once: two seats held by one person in turn share a personId.
  const linkable = seats.filter((s, i) => s.personId && seats.findIndex((x) => x.personId === s.personId) === i);
  // The panel's as-of is the vote's own; it reads nothing new (K-727).
  const voteAsOf = newestAsOf(head.asOf);
  const askAi = <AskAiSection className="section" subject={{ kind: "vote", id: head.id, asOf: voteAsOf }} timeZone={head.timeZone} />;

  return (
    <PageShell
      subjectId={head.id}
      actions={
        <>
          <CopyCitationButton citation={citation} />
          <ShareButton
            target={{
              type: "vote",
              id: head.id,
              url: `/votes/${head.id}`,
              title: citation.title ?? citation.label,
              identifier: vote.billIdentifier ?? null,
              jurisdiction: placeLabel({ abbr: vote.abbr }),
              subtitle: citation.status,
            }}
          />
        </>
      }
      crumbs={
        <>
          <Link href="/">Kestrel</Link> / <Link href={`/votes?state=${vote.abbr}`}>Votes</Link> / {vote.sessionName}
          {vote.billIdentifier && vote.billPath ? (
            <>
              {" / "}
              <Link href={vote.billPath}>{vote.billIdentifier}</Link>
            </>
          ) : null}
        </>
      }
      eyebrow={[
        result ? <span key="result" className={result.cls}>{result.word}</span> : null,
        where(head),
      ]}
      title={title}
      below={vote.billIdentifier ? <p className="lede">{head.motion}</p> : undefined}
    >
      {/* The vote page's bands (K-381, the Vote board; K-609): the result first, then every seat, the
          members who broke or changed sides, the roll call, and other votes, alternating paper and
          white by position. */}
      <div className="vote-page bands">
        {head.recordKind !== "roll_call" ? (
          // A voice vote says only that no names were recorded, and a committee report shows its
          // signatures, never ayes and nays (rule 9).
          <>
            <section className="vote-result">
              <VotePanel vote={head} casts={casts} timeZone={head.timeZone} />
              {askAi}
            </section>
          </>
        ) : (
          <>
            <section className="vote-result" aria-labelledby="result-h">
              <h2 id="result-h" className="sr-only">
                Result
              </h2>
              <VotePanel vote={head} casts={casts} bare timeZone={head.timeZone} />
              {askAi}
            </section>
            <VoteViews
              head={head}
              seats={seats}
              tiles={tiles}
              shapeMap={shapeMap}
              split={split}
              committees={committees}
              memberships={memberships}
              initial={initial}
              tilesBase={tilesUrl()}
              between={
                <>
                  <BrokeWithParty seats={seats} />
                  <ChangedSidesTable changed={changed} />
                </>
              }
            />
            {/* One member's own address on this vote, #member-<id> (K-919). The roll call's rows are
                filtered in the browser and carry no ids, so the links have their own folded list,
                drawn on the server: an address keeps working whatever the filter shows. A browser
                opens the fold itself when an address names a member inside it. */}
            {linkable.length > 0 ? (
              <section className="section" aria-label="Link to one member&rsquo;s vote">
                <More label={`Link to one member’s vote (${formatCount(linkable.length)})`}>
                  <ul className="plain-list">
                    {linkable.map((s) => (
                      <li key={s.personId} id={`member-${s.personId}`}>
                        <a href={`#member-${s.personId}`}>{s.fullName || s.name}</a>{" "}
                        {s.position ? <VoteMark position={s.position} /> : <span className="note">No vote recorded</span>}
                      </li>
                    ))}
                  </ul>
                </More>
              </section>
            ) : null}
          </>
        )}
        <OtherVotes others={others} />
      </div>
    </PageShell>
  );
});
