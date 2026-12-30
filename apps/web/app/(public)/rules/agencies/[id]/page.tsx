// One rulemaking agency (K-941, decision 0842): its jurisdiction and parent agency, its WAC titles,
// its open comment periods, upcoming hearings, and recent filings. Junk ids are 404 before any read.
import type { Metadata } from "next";
import Link from "next/link";
import { notFound } from "next/navigation";
import * as route from "@/lib/route";
import { sharedRead } from "@/lib/cache";
import { PageShell } from "@/components/PageShell";
import { FollowButton } from "@/lib/workspace-slots/client";
import { ShareButton } from "@/lib/workspace-slots/client";
import { followProps } from "@/lib/workspace-slots/server";
import { OutLink } from "@/components/OutLink";
import { More } from "@/components/More";
import { RuleSourceLine } from "@/components/rules/RuleSourceLine";
import {
  FilingsTable,
  HearingsTable,
  OpenCommentsTable,
} from "@/components/rules/RuleParts";
import { loadRuleAgency } from "@/lib/data/rules";
import {
  isUuid,
  naturalAgencyName,
  registerName,
  ruleAgencyPath,
  rulePath,
  rulesDayKey,
} from "@/lib/data/rulesKinds";
import { formatCount, plural } from "@/lib/format";
import { withQuery } from "@/lib/paging";

export const dynamic = "force-dynamic";

type Params = { id: string };
type Search = Record<string, string | string[] | undefined>;

async function load(id: string, all = false) {
  if (!isUuid(id)) return null;
  return sharedRead(
    ["rules-agency", id, rulesDayKey(null), all ? "all" : ""],
    (client) => loadRuleAgency(client, id, undefined, { all }),
  );
}

export async function generateMetadata({ params }: { params: Promise<Params> }): Promise<Metadata> {
  const data = await load((await params).id);
  if (!data) return { title: "Agency not found" };
  const name = naturalAgencyName(data.agency.name);
  return {
    title: `${name}, rules`,
    description: `Rule filings, open comment periods, and hearings for ${name}.`,
  };
}

