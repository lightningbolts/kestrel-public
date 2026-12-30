// One State Register filing (K-941, decision 0842): the stage line from preproposal to final with
// the source's own dates, the plain summary, the comment deadline and how to comment through the
// agency's notice, hearing details, sections changed, authority, and linked bills.
import type { Metadata } from "next";
import Link from "next/link";
import { notFound } from "next/navigation";
import * as route from "@/lib/route";
import { sharedRead } from "@/lib/cache";
import { PageShell } from "@/components/PageShell";
import { FollowButton } from "@/lib/workspace-slots/client";
import { ShareButton } from "@/lib/workspace-slots/client";
import { followProps } from "@/lib/workspace-slots/server";
import { RuleSourceLine } from "@/components/rules/RuleSourceLine";
import { OutLink } from "@/components/OutLink";
import {
  KindLabel,
  SectionsChangedTable,
  StageLine,
} from "@/components/rules/RuleParts";
import { loadRuleFiling } from "@/lib/data/rules";
import {
  commentState,
  formatRuleTime,
  isUuid,
  kindInfo,
  localDay,
  naturalAgencyName,
  registerName,
  ruleAgencyPath,
  ruleFilingPath,
  rulesDayKey,
} from "@/lib/data/rulesKinds";
import { statutePath } from "@/lib/data/statutes";
import { formatDate, plural } from "@/lib/format";
import { safeExternalUrl } from "@/lib/url";

export const dynamic = "force-dynamic";

type Params = { id: string };

async function load(id: string) {
  if (!isUuid(id)) return null;
  return sharedRead(["rules-filing", id, rulesDayKey(null)], (client) => loadRuleFiling(client, id));
}

export async function generateMetadata({ params }: { params: Promise<Params> }): Promise<Metadata> {
  const data = await load((await params).id);
  if (!data) return { title: "Rule filing not found" };
  const { filing } = data;
  return {
    title: `${filing.documentNumber}${filing.title ? `, ${filing.title}` : ""}`,
    description: `The rule filing ${filing.documentNumber} from the ${registerName(filing.jurisdictionAbbr)}: dates, comment deadline, hearings, sections changed, and authority.`,
  };
}

