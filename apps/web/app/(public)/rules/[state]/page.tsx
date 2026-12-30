// A jurisdiction's rules root (K-941, decision 0842): the code's titles, the agencies that file
// rules, and the way to open comment periods and new filings. A jurisdiction with no rules loaded
// says so instead of showing an empty code.
import type { Metadata } from "next";
import Link from "next/link";
import { notFound } from "next/navigation";
import * as route from "@/lib/route";
import { sharedRead } from "@/lib/cache";
import { PageShell } from "@/components/PageShell";
import { RuleSourceLine } from "@/components/rules/RuleSourceLine";
import { OutLink } from "@/components/OutLink";
import { loadRuleState } from "@/lib/data/rules";
import { loadRuleViews } from "@/lib/data/ruleViews";
import { RuleViewToolbar, RuleViews, ruleViewQuery } from "@/components/rules/RuleViews";
import { isIncompleteRuleCode, naturalAgencyName, registerName, ruleAgencyPath } from "@/lib/data/rulesKinds";
import { plural } from "@/lib/format";
import { withQuery } from "@/lib/paging";

export const dynamic = "force-dynamic";

type Params = { state: string };

async function load(raw: string) {
  const state = raw.toLowerCase();
  if (!/^[a-z]{2}$/.test(state)) return null;
  return sharedRead(["rules-state", state], (client) => loadRuleState(client, state));
}

export async function generateMetadata({ params }: { params: Promise<Params> }): Promise<Metadata> {
  const raw = (await params).state;
  if (!/^[a-z]{2}$/i.test(raw)) return { title: "Rules not found" };
  const data = await load(raw);
  if (!data) return { title: "Rules not found" };
  return {
    title: data.code ? `${data.code.name}, rules` : `Rules for ${data.jurisdiction.name}`,
    description: data.code
      ? `The ${data.code.name} and the rule filings of ${data.jurisdiction.name}.`
      : `Kestrel has not loaded rules for ${data.jurisdiction.name} yet.`,
  };
}

export default route.public(async function RuleStatePage({
  params,
  searchParams,
}: {
  params: Promise<Params>;
  searchParams?: Promise<Record<string, string | string[] | undefined>>;
}) {
  const raw = (await params).state;
  if (!/^[a-z]{2}$/i.test(raw)) notFound();
  const data = await load(raw);
  if (!data) notFound();
  const { jurisdiction, code, reads, titles, agencies } = data;
  if (!code) {
    return (
      <PageShell
        crumbs={
          <>
            <Link href="/">Kestrel</Link> / <Link href="/rules">Rules</Link> / {jurisdiction.abbr.toUpperCase()}
          </>
        }
        title={jurisdiction.name}
        meta={`Kestrel has not loaded rules for ${jurisdiction.name} yet.`}
      >
        <div className="dash bands">
          <section className="section" aria-labelledby="rules-empty">
            <div className="section-head">
              <h2 id="rules-empty">Rules</h2>
              <RuleSourceLine sources={[reads.code, reads.filings]} timeZone={jurisdiction.timezone} />
            </div>
            <p className="empty">
              Kestrel has not loaded rules for {jurisdiction.name} yet.{" "}
              <Link href="/rules" prefetch={false}>
                Choose another jurisdiction
              </Link>
              .
            </p>
          </section>
        </div>
      </PageShell>
    );
  }
  const { view, parts } = ruleViewQuery((await searchParams) ?? {});
  const views = titles.length
    ? await sharedRead(["rule-views", code.code, "", view], (client) => loadRuleViews(client, code.code, null, view))
    : null;
  return (
    <PageShell
      below={views ? <RuleViewToolbar abbr={jurisdiction.abbr} cite={null} view={view} /> : undefined}
      crumbs={
        <>
          <Link href="/">Kestrel</Link> / <Link href="/rules">Rules</Link> / {jurisdiction.name}
        </>
      }
      eyebrow={code.short}
      title={code.name}
      meta={`${plural(titles.length, "title")} in the ${code.short} for ${jurisdiction.abbr === "us" ? "the United States" : jurisdiction.name}, with the agencies that file rules and the filings that change them.`}
    >
      <div className="dash bands">
        <section className="section" aria-labelledby="rule-titles">
          <div className="section-head">
            <h2 id="rule-titles">Titles</h2>
            <p className="k-src">
              <Link href={withQuery("/rules", { state: jurisdiction.abbr }, {})} prefetch={false}>
                Open comment periods and new filings
              </Link>
            </p>
            <RuleSourceLine sources={[reads.code]} timeZone={jurisdiction.timezone} />
          </div>
          {titles.length === 0 ? (
            <p className="empty">The source lists no titles in the {code.short} yet.</p>
          ) : (
            <RuleViews
              abbr={jurisdiction.abbr}
              cite={null}
              scope={`the ${code.short}`}
              view={view}
              parts={parts}
              data={views!}
              changesHref={withQuery("/rules", { state: jurisdiction.abbr }, {})}
            />
          )}
          <p className="note">
            {isIncompleteRuleCode(code.code) ? "This copy is incomplete: some chapters are missing. " : null}
            The official copy governs.{" "}
            <OutLink href={code.homeUrl}>Read the {code.short} on the official site</OutLink>.
          </p>
        </section>

        <section className="section" aria-labelledby="rule-agencies">
          <div className="section-head">
            <h2 id="rule-agencies">Agencies</h2>
            <RuleSourceLine sources={[reads.filings]} timeZone={jurisdiction.timezone} />
          </div>
          {agencies.length === 0 ? (
            <p className="empty">
              {reads.filings.asOf == null
                ? `The ${registerName(jurisdiction.abbr)} filings for ${jurisdiction.abbr === "us" ? "the United States" : jurisdiction.name} are not loaded yet.`
                : `No agencies with rule filings are on file for ${jurisdiction.name} yet.`}
            </p>
          ) : (
            <ul className="rules-cite-list">
              {agencies.map((a) => (
                <li key={a.id}>
                  <Link href={ruleAgencyPath(a.id)} prefetch={false}>
                    {naturalAgencyName(a.name)}
                  </Link>
                  <span className="note"> {plural(a.filings, "filing")}</span>
                </li>
              ))}
            </ul>
          )}
        </section>
      </div>
    </PageShell>
  );
});
