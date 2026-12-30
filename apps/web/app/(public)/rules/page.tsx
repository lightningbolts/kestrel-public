// /rules (K-941, decision 0842): every legislature's codes and newest filings (AllRules.tsx, K-1049)
// until a reader chooses a jurisdiction, then its open comment periods soonest first,
// upcoming rule hearings, and new filings. Every filter is in the address (agency, stage, title,
// date). One shared read per request (three at most); every panel names its source and as-of time.
import type { Metadata } from "next";
import Link from "next/link";
import * as route from "@/lib/route";
import { sharedRead } from "@/lib/cache";
import { AllRules } from "./AllRules";
import { PageShell } from "@/components/PageShell";
import { More } from "@/components/More";
import { Pager } from "@/components/Pager";
import { RuleSourceLine } from "@/components/rules/RuleSourceLine";
import { RulesFilters } from "@/components/rules/RulesFilters";
import {
  FilingsTable,
  HearingsTable,
  KindKey,
  OpenCommentsTable,
} from "@/components/rules/RuleParts";
import { RULE_FILINGS_PAGE_SIZE, loadRulesIndex } from "@/lib/data/rules";
import {
  FILING_KINDS,
  RULES_PATH,
  hasRulesFilters,
  isIncompleteRuleCode,
  kindInfo,
  kindShowsCode,
  naturalAgencyName,
  parseRulesFilters,
  registerName,
  rulesDayKey,
  rulesPlace,
  rulesQuery,
} from "@/lib/data/rulesKinds";
import { formatCount, plural } from "@/lib/format";
import { rangeSummary, withQuery } from "@/lib/paging";

export const dynamic = "force-dynamic";

export const metadata: Metadata = {
  title: "Rules",
  description:
    "Agency rulemaking, administrative codes, open comment periods, rule hearings, and register filings.",
};

type Search = Record<string, string | string[] | undefined>;

const FIRST_ROWS = 20;

