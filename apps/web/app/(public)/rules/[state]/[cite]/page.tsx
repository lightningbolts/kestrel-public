// One title, chapter, or section of an administrative code (K-941, decision 0842): a structural
// node lists its children, and a section prints its text, history, authorizing statutes, and the
// filings that change it. One shared read per request.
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
import { KindLabel, RuleText } from "@/components/rules/RuleParts";
import { RuleViewToolbar, RuleViews, ruleViewQuery } from "@/components/rules/RuleViews";
import { loadRuleNode } from "@/lib/data/rules";
import { loadRuleViews } from "@/lib/data/ruleViews";
import {
  actionLabel,
  kindInfo,
  naturalAgencyName,
  ruleLevelWord,
  parseRuleCiteSlug,
  registerName,
  ruleAgencyPath,
  ruleFilingPath,
  rulePath,
} from "@/lib/data/rulesKinds";
import { displayHeading, statutePath } from "@/lib/data/statutes";
import { formatCount, formatDate, plural } from "@/lib/format";
import { withQuery } from "@/lib/paging";

export const dynamic = "force-dynamic";

type Params = { state: string; cite: string };
type Search = Record<string, string | string[] | undefined>;

async function load(state: string, raw: string, all = false) {
  if (!/^[a-z]{2}$/i.test(state) || raw.length > 200) return null;
  const abbr = state.toLowerCase();
  const cite = parseRuleCiteSlug(raw);
  if (!cite) return null;
  return sharedRead(["rules-node", abbr, cite, all ? "all" : ""], (client) =>
    loadRuleNode(client, abbr, raw, undefined, { all }),
  );
}

export async function generateMetadata({ params }: { params: Promise<Params> }): Promise<Metadata> {
  const p = await params;
  const data = await load(p.state, p.cite);
  if (!data) return { title: "Rule not found" };
  const { node } = data;
  return {
    title: `${node.cite}${node.heading ? `, ${naturalAgencyName(displayHeading(node.heading)?.replace(/\.$/, "") ?? "")}` : ""}`,
    description: `The text and history of ${node.cite} and the rule filings that change it.`,
  };
}

