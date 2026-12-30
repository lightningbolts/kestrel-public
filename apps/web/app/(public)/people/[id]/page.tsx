// Representative profile (spec section 8; shared page in section 17): header with photo, party,
// district, term, and contact links; bills sponsored with stages, the voting record (decision
// 0039), committee roles; and the scores from ml.legislator_scores when the model has run.
import type { Metadata } from "next";
import type { ClientBase } from "pg";
import Link from "next/link";
import { notFound, permanentRedirect } from "next/navigation";
import * as route from "@/lib/route";
import { personTag, sharedRead } from "@/lib/cache";
import { BILLS_PER_PAGE, loadPerson, loadPersonSurvivor } from "@/lib/data/pageLoads";
import { phoneOf, roleWord, websiteOf } from "@/components/MemberCard";
import { PageShell } from "@/components/PageShell";
import { Pager } from "@/components/Pager";
import { SourceLine } from "@/components/SourceLine";
import { StageBar } from "@/components/StageBar";
import { VoteRecord } from "@/components/VoteRecord";
import { districtLabel, yearsSince } from "@/lib/data/people";
import { partySuffix } from "@/lib/party";
import { siteUrl } from "@/lib/site";
import { personSocialMetadata } from "@/lib/publicMetadata";
import { rangeSummary, rowNumber, uuidCursor, withQuery } from "@/lib/paging";
import { one } from "@/lib/page";
import { withPublic } from "@/lib/data/public";
import { parseVoteRecord, SCORE_FILTERS, voteRecord, type VoteFilter, type VoteRecordQuery } from "@/lib/data/voteRecord";
import { partyKey } from "@/lib/party";
import { safeExternalUrl } from "@/lib/url";
import { OutLink } from "@/components/OutLink";
import { formatDate, formatShare, formerTitle } from "@/lib/format";
import type { Stage } from "@/lib/stages";
import { FollowButton } from "@/lib/workspace-slots/client";
import { ShareButton } from "@/lib/workspace-slots/client";
import { currentUserId } from "@/lib/workspace-slots/server";
import { followTargets, honorific, targetsForPerson } from "@/lib/workspace-slots/server";
import { isCongress, placeLabel } from "@/lib/congress";
import { AskAiSection } from "@/lib/workspace-slots/server";
import { personPanelAsOf } from "@/lib/workspace-slots/server";
import { CopyButton } from "@/components/Toast";

export const dynamic = "force-dynamic";

function pct(v: number | null): string {
  return v === null ? "Not available" : formatShare(v);
}

// The voting record without search words is the same for every reader, so it is shared. A search
// reads the database directly, as /bills does: its words rarely repeat (decision 0037).
function loadVotes(id: string, q: VoteRecordQuery) {
  const read = (client: ClientBase) => voteRecord(client, id, q);
  return q.q
    ? withPublic(read)
    : sharedRead(["person-votes", id, q.session, q.filter, q.before], read, { tags: [personTag(id)] });
}

export async function generateMetadata({
  params,
  searchParams,
}: {
  params: Promise<{ id: string }>;
  searchParams: Promise<Record<string, string | string[] | undefined>>;
}): Promise<Metadata> {
  const { id } = await params;
  const data = /^[0-9a-f-]{36}$/i.test(id) ? await loadPerson(id, uuidCursor((await searchParams).billsAfter)) : null;
  if (!data) return { title: "Legislator not found" };
  const m = data.m;
  // A former member's name carries "(Deceased)" from the source; the title never does (finding F15).
  const heading = m.name.replace(/\s*\((?:Deceased|Died)\)\s*$/i, "");
  const role = m.kind === "us-senate" ? "U.S. Senator" : m.kind === "congress" ? "U.S. Representative" : m.memberTitle;
  const legislature = m.jurisdictionAbbr
    ? placeLabel({ abbr: m.jurisdictionAbbr, kind: m.jurisdictionKind, name: m.jurisdictionName })
    : null;
  const social = personSocialMetadata({
    name: heading,
    party: m.party,
    partySuffix: partySuffix(m.party, m.district),
    district: districtLabel(m),
    role,
    chamber: m.chamberName,
    legislature,
    url: `${siteUrl()}/people/${id.toLowerCase()}`,
  });
  return {
    title: heading,
    description: social.description,
    openGraph: social.openGraph,
    twitter: social.twitter,
    alternates: social.alternates,
  };
}