export default route.public(async function RulesIndexPage({
  searchParams,
}: {
  searchParams?: Promise<Search>;
} = {}) {
  const sp = (await searchParams) ?? {};
  const parsed = parseRulesFilters(sp);
  const f = { ...parsed.filters, state: rulesPlace(sp) };
  if (!f.state) return <AllRules parsed={parsed} />;
  const rawAll = Array.isArray(sp.all) ? sp.all[0] : sp.all;
  const all = rawAll === "1";
  const data = await sharedRead(
    [
      "rules-index",
      f.state,
      f.agency ?? "",
      f.stage ?? "",
      f.title,
      f.date ?? "",
      f.bill ?? "",
      f.page,
      all ? "all" : "",
      rulesDayKey(f.state),
    ],
    (client) => loadRulesIndex(client, f, undefined, { all }),
  );
  const {
    codes,
    jurisdiction,
    code,
    timezone,
    reads,
    agencies,
    openComments,
    openCommentsTotal,
    hearings,
    hearingsTotal,
    filings,
    filingsTotal,
    page,
  } = data;
  const state = code?.abbr ?? jurisdiction?.abbr ?? f.state ?? "";
  const place = jurisdiction?.abbr === "us" ? "the United States" : (jurisdiction?.name ?? "this jurisdiction");
  const filingsLoaded = reads.filings.asOf != null;
  const filingsMissing = `The ${registerName(state)} filings for ${place} are not loaded yet.`;
  const clearHref = hasRulesFilters(f)
    ? withQuery(RULES_PATH, { state: state || undefined }, {})
    : null;
  const stages = FILING_KINDS.map((kind) => ({
    value: kind,
    label: `${kindShowsCode(kind, state || "wa") ? `${kindInfo(kind, state || "wa").code} — ` : ""}${kindInfo(kind, state || "wa").label}`,
  }));
  const agencyOptions = agencies.map((a) => ({ value: a.id, label: naturalAgencyName(a.name), help: plural(a.filings, "filing") }));
  const menu = [...new Map(codes.map((c) => [c.abbr, { value: c.abbr, label: c.jurisdictionName }])).values()];
  const filtered = hasRulesFilters(f);
  const sentence = !filingsLoaded
    ? filingsMissing
    : filtered
      ? `${plural(filingsTotal, "filing")} match these filters.`
      : `${plural(filingsTotal, "filing")} on file for ${place}.`;
  const lastPage = Math.max(1, Math.ceil(filingsTotal / RULE_FILINGS_PAGE_SIZE));
  const pageParams = { ...rulesQuery({ ...f, state, page: 1 }), ...(all ? { all: "1" } : {}) };
  const pageHref = (n: number) => withQuery(RULES_PATH, pageParams, { page: n > 1 ? String(n) : null });
  // Another legislature keeps the words and the date, as the menu does; an agency, a stage and a bill are this one's.
  const placeHref = (abbr: string | null) => withQuery(RULES_PATH, { state: abbr ?? undefined, title: f.title || undefined, date: f.date ?? undefined }, {});
  const allHref = (anchor: string) =>
    `${withQuery(RULES_PATH, rulesQuery({ ...f, state, page: 1 }), { all: "1" })}#${anchor}`;
  const cutNote = (shown: number, total: number, noun: string, href: string) =>
    shown < total ? (
      <p className="note rules-cut">
        Showing the first {formatCount(shown)} of {formatCount(total)} {noun}.{" "}
        <Link href={href} prefetch={false}>
          Show all {formatCount(total)}
        </Link>
      </p>
    ) : null;
  const fold = <T,>(rows: T[], render: (rows: T[]) => React.ReactNode, label: (n: number) => string) =>
    rows.length <= FIRST_ROWS ? (
      render(rows)
    ) : (
      <>
        {render(rows.slice(0, FIRST_ROWS))}
        <More label={label(rows.length - FIRST_ROWS)}>{render(rows.slice(FIRST_ROWS))}</More>
      </>
    );

  return (
    <PageShell
      crumbs={
        <>
          <Link href="/">Kestrel</Link> / Rules
        </>
      }
      title="Rules"
      meta="Agency rulemaking: open comment periods, upcoming rule hearings, and new filings from the registers and administrative codes."
    >
      <div className="dash bands">
        <section className="section" aria-labelledby="rules-jurisdiction">
          <div className="section-head">
            <h2 id="rules-jurisdiction">Jurisdiction</h2>
            <RuleSourceLine sources={[reads.code, reads.filings]} timeZone={timezone} />
          </div>
          {codes.length === 0 ? (
            <p className="empty">No rules are loaded yet. Kestrel adds a jurisdiction once its code and register are loaded.</p>
          ) : (
            <ul className="rules-jurisdictions">
              <li>
                <Link href={placeHref(null)} prefetch={false}>
                  All legislatures
                </Link>
              </li>
              {codes.map((c) => (
                <li key={`${c.code}-${c.abbr}`}>
                  <Link
                    href={placeHref(c.abbr)}
                    aria-current={c.abbr === state && code?.code === c.code ? "page" : undefined}
                    prefetch={false}
                  >
                    {c.jurisdictionName}
                  </Link>
                  <span className="note">
                    {" "}
                    {c.name} ({c.short}), {plural(c.sectionCount, "section")}
                    {isIncompleteRuleCode(c.code) ? ". Incomplete: some chapters are missing." : null}
                  </span>
                </li>
              ))}
            </ul>
          )}
          {jurisdiction && !code ? (
            <p className="empty">
              Kestrel has not loaded rules for {jurisdiction.name} yet.
            </p>
          ) : !jurisdiction && f.state ? (
            <p className="empty">Kestrel does not cover that jurisdiction yet.</p>
          ) : null}
        </section>

        {code && jurisdiction ? (
          <RulesFilters
            filters={{ ...f, state: jurisdiction.abbr }}
            jurisdictions={menu}
            agencies={agencyOptions}
            stages={stages}
            typed={parsed.typed}
            errors={parsed.errors}
            clearHref={clearHref}
            sentence={sentence}
            browse={{ href: `/rules/${jurisdiction.abbr}`, label: `Browse ${code.short}` }}
          >

            <section className="section" id="open-comments" aria-labelledby="open-comments-h">
              <div className="section-head">
                <h2 id="open-comments-h">Open comment periods</h2>
                {openCommentsTotal > 0 ? (
                  <span className="note head-count">{plural(openCommentsTotal, "filing")}</span>
                ) : null}
                <RuleSourceLine sources={[reads.filings]} timeZone={timezone} />
              </div>
              {!filingsLoaded ? (
                <p className="empty">{filingsMissing}</p>
              ) : openComments.length === 0 ? (
                <p className="empty">
                  {filtered ? "No open comment periods match these filters." : `No open comment periods for ${place}.`}
                </p>
              ) : (
                <>
                  {fold(openComments, (rows) => <OpenCommentsTable rows={rows} abbr={state} />, (n) =>
                    openCommentsTotal > openComments.length
                      ? `Show ${formatCount(openComments.length)} loaded open comment periods (${formatCount(n)} more)`
                      : `Show all ${formatCount(openCommentsTotal)} open comment periods (${formatCount(n)} more)`,
                  )}
                  {cutNote(openComments.length, openCommentsTotal, "open comment periods", allHref("open-comments"))}
                </>
              )}
            </section>

            <section className="section" id="rule-hearings" aria-labelledby="rule-hearings-h">
              <div className="section-head">
                <h2 id="rule-hearings-h">Upcoming rule hearings</h2>
                {hearingsTotal > 0 ? (
                  <span className="note head-count">{plural(hearingsTotal, "hearing")}</span>
                ) : null}
                <RuleSourceLine sources={[reads.filings]} timeZone={timezone} />
              </div>
              {!filingsLoaded ? (
                <p className="empty">{filingsMissing}</p>
              ) : hearings.length === 0 ? (
                <p className="empty">
                  {filtered ? "No upcoming rule hearings match these filters." : `No upcoming rule hearings for ${place}.`}
                </p>
              ) : (
                <>
                  {fold(hearings, (rows) => <HearingsTable rows={rows} abbr={state} />, (n) =>
                    hearingsTotal > hearings.length
                      ? `Show ${formatCount(hearings.length)} loaded hearings (${formatCount(n)} more)`
                      : `Show all ${formatCount(hearingsTotal)} hearings (${formatCount(n)} more)`,
                  )}
                  {cutNote(hearings.length, hearingsTotal, "hearings", allHref("rule-hearings"))}
                </>
              )}
            </section>

            <section className="section" id="new-filings" aria-labelledby="new-filings-h">
              <div className="section-head">
                <h2 id="new-filings-h">New filings</h2>
                {filingsTotal > 0 ? <span className="note head-count">{plural(filingsTotal, "filing")}</span> : null}
                <RuleSourceLine sources={[reads.filings]} timeZone={timezone} />
              </div>
              {!filingsLoaded ? (
                <p className="empty">{filingsMissing}</p>
              ) : filings.length === 0 ? (
                <p className="empty">No rule filings match these filters.</p>
              ) : (
                <>
                  <FilingsTable rows={filings} abbr={state} />
                  <Pager
                    summary={rangeSummary(
                      { one: "Filing", many: "Filings" },
                      (page - 1) * RULE_FILINGS_PAGE_SIZE + 1,
                      filings.length,
                      filingsTotal,
                    )}
                    firstHref={page > 1 ? pageHref(1) : null}
                    prevHref={page > 1 ? pageHref(page - 1) : null}
                    nextHref={page < lastPage ? pageHref(page + 1) : null}
                  />
                </>
              )}
            </section>

            <section className="section" id="rule-kinds" aria-labelledby="rule-kinds-h">
              <div className="section-head">
                <h2 id="rule-kinds-h">Filing kinds</h2>
                <RuleSourceLine sources={[reads.filings]} timeZone={timezone} />
              </div>
              <details className="more">
                <summary>
                  {state === "wa"
                    ? "Washington State Register kind names"
                    : state === "us"
                      ? "Federal Register document kinds"
                      : "Filing kind names"}
                </summary>
                <KindKey abbr={state} />
              </details>
            </section>
          </RulesFilters>
        ) : null}
      </div>
    </PageShell>
  );
});