export default route.public(async function RuleNodePage({
  params,
  searchParams,
}: {
  params: Promise<Params>;
  searchParams?: Promise<Search>;
}) {
  const p = await params;
  const sp = (await searchParams) ?? {};
  const rawAll = Array.isArray(sp.all) ? sp.all[0] : sp.all;
  const all = rawAll === "1";
  const data = await load(p.state, p.cite, all);
  if (!data) notFound();
  const { jurisdiction, code, reads, path, node, children, text, statuteRefs, statuteRefsTotal, filings, filingsTotal } = data;
  const here = `/rules/${jurisdiction.abbr}/${p.cite}`;
  const allHref = (anchor: string) => `${withQuery(here, {}, { all: "1" })}#${anchor}`;
  const place = jurisdiction.abbr === "us" ? "the United States" : jurisdiction.name;
  const current = text.current;
  const structural = node.level !== "section";
  const levelWord = ruleLevelWord(node);
  const childWord = children[0]
    ? ruleLevelWord(children[0]).toLowerCase()
    : node.level === "title"
      ? "chapter"
      : "section";
  const meta = node.removed
    ? "The source no longer lists this node. The text below is the last Kestrel read."
    : node.status === "repealed"
      ? `Repealed: ${node.disposition ?? "the source lists it as repealed."}`
      : structural
        ? `${plural(children.length, childWord)}.`
        : current
          ? `Current text as of ${formatDate(current.asOf)}.`
          : "No text is stored yet.";
  const { view, parts } = ruleViewQuery(sp);
  const views = structural && children.length
    ? await sharedRead(["rule-views", code.code, node.cite, view], (client) => loadRuleViews(client, code.code, node.cite, view))
    : null;
  const heading = naturalAgencyName(displayHeading(node.heading) ?? node.cite);
  const refTitle = node.level === "section" ? "Authority" : `Statutes authorizing this ${levelWord.toLowerCase()}`;
  const follow = node.level === "chapter" && (levelWord === "Chapter" || levelWord === "Part") ? await followProps({ kind: "chapter", target: `${code.code}|${node.cite}` }, rulePath(jurisdiction.abbr, node.cite)) : null;
  return (
    <PageShell
      crumbs={
        <>
          <Link href="/">Kestrel</Link> / <Link href="/rules">Rules</Link> /{" "}
          <Link href={`/rules/${jurisdiction.abbr}`} prefetch={false}>
            {code.short}
          </Link>
          {path.slice(0, -1).map((a) => (
            <span key={a.cite}>
              {" "}
              /{" "}
              <Link href={rulePath(jurisdiction.abbr, a.cite)} prefetch={false}>
                {a.cite}
              </Link>
            </span>
          ))}{" "}
          / {node.cite}
        </>
      }
      below={views ? <RuleViewToolbar abbr={jurisdiction.abbr} cite={node.cite} view={view} /> : undefined}
      eyebrow={`${levelWord} ${node.cite}`}
      title={heading}
      meta={meta}
      actions={
        <>
          {follow ? (
            <FollowButton small {...follow} name={node.cite} />
          ) : node.id && node.level === "section" && !node.removed ? (
            <Link className="btn small" href={`/connections?kind=rule&id=${node.id}`} prefetch={false}>See connections</Link>
          ) : null}
          <ShareButton
            small
            target={{
              type: "rule",
              id: `${jurisdiction.abbr}/${node.cite}`,
              url: rulePath(jurisdiction.abbr, node.cite),
              title: heading,
              identifier: node.cite,
              jurisdiction: code.short,
            }}
          />
        </>
      }
    >
      <div className="dash bands">
        <section aria-labelledby="rule-facts">
          <div className="box pad">
            <h2 id="rule-facts" className="sr-only">
              About this {node.level}
            </h2>
            <dl className="facts">
              <dt>Citation</dt>
              <dd>{node.cite}</dd>
              <dt>Status</dt>
              <dd>
                {node.removed ? "No longer listed" : node.status === "repealed" ? "Repealed" : "Current"}
                {node.disposition ? <span className="note"> ({node.disposition})</span> : null}
              </dd>
              {current?.history ? (
                <>
                  <dt>History</dt>
                  <dd>{current.history}</dd>
                </>
              ) : null}
              <dt>Official copy</dt>
              <dd>
                <OutLink href={node.officialUrl ?? node.sourceUrl}>
                  {jurisdiction.abbr === "wa" ? "Washington State Legislature" : code.name}
                </OutLink>
              </dd>
            </dl>
          </div>
        </section>

        {node.level === "section" ? (
          <section className="section" aria-labelledby="rule-text">
            <div className="section-head">
              <h2 id="rule-text">Text</h2>
              <RuleSourceLine sources={[reads.code]} timeZone={jurisdiction.timezone} />
            </div>
            {current ? (
              <>
                <RuleText body={current.body} />
                <p className="source">
                  Text as read from the official{" "}
                  <OutLink href={current.url} fallback="file">file</OutLink>, unchanged since{" "}
                  {formatDate(current.asOf)}. The official copy governs.
                  {text.earlier.length > 0
                    ? ` Earlier texts on file from ${text.earlier.map((d) => formatDate(d)).join(", ")}.`
                    : ""}
                </p>
              </>
            ) : (
              <p className="empty">
                Kestrel has not read this section&rsquo;s text yet.{" "}
                <OutLink href={node.officialUrl ?? node.sourceUrl}>Read the official copy</OutLink>.
              </p>
            )}
          </section>
        ) : (
          <section className="section" aria-labelledby="rule-children">
            <div className="section-head">
              <h2 id="rule-children">Contents</h2>
              {children.length > 0 ? <span className="note head-count">{plural(children.length, childWord)}</span> : null}
              <RuleSourceLine sources={[reads.code]} timeZone={jurisdiction.timezone} />
            </div>
            {children.length === 0 ? (
              <p className="empty">The source lists no parts under this {node.level}.</p>
            ) : (
              <RuleViews
                abbr={jurisdiction.abbr}
                cite={node.cite}
                scope={node.cite}
                view={view}
                parts={parts}
                data={views!}
                changesHref="#rule-filings"
              />
            )}
          </section>
        )}

        <section className="section" aria-labelledby="rule-authority">
          <div className="section-head">
            <h2 id="rule-authority">{refTitle}</h2>
            {statuteRefsTotal > 0 ? <span className="note head-count">{plural(statuteRefsTotal, "statute")}</span> : null}
            <RuleSourceLine sources={[reads.code]} timeZone={jurisdiction.timezone} />
          </div>
          {statuteRefs.length === 0 ? (
            <p className="empty">No authorizing statutes are on record for this {levelWord.toLowerCase()}.</p>
          ) : (
            <>
              <ul className="rules-cite-list">
                {statuteRefs.map((s) => (
                  <li key={`${s.statuteCite}-${s.kind}`}>
                    {s.statuteExists ? (
                      <Link href={statutePath(s.statuteAbbr, s.statuteCite)} prefetch={false}>
                        {s.statuteCite}
                      </Link>
                    ) : (
                      s.statuteCite
                    )}
                    {s.heading ? <> {naturalAgencyName(displayHeading(s.heading)?.replace(/\.$/, "") ?? "")}</> : null}
                    <span className="note"> {s.kind === "authority" ? "statutory authority" : "cites this statute"}</span>
                  </li>
                ))}
              </ul>
              {statuteRefsTotal > statuteRefs.length ? (
                <p className="note rules-cut">
                  Showing the first {formatCount(statuteRefs.length)} of {formatCount(statuteRefsTotal)} statutes.{" "}
                  <Link href={allHref("rule-authority")} prefetch={false}>
                    Show all {formatCount(statuteRefsTotal)}
                  </Link>
                </p>
              ) : null}
            </>
          )}
        </section>

        <section className="section" aria-labelledby="rule-filings">
          <div className="section-head">
            <h2 id="rule-filings">Filings that change it</h2>
            {filingsTotal > 0 ? <span className="note head-count">{plural(filingsTotal, "filing")}</span> : null}
            <RuleSourceLine sources={[reads.filings]} timeZone={jurisdiction.timezone} />
          </div>
          {!reads.filings.asOf ? (
            <p className="empty">{`The ${registerName(jurisdiction.abbr)} filings for ${place} are not loaded yet.`}</p>
          ) : filings.length === 0 ? (
            <p className="empty">No rule filings on file change this {levelWord.toLowerCase()}.</p>
          ) : (
            <>
              <div className="scroll-x">
                <table className="t stack rules-table">
                  <thead>
                    <tr>
                      <th>Filing</th>
                      <th>Kind</th>
                      <th>Title</th>
                      <th>Agency</th>
                      <th>Filed</th>
                      <th>Changes</th>
                    </tr>
                  </thead>
                  <tbody>
                    {filings.map((f) => (
                      <tr key={f.id}>
                        <td data-label="Filing" className="nowrap">
                          <Link href={ruleFilingPath(f.id)} prefetch={false}>
                            {f.documentNumber}
                          </Link>
                        </td>
                        <td data-label="Kind">
                          <KindLabel kind={f.kind} abbr={jurisdiction.abbr} action={f.action} />
                        </td>
                        <td data-label="Title">
                          <Link href={ruleFilingPath(f.id)} prefetch={false}>
                            {f.title ?? f.sourceKind}
                          </Link>
                        </td>
                        <td data-label="Agency">
                          {f.agencyId && f.agencyName ? (
                            <Link href={ruleAgencyPath(f.agencyId)} prefetch={false}>
                              {naturalAgencyName(f.agencyName)}
                            </Link>
                          ) : (
                            <span className="muted">Not listed</span>
                          )}
                        </td>
                        <td data-label="Filed" className="nowrap">
                          {f.filedOn ? formatDate(f.filedOn) : <span className="muted">Not stated</span>}
                        </td>
                        <td data-label="Changes">
                          {f.actions.map(actionLabel).join(", ")}
                          {f.sectionCites.length > 0 ? (
                            <span className="note block">{f.sectionCites.join(", ")}</span>
                          ) : null}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              {filingsTotal > filings.length ? (
                <p className="note rules-cut">
                  Showing the first {formatCount(filings.length)} of {formatCount(filingsTotal)} filings.{" "}
                  <Link href={allHref("rule-filings")} prefetch={false}>
                    Show all {formatCount(filingsTotal)}
                  </Link>
                </p>
              ) : null}
            </>
          )}
          <p className="note">
            Kind names follow the {registerName(jurisdiction.abbr)}:{" "}
            {kindInfo("preproposal", jurisdiction.abbr).label},{" "}
            {kindInfo("proposed", jurisdiction.abbr).label}, and{" "}
            {kindInfo("final", jurisdiction.abbr).label}.
          </p>
        </section>
      </div>
    </PageShell>
  );
});