export default route.public(async function RuleAgencyPage({
  params,
  searchParams,
}: {
  params: Promise<Params>;
  searchParams?: Promise<Search>;
}) {
  const sp = (await searchParams) ?? {};
  const rawAll = Array.isArray(sp.all) ? sp.all[0] : sp.all;
  const all = rawAll === "1";
  const data = await load((await params).id, all);
  if (!data) notFound();
  const {
    agency,
    code,
    titles,
    reads,
    openComments,
    openCommentsTotal,
    hearings,
    hearingsTotal,
    filings,
    filingsTotal,
  } = data;
  const agencyName = naturalAgencyName(agency.name);
  const abbr = agency.jurisdictionAbbr;
  const filingsLoaded = reads.filings.asOf != null;
  const notLoaded = `The ${registerName(abbr)} filings for ${agencyName} are not loaded yet.`;
  const allHref = (anchor: string) =>
    `${withQuery(`/rules/agencies/${agency.id}`, {}, { all: "1" })}#${anchor}`;
  const restFilingsHref = `${withQuery("/rules", { state: abbr, agency: agency.id }, {})}#new-filings`;
  const cutNote = (shown: number, total: number, noun: string, href: string) =>
    shown < total ? (
      <p className="note rules-cut">
        Showing the first {formatCount(shown)} of {formatCount(total)} {noun}.{" "}
        <Link href={href} prefetch={false}>
          Show all {formatCount(total)}
        </Link>
      </p>
    ) : null;
  const fold = <T,>(rows: T[], render: (rows: T[]) => React.ReactNode, label: string) =>
    rows.length <= 20 ? render(rows) : (
      <>
        {render(rows.slice(0, 20))}
        <More label={`${label} (${formatCount(rows.length - 20)} more)`}>{render(rows.slice(20))}</More>
      </>
    );
  const follow = await followProps({ kind: "agency", target: agency.id }, ruleAgencyPath(agency.id));
  return (
    <PageShell
      crumbs={
        <>
          <Link href="/">Kestrel</Link> / <Link href="/rules">Rules</Link> /{" "}
          <Link href={`/rules/${abbr}`} prefetch={false}>
            {agency.jurisdictionName}
          </Link>{" "}
          / {agencyName}
        </>
      }
      eyebrow="Agency"
      title={agencyName}
      actions={
        <>
          <FollowButton small {...follow} name={agencyName} />
          <Link className="btn small" href={`/connections?kind=agency&id=${agency.id}`} prefetch={false}>See connections</Link>
          <ShareButton
            small
            target={{
              type: "agency",
              id: agency.id,
              url: ruleAgencyPath(agency.id),
              title: agencyName,
              jurisdiction: agency.jurisdictionName,
            }}
          />
        </>
      }
      meta={`${agency.jurisdictionName}${titles.length ? `: ${titles.map((t) => t.cite).join(", ")}` : ""}. Rule filings, open comment periods, and hearings.`}
    >
      <div className="dash bands">
        <section className="section" aria-labelledby="agency-facts">
          <div className="section-head">
            <h2 id="agency-facts">Agency</h2>
            <RuleSourceLine sources={[reads.code, reads.filings]} timeZone={agency.timezone} />
          </div>
          <dl className="facts">
            <dt>Jurisdiction</dt>
            <dd>
              <Link href={`/rules/${abbr}`} prefetch={false}>
                {agency.jurisdictionName}
              </Link>
            </dd>
            {agency.parentId && agency.parentName ? (
              <>
                <dt>Parent agency</dt>
                <dd>
                  <Link href={ruleAgencyPath(agency.parentId)} prefetch={false}>
                    {naturalAgencyName(agency.parentName)}
                  </Link>
                </dd>
              </>
            ) : null}
            <dt>Code titles</dt>
            <dd>
              {titles.length === 0 ? (
                "None listed"
              ) : (
                titles.map((t, i) => (
                  <span key={t.cite}>
                    {i > 0 ? ", " : ""}
                    {t.exists && code ? (
                      <Link href={rulePath(abbr, t.cite)} prefetch={false}>
                        {t.cite}
                      </Link>
                    ) : (
                      t.cite
                    )}
                  </span>
                ))
              )}
            </dd>
            {agency.sourceUrl && safeAgencyUrl(agency.sourceUrl) ? (
              <>
                <dt>Official page</dt>
                <dd>
                  <OutLink href={agency.sourceUrl}>Agency rule-making page</OutLink>
                </dd>
              </>
            ) : null}
          </dl>
        </section>

        <section className="section" aria-labelledby="agency-comments">
          <div className="section-head">
            <h2 id="agency-comments">Open comment periods</h2>
            {openCommentsTotal > 0 ? <span className="note head-count">{plural(openCommentsTotal, "filing")}</span> : null}
            <RuleSourceLine sources={[reads.filings]} timeZone={agency.timezone} />
          </div>
          {!filingsLoaded ? (
            <p className="empty">{notLoaded}</p>
          ) : openComments.length === 0 ? (
            <p className="empty">No open comment periods for this agency.</p>
          ) : (
            <>
              {fold(
                openComments,
                (rows) => <OpenCommentsTable rows={rows} abbr={abbr} />,
                openCommentsTotal > openComments.length
                  ? `Show the first ${formatCount(openComments.length)} loaded open comment periods`
                  : `Show all ${formatCount(openCommentsTotal)} open comment periods`,
              )}
              {cutNote(openComments.length, openCommentsTotal, "open comment periods", allHref("agency-comments"))}
            </>
          )}
        </section>

        <section className="section" aria-labelledby="agency-hearings">
          <div className="section-head">
            <h2 id="agency-hearings">Upcoming rule hearings</h2>
            {hearingsTotal > 0 ? <span className="note head-count">{plural(hearingsTotal, "hearing")}</span> : null}
            <RuleSourceLine sources={[reads.filings]} timeZone={agency.timezone} />
          </div>
          {!filingsLoaded ? (
            <p className="empty">{notLoaded}</p>
          ) : hearings.length === 0 ? (
            <p className="empty">No upcoming rule hearings for this agency.</p>
          ) : (
            <>
              {fold(
                hearings,
                (rows) => <HearingsTable rows={rows} abbr={abbr} />,
                hearingsTotal > hearings.length
                  ? `Show the first ${formatCount(hearings.length)} loaded hearings`
                  : `Show all ${formatCount(hearingsTotal)} hearings`,
              )}
              {cutNote(hearings.length, hearingsTotal, "hearings", allHref("agency-hearings"))}
            </>
          )}
        </section>

        <section className="section" aria-labelledby="agency-filings">
          <div className="section-head">
            <h2 id="agency-filings">Rule filings</h2>
            {filingsTotal > 0 ? <span className="note head-count">{plural(filingsTotal, "filing")}</span> : null}
            <p className="k-src">
              <Link href={`/rules?state=${abbr}&agency=${agency.id}`} prefetch={false}>
                Filter all rules by this agency
              </Link>
            </p>
            <RuleSourceLine sources={[reads.filings]} timeZone={agency.timezone} />
          </div>
          {!filingsLoaded ? (
            <p className="empty">{notLoaded}</p>
          ) : filings.length === 0 ? (
            <p className="empty">No rule filings on file for this agency.</p>
          ) : (
            <>
              {fold(
                filings,
                (rows) => <FilingsTable rows={rows} abbr={abbr} />,
                filingsTotal > filings.length
                  ? `Show the first ${formatCount(filings.length)} loaded filings`
                  : `Show all ${formatCount(filingsTotal)} filings`,
              )}
              {cutNote(filings.length, filingsTotal, "filings", restFilingsHref)}
            </>
          )}
        </section>
      </div>
    </PageShell>
  );
});

function safeAgencyUrl(url: string): boolean {
  try {
    const u = new URL(url);
    return u.protocol === "http:" || u.protocol === "https:";
  } catch {
    return false;
  }
}