export default route.public(async function RuleFilingPage({ params }: { params: Promise<Params> }) {
  const data = await load((await params).id);
  if (!data) notFound();
  const { filing, comment, rulemaking, stageFilings, sections, statutes, bills, hearings, reads } = data;
  const abbr = filing.jurisdictionAbbr;
  const info = kindInfo(filing.kind, abbr, filing.action);
  const today = localDay(filing.timezone, new Date());
  const comments = comment.operative ? commentState(comment.closeOn, today) : "none";
  const chain =
    stageFilings.length > 0
      ? stageFilings
      : [
          {
            id: filing.id,
            documentNumber: filing.documentNumber,
            kind: filing.kind,
            title: filing.title,
            action: filing.action,
            filedOn: filing.filedOn,
            publishedOn: filing.publishedOn,
            commentsCloseOn: filing.commentsCloseOn,
            commentsOperative: comment.operative,
            effectiveOn: filing.effectiveOn,
            intendedAdoptionOn: filing.intendedAdoptionOn,
            sourceUrl: filing.sourceUrl,
            priorNumbers: filing.priorNumbers,
          },
        ];
  const title = filing.title ?? info.label;
  const follow = await followProps({ kind: "rulemaking", target: `${filing.jurisdictionId}|${filing.rulemakingKey ?? filing.documentNumber}` }, ruleFilingPath(filing.id));
  return (
    <PageShell
      crumbs={
        <>
          <Link href="/">Kestrel</Link> / <Link href="/rules">Rules</Link> /{" "}
          <Link href={`/rules/${abbr}`} prefetch={false}>
            {filing.jurisdictionName}
          </Link>{" "}
          / {filing.documentNumber}
        </>
      }
      eyebrow={
        filing.issue
          ? `${registerName(abbr)} ${filing.documentNumber}, issue ${filing.issue}`
          : `${registerName(abbr)} ${filing.documentNumber}`
      }
      title={title}
      actions={
        <>
          <FollowButton small {...follow} name={filing.documentNumber} />
          {rulemaking ? <Link className="btn small" href={`/connections?kind=rule&id=${rulemaking.id}`} prefetch={false}>See connections</Link> : null}
          <ShareButton
            small
            target={{
              type: "rule_filing",
              id: filing.id,
              url: ruleFilingPath(filing.id),
              title,
              identifier: filing.documentNumber,
              jurisdiction: filing.jurisdictionName,
            }}
          />
        </>
      }
      meta={
        <>
          {filing.agencyId && filing.agencyName ? (
            <Link href={ruleAgencyPath(filing.agencyId)} prefetch={false}>
              {naturalAgencyName(filing.agencyName)}
            </Link>
          ) : (
            "Agency not listed"
          )}
          {filing.filedOn ? `, filed ${formatDate(filing.filedOn)}` : ""}
          {filing.publishedOn ? `, published ${formatDate(filing.publishedOn)}` : ""}.
        </>
      }
    >
      <div className="dash bands">
        <section className="section" aria-labelledby="filing-facts">
          <div className="section-head">
            <h2 id="filing-facts">Filing</h2>
            <RuleSourceLine sources={[reads.filings]} timeZone={filing.timezone} />
          </div>
          <dl className="facts">
            <dt>Document</dt>
            <dd>
              {filing.documentNumber}
              {filing.issue ? `, issue ${filing.issue}` : ""}
            </dd>
            <dt>Kind</dt>
            <dd>
              <KindLabel kind={filing.kind} abbr={abbr} action={filing.action} />
              <span className="block note">{info.definition}</span>
            </dd>
            <dt>Agency</dt>
            <dd>
              {filing.agencyId && filing.agencyName ? (
                <Link href={ruleAgencyPath(filing.agencyId)} prefetch={false}>
                  {naturalAgencyName(filing.agencyName)}
                </Link>
              ) : (
                "Not listed"
              )}
              {filing.agencyParentId && filing.agencyParentName ? (
                <span className="note">
                  {" "}
                  (files under{" "}
                  <Link href={ruleAgencyPath(filing.agencyParentId)} prefetch={false}>
                    {naturalAgencyName(filing.agencyParentName)}
                  </Link>
                  )
                </span>
              ) : null}
            </dd>
            {filing.filedOn ? (
              <>
                <dt>Filed</dt>
                <dd>{formatDate(filing.filedOn)}</dd>
              </>
            ) : null}
            {filing.publishedOn ? (
              <>
                <dt>Published</dt>
                <dd>{formatDate(filing.publishedOn)}</dd>
              </>
            ) : null}
            {filing.intendedAdoptionOn ? (
              <>
                <dt>Intended adoption</dt>
                <dd>{formatDate(filing.intendedAdoptionOn)}</dd>
              </>
            ) : null}
            {filing.effectiveOn ? (
              <>
                <dt>Effective</dt>
                <dd>{formatDate(filing.effectiveOn)}</dd>
              </>
            ) : null}
            {filing.expiresOn ? (
              <>
                <dt>Expires</dt>
                <dd>{formatDate(filing.expiresOn)}</dd>
              </>
            ) : null}
            {filing.priorNumbers.length > 0 ? (
              <>
                <dt>Earlier filings</dt>
                <dd>{filing.priorNumbers.join(", ")}</dd>
              </>
            ) : null}
            <dt>Official notice</dt>
            <dd>
              <OutLink href={filing.sourceUrl}>Read the agency&rsquo;s notice</OutLink>
            </dd>
          </dl>
        </section>

        <section className="section" aria-labelledby="filing-stage">
          <div className="section-head">
            <h2 id="filing-stage">Stage</h2>
            {rulemaking ? (
              <span className="note">
                Rulemaking {rulemaking.key}, {rulemaking.stage}
                {rulemaking.stageOn ? ` on ${formatDate(rulemaking.stageOn)}` : ""}
              </span>
            ) : null}
            <RuleSourceLine sources={[reads.filings]} timeZone={filing.timezone} />
          </div>
          <StageLine rows={chain} currentId={filing.id} abbr={abbr} />
        </section>

        <section className="section" aria-labelledby="filing-summary">
          <div className="section-head">
            <h2 id="filing-summary">Summary</h2>
            <RuleSourceLine sources={[reads.filings]} timeZone={filing.timezone} />
          </div>
          {filing.summary ? (
            <p className="rules-summary">{filing.summary}</p>
          ) : (
            <p className="empty">No summary is on file for this filing.</p>
          )}
        </section>

        <section className="section" aria-labelledby="filing-comments">
          <div className="section-head">
            <h2 id="filing-comments">Comments</h2>
            <RuleSourceLine sources={[reads.filings]} timeZone={filing.timezone} />
          </div>
          {filing.commentsCloseOn && !comment.operative ? (
            comment.withdrawn ? (
              <p className="empty">
                This rulemaking was withdrawn. No comment period is open on this filing.
              </p>
            ) : comment.supersededBy ? (
              <p className="empty">
                This comment deadline was replaced by{" "}
                <Link href={ruleFilingPath(comment.supersededBy.id)} prefetch={false}>
                  {comment.supersededBy.documentNumber}
                </Link>{" "}
                (comments close {formatDate(comment.supersededBy.closeOn)}).
              </p>
            ) : (
              <p className="empty">No comment period is open on this filing.</p>
            )
          ) : comments === "none" || !comment.closeOn ? (
            <p className="empty">No comment deadline is listed on this filing.</p>
          ) : (
            <>
              {comments === "open" ? (
                <p>
                  <b>Comments close {formatDate(comment.closeOn)}.</b> Comment through the agency as its
                  notice says: <OutLink href={filing.sourceUrl}>read the agency&rsquo;s notice</OutLink>.
                </p>
              ) : (
                <p>
                  <b>Comments closed {formatDate(comment.closeOn)}.</b> The agency&rsquo;s notice is still on
                  file: <OutLink href={filing.sourceUrl}>read the agency&rsquo;s notice</OutLink>.
                </p>
              )}
              <p className="row-actions">
                <a className="btn small" href={`/rules/filings/${filing.id}/ics?kind=comments`}>
                  Add deadline to calendar
                </a>
              </p>
            </>
          )}
        </section>

        <section className="section" aria-labelledby="filing-hearings">
          <div className="section-head">
            <h2 id="filing-hearings">Hearings</h2>
            {hearings.length > 0 ? <span className="note head-count">{plural(hearings.length, "hearing")}</span> : null}
            <RuleSourceLine sources={[reads.filings]} timeZone={filing.timezone} />
          </div>
          {hearings.length === 0 ? (
            <p className="empty">No hearing is listed on this filing.</p>
          ) : (
            <div className="scroll-x">
              <table className="t stack rules-table">
                <thead>
                  <tr>
                    <th>Date</th>
                    <th>Time</th>
                    <th>Place</th>
                    <th>Link</th>
                    <th>Calendar</th>
                  </tr>
                </thead>
                <tbody>
                  {hearings.map((h) => {
                    const link = safeExternalUrl(h.link);
                    return (
                      <tr key={h.ordinal}>
                        <td data-label="Date" className="nowrap">
                          {formatDate(h.heldOn)}
                        </td>
                        <td data-label="Time" className="nowrap">
                          {formatRuleTime(h.time24) ?? <span className="muted">Time not stated</span>}
                        </td>
                        <td data-label="Place">{h.place ?? <span className="muted">Place not stated</span>}</td>
                        <td data-label="Link">
                          {link ? <OutLink href={link}>Meeting link</OutLink> : <span className="muted">None</span>}
                        </td>
                        <td data-label="Calendar">
                          <a href={`/rules/filings/${filing.id}/ics?kind=hearing&n=${h.ordinal}`}>
                            Add hearing to calendar
                          </a>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          )}
        </section>

        <section className="section" aria-labelledby="filing-sections">
          <div className="section-head">
            <h2 id="filing-sections">Sections changed</h2>
            {sections.length > 0 ? <span className="note head-count">{plural(sections.length, "section")}</span> : null}
            <RuleSourceLine sources={[reads.filings]} timeZone={filing.timezone} />
          </div>
          {sections.length === 0 ? (
            <p className="empty">No sections are listed on this filing.</p>
          ) : (
            <SectionsChangedTable filingId={filing.id} abbr={abbr} sections={sections} />
          )}
        </section>

        <section className="section" aria-labelledby="filing-authority">
          <div className="section-head">
            <h2 id="filing-authority">Authority</h2>
            {statutes.length > 0 ? <span className="note head-count">{plural(statutes.length, "statute")}</span> : null}
            <RuleSourceLine sources={[reads.filings]} timeZone={filing.timezone} />
          </div>
          {statutes.length === 0 ? (
            <p className="empty">No statutory authority is listed on this filing.</p>
          ) : (
            <ul className="rules-cite-list">
              {statutes.map((s) => (
                <li key={`${s.cite}-${s.kind}`}>
                  {s.statuteExists ? (
                    <Link href={statutePath(s.statuteAbbr, s.cite)} prefetch={false}>
                      {s.cite}
                    </Link>
                  ) : (
                    s.cite
                  )}
                  <span className="note"> {s.kind === "authority" ? "statutory authority" : "statute being implemented"}</span>
                </li>
              ))}
            </ul>
          )}
        </section>

        <section className="section" aria-labelledby="filing-bills">
          <div className="section-head">
            <h2 id="filing-bills">Bills</h2>
            {bills.length > 0 ? <span className="note head-count">{plural(bills.length, "bill")}</span> : null}
            <RuleSourceLine sources={[reads.filings]} timeZone={filing.timezone} />
          </div>
          {bills.length === 0 ? (
            <p className="empty">No bills are linked to this filing.</p>
          ) : (
            <ul className="rules-cite-list">
              {bills.map((b) => (
                <li key={b.billId}>
                  <Link href={b.path} prefetch={false}>
                    {b.identifier}
                  </Link>{" "}
                  <Link href={b.path} prefetch={false}>
                    {b.title}
                  </Link>
                  <span className="note"> ({b.cited})</span>
                </li>
              ))}
            </ul>
          )}
        </section>
      </div>
    </PageShell>
  );
});