export default route.public(async function PersonPage({
  params,
  searchParams,
}: {
  params: Promise<{ id: string }>;
  searchParams: Promise<Record<string, string | string[] | undefined>>;
}) {
  const { id } = await params;
  if (!/^[0-9a-f-]{36}$/i.test(id)) notFound();
  // Bills sponsored page by keyset (design spec section 4): `billsAfter` is the last bill shown.
  const sp = await searchParams;
  const billsAfter = uuidCursor(sp.billsAfter);
  // The row number of the first bill shown; it only labels the pager.
  const billsStart = billsAfter ? rowNumber(sp.billsN) : 1;
  const voteQuery = parseVoteRecord(sp);
  // The profile, the voting record, and the reader are independent reads: run them at once
  // (decision 0062). A missing person costs one wasted voting-record read, cached as empty.
  const [data, record, userId] = await Promise.all([loadPerson(id, billsAfter), loadVotes(id, voteQuery), currentUserId()]);
  if (!data) {
    // A duplicate profile the repair merged: send its link to the surviving profile (decision 0107).
    const survivor = await loadPersonSurvivor(id);
    if (survivor) permanentRedirect(`/people/${survivor}`);
    notFound();
  }
  const { m, committees, bills, moreBills, billTotal, scores, billSources, committeeSources, lastRead, sponsorsMissing } = data;
  // The panel's as-of is the profile's own, the one fact input the page shows (K-727). The last
  // read and the scores' trained time are not inputs to the answer, so they stay out.
  const personAsOf = personPanelAsOf(m);
  // Every value this page reads from the query string, so each link keeps the others.
  const path = `/people/${id}`;
  const current: Record<string, string | undefined> = {
    billsAfter: billsAfter ?? undefined,
    billsN: billsAfter ? one(sp.billsN) : undefined,
    vsession: voteQuery.session ?? undefined,
    vote: voteQuery.filter === "all" ? undefined : voteQuery.filter,
    vq: voteQuery.q || undefined,
    votesBefore: voteQuery.before ?? undefined,
    votesN: voteQuery.before ? String(voteQuery.start) : undefined,
  };
  const href = (changes: Record<string, string | null>) => withQuery(path, current, changes);
  const freshBills = { billsAfter: null, billsN: null };
  const lastBill = bills[bills.length - 1];
  const phone = phoneOf(m);
  const site = websiteOf(m);
  const photo = safeExternalUrl(m.imageUrl);
  const years = yearsSince(m.since);
  const source = [{ adapter: m.adapter, asOf: m.asOf }];
  // "Sen." or "Rep." only abbreviates the role already shown; a leadership title adds a fact.
  const extraTitle = (t: string | null | undefined) => (t && !/^(sen|rep|senator|representative|del|asm)\.?$/i.test(t.trim()) ? t : null);
  const role = m.kind === "us-senate" ? "U.S. Senator" : m.kind === "congress" ? "U.S. Representative" : m.memberTitle;
  // A former member's name may carry "(Deceased)"; the heading leaves it out and the lede may keep
  // it when the stored role says the member died (finding F15).
  const heading = m.name.replace(/\s*\((?:Deceased|Died)\)\s*$/i, "");
  const deceased = /\((?:Deceased|Died)\)\s*$/i.test(m.name) || /\b(?:deceased|died)\b/i.test(m.title ?? "");
  const where = districtLabel(m);
  const serving = m.current || m.upcoming;
  // Whether the reader follows this person is theirs alone: read through asUser, never cached.
  // Their own alert is in the Follow menu, which reads it when it opens (decision 0993).
  const targets = userId ? await followTargets(userId, [m.personId]) : null;
  const follows = targets ? targetsForPerson(targets, m.personId) : null;
  const label = [honorific(m.kind), heading].filter(Boolean).join(" ");
  // Sign-in from Follow comes back to this page with every filter and page it had.
  const here = href({});
  // A panel with no rows still says when Kestrel last read the legislature, and where (Neon N-04).
  const fallback = lastRead;
  // The voting record of the session the scores cover, filtered: the roll calls behind a figure.
  const summaryVotes = (vote: VoteFilter) =>
    href({ vsession: record.session?.id ?? null, vote, vq: null, votesBefore: null, votesN: null }) + "#votes";
  const scoreVotes = (vote: VoteFilter) =>
    scores ? href({ vsession: scores.sessionId, vote, vq: null, votesBefore: null, votesN: null }) + "#votes" : "#votes";
  const figure = (value: string, link: string | null) => (link ? <Link href={link}>{value}</Link> : value);
  // The member's legislature by name: the state a state legislator serves, "Congress" for a member
  // of Congress, whose state the district or seat names (decision 0407).
  const legislature = m.jurisdictionAbbr
    ? placeLabel({ abbr: m.jurisdictionAbbr, kind: m.jurisdictionKind, name: m.jurisdictionName })
    : null;
  // The bills behind the bipartisan figure: the member's own bills that session with sponsors from
  // both major parties, the dashboard's rule (decision 0407).
  const bipartisanHref = (sessionIdentifier: string) =>
    withQuery(
      "/bills",
      {},
      {
        state: m.jurisdictionAbbr ?? null,
        session: m.jurisdictionAbbr ? sessionIdentifier : null,
        sponsor: m.personId,
        bipartisan: "1",
      },
    );
  return (
    <PageShell
      subjectId={m.personId}
      crumbs={
        <>
          <Link href="/">Kestrel</Link> / <Link href="/people">People</Link> / {heading}
        </>
      }
      headClass="top"
      media={
        photo && serving ? (
          // An official photo URL from the source data (spec section 8), shown as published; only an
          // http or https address (decision 0392). One source file with no srcset, so `sizes` has
          // nothing to pick; the box's size is given so nothing moves when it loads (K-325).
          // eslint-disable-next-line @next/next/no-img-element
          <img className="photo" src={photo} alt={`Official photo of ${heading}`} width={96} height={120} decoding="async" />
        ) : null
      }
      eyebrow={[
        m.current || m.upcoming ? role : formerTitle(role),
        extraTitle(m.title) ? m.title : null,
        m.chamberName,
        legislature && !isCongress({ abbr: m.jurisdictionAbbr, kind: m.jurisdictionKind }) ? legislature : null,
      ]}
      title={heading}
      meta={
        <>
          <span className={partyKey(m.party)}>{m.party}</span>
          {where ? `, ${where}` : ""}.{" "}
          {m.upcoming
            ? `Takes office ${formatDate(m.startDate)}.`
            : m.current
            ? `In office since ${formatDate(m.since)}${years > 0 ? `, ${years} ${years === 1 ? "year" : "years"}` : ""}.`
            : m.endDate
              ? `Served from ${formatDate(m.since)} to ${formatDate(m.endDate)}.`
              : `Served from ${formatDate(m.since)}.`}
          {deceased ? " (Deceased)." : ""}
        </>
      }
      below={
        <>
          {/* A div: Follow's menu is a <div>, which the browser moves out of a paragraph (K-922). */}
          <div className="row pp-contact">
            {serving ? <FollowButton kind="person" target={m.personId} name={label} back={here} places={follows} /> : null}
            <ShareButton
              target={{
                type: "person",
                id: m.personId,
                url: here,
                title: label,
                jurisdiction: legislature ?? null,
                subtitle: [m.party, where].filter(Boolean).join(", ") || null,
              }}
            />
            {m.contact.email ? (
              <>
                <a className="btn" href={`mailto:${m.contact.email}`}>
                  Email {m.contact.email}
                </a>
                <CopyButton text={m.contact.email} label="Copy email" done="Email address copied" />
              </>
            ) : null}
            <OutLink className="btn" href={m.contact.contact_form}>
              Open official contact form
            </OutLink>
            {phone ? (
              <>
                <a className="btn" href={`tel:${phone.replace(/[^\d+]/g, "")}`}>
                  Call {phone}
                </a>
                <CopyButton text={phone} label="Copy phone" done="Phone number copied" />
              </>
            ) : null}
            {site ? (
              <a className="btn" href={site} rel="noopener">
                Official website
              </a>
            ) : null}
            <Link className="btn" href={`/connections?kind=person&id=${m.personId}`}>
              Explore connections
            </Link>
          </div>
          <div className="pp-stats profile-summary">
            {!sponsorsMissing && billTotal != null && (
              <div><b><a href="#bills">{billTotal.toLocaleString("en-US")}</a></b><span>Bills sponsored</span></div>
            )}
            {record.session && record.stats.total > 0 && (
              <>
                <div><b><Link href={summaryVotes("voted")}>{formatShare(record.stats.voted / record.stats.total)}</Link></b>
                  <span>Voting participation, {record.session.name}</span></div>
                <div><b><Link href={summaryVotes("broke")}>{record.stats.broke}</Link></b>
                  <span>Party breaks, {record.session.name}</span></div>
              </>
            )}
          </div>
          <SourceLine sources={source} timeZone={m.timeZone} />
        </>
      }
    >

      <div className="bands">
        <div className="aside-layout pp-cols">
          <div>
            {scores ? (
            <section className="pp-sec" aria-labelledby="scores-h">
              <div className="section-head">
                <h2 id="scores-h">Scores</h2>
                {scores ? <span className="note">{scores.sessionName}</span> : null}
              </div>
              {scores ? (
                <div className="pp-stats">
                  <div>
                    <b>{figure(pct(scores.missedVoteRate), scores.missedVoteRate === null ? null : scoreVotes(SCORE_FILTERS.missedVoteRate))}</b>
                    <span>Missed votes</span>
                  </div>
                  <div>
                    <b>{figure(pct(scores.partyUnity), scores.partyUnity === null ? null : scoreVotes(SCORE_FILTERS.partyUnity))}</b>
                    <span>Voted with party</span>
                  </div>
                  <div>
                    <b>
                      {figure(
                        pct(scores.bipartisanCosponsorRate),
                        scores.bipartisanCosponsorRate === null ? null : bipartisanHref(scores.sessionIdentifier),
                      )}
                    </b>
                    <span>Bills with a cosponsor from the other party</span>
                  </div>
                  <div>
                    <b>
                      {scores.idealPoint === null ? "Not available" : figure(scores.idealPoint.toFixed(2), scoreVotes(SCORE_FILTERS.idealPoint))}
                    </b>
                    <span>Voting spectrum score in this chamber</span>
                  </div>
                </div>
              ) : null}
              <SourceLine sources={[{ adapter: "Kestrel roll-call analysis", asOf: scores.trainedAt }]} timeZone={m.timeZone} />
            </section>
            ) : null}
            <section id="bills" className="pp-sub" aria-labelledby="bills-h">
              <div className="section-head">
                <h2 id="bills-h">Bills sponsored</h2>
                <span className="note">Latest action first</span>
              </div>
              {bills.length === 0 ? (
                <p className="empty">
                  {billsAfter
                    ? "No more bills. "
                    : sponsorsMissing
                      ? "Sponsor records are not loaded for this session yet."
                      : "No bills with this member as prime sponsor."}
                  {billsAfter ? (
                    <Link href={href(freshBills) + "#bills"} data-hold-nav="">
                      Back to the latest bills
                    </Link>
                  ) : null}
                </p>
              ) : (
                <div className="scroll-x pp-flat">
                  <table className="t">
                    <thead>
                      <tr>
                        <th>Bill</th>
                        <th>Title</th>
                        <th>Stage</th>
                        <th>Last action</th>
                      </tr>
                    </thead>
                    <tbody>
                      {bills.map((b) => (
                        <tr key={b.billId}>
                          <td>
                            <Link className="bill-no" href={b.path} prefetch={false}>
                              {b.identifier}
                            </Link>
                          </td>
                          <td>
                            <span className="clamp-2" title={b.title}>
                              {b.title}
                            </span>
                          </td>
                          <td>
                            <StageBar stage={b.stage as Stage} abbr={b.abbr} />
                          </td>
                          <td className="nowrap">{formatDate(b.lastActionOn)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
              <Pager
                summary={rangeSummary({ one: "Bill", many: "Bills" }, billsStart, bills.length, billTotal)}
                firstHref={billsAfter ? href(freshBills) : undefined}
                firstLabel="Latest bills"
                nextHref={
                  moreBills && lastBill
                    ? href({ billsAfter: lastBill.billId, billsN: String(billsStart + bills.length) })
                    : null
                }
                nextLabel={`Next ${BILLS_PER_PAGE} bills`}
              />
              <SourceLine sources={billSources} fallback={fallback} timeZone={m.timeZone} />
            </section>
          </div>
          <aside className="aside">
            <h3>Committees</h3>
            {committees.length === 0 ? (
              <p className="note">No committee seats are recorded.</p>
            ) : (
              <ul>
                {committees.map((c) => (
                  <li key={c.committeeId}>
                    <Link className="person-link" href={`/committees/${c.committeeId}`}>
                      {c.name}
                    </Link>
                    <div className="note">{roleWord(c.role)}</div>
                  </li>
                ))}
              </ul>
            )}
            <SourceLine sources={committeeSources} fallback={fallback} timeZone={m.timeZone} />
            {m.contact.offices && m.contact.offices.length > 0 ? (
              <>
                <h3>Offices</h3>
                <ul>
                  {m.contact.offices.map((o, i) => (
                    <li key={i}>
                      {o.address}
                      {o.voice ? <div className="note">{o.voice}</div> : null}
                    </li>
                  ))}
                </ul>
                <SourceLine sources={source} timeZone={m.timeZone} />
              </>
            ) : null}
          </aside>
          <AskAiSection
            className="pp-sub pp-ai"
            subject={{ kind: "person", id: m.personId, asOf: personAsOf }}
            timeZone={m.timeZone}
          />
        </div>

        <VoteRecord
          className="section pp-sub band-main"
          data={record}
          query={voteQuery}
          path={path}
          href={href}
          keep={{ billsAfter: current.billsAfter, billsN: current.billsN }}
          timeZone={m.timeZone}
          fallback={fallback}
        />
      </div>
    </PageShell>
  );
});
