// /statutes (K-1232, decision 1000): the statutes as a feed of their own, laid out as /rules is. Every
// code Kestrel has loaded, then the newest bills that change the law, across every legislature or in
// one. A code's own page (/law/[state]) keeps its Treemap, Icicle, Outline and Web views.
import type { Metadata } from "next";
import Link from "next/link";
import * as route from "@/lib/route";
import { sharedRead } from "@/lib/cache";
import { PageShell } from "@/components/PageShell";
import { OutLink } from "@/components/OutLink";
import { Pager } from "@/components/Pager";
import { SourceLine } from "@/components/SourceLine";
import { StatuteBills } from "@/components/Statutes";
import { StatutesFilters } from "@/components/StatutesFilters";
import { INCOMPLETE_CODES } from "@/lib/data/lawHub";
import { withPublic } from "@/lib/data/public";
import { statuteItems } from "@/lib/data/statuteSearch";
import { loadStatutesFeed } from "@/lib/data/statutesFeed";
import { ACROSS_LEGISLATURES_ZONE, formatAsOf, formatCount, plural } from "@/lib/format";
import { rangeSummary } from "@/lib/paging";
import { MIN_QUERY } from "@/lib/search";
import { parseStatutesFilters, statutesHref } from "@/lib/statutes/feed";
import { STATUTE_VIEWS, VIEW_LABELS, lawViewHref } from "@/lib/statutes/views";

export const dynamic = "force-dynamic";

export const metadata: Metadata = {
  title: "Statutes",
  description: "Current state codes and the U.S. Code, with the newest bills that change the law.",
};

const FOUND = 20;

export default route.public(async function StatutesPage({ searchParams }: { searchParams?: Promise<Record<string, string | string[] | undefined>> } = {}) {
  const f = parseStatutesFilters((await searchParams) ?? {});
  const searched = f.q.length >= MIN_QUERY;
  const [feed, found] = await Promise.all([
    sharedRead(["statutes-feed", f.state, f.session, f.after], (client) => loadStatutesFeed(client, f)),
    searched ? withPublic((client) => statuteItems(client, f.q, f.state ?? undefined, FOUND + 1)) : [],
  ]);
  const { codes, code, missing, sessions, session, bills, more, total } = feed;
  const places = new Map(codes.map((c) => [c.abbr, c.place]));
  const incomplete = INCOMPLETE_CODES.filter((c) => !places.has(c.abbr));
  const zone = code?.timeZone ?? ACROSS_LEGISLATURES_ZONE;
  const shownCodes = code ? [code] : codes;
  const sentence = f.q
    ? !searched
      ? "Enter at least two characters."
      : found.length === 0
        ? "No code or section matches. Try a citation or another heading."
        : found.length > FOUND
          ? `The first ${FOUND} matches. Narrow your search to see others.`
          : `${plural(found.length, "match", "matches")}.`
    : missing
      ? `Kestrel has not loaded a full code for ${missing.name} yet.`
      : code
        ? `${formatCount(total ?? 0)} ${total === 1 ? "bill changes" : "bills change"} the ${code.name}${session ? ` in ${session.name}` : ""}.`
        : `Statutes from ${plural(codes.length, "code")}.`;
  const last = bills.at(-1);
  return (
    <PageShell
      crumbs={
        <>
          <Link href="/">Kestrel</Link> / Statutes
        </>
      }
      title="Statutes"
      meta="Current state codes and the U.S. Code, as the official sources publish them, with the newest bills that change the law."
    >
      {codes.length === 0 ? (
        <p className="empty">No statutes are loaded yet.</p>
      ) : (
        <StatutesFilters
          filters={f}
          jurisdictions={codes.map((c) => ({ value: c.abbr, label: c.place }))}
          sessions={code ? sessions.map((s) => ({ value: s.identifier, label: s.name })) : null}
          sentence={sentence}
          browse={code ? { href: `/law/${code.abbr}`, label: `Browse ${code.short}` } : f.q || missing ? null : { href: "#bills", label: "Newest bills" }}
        >
          {f.q ? (
            found.length > 0 ? (
              <section className="section" aria-labelledby="statutes-found-h">
                <div className="section-head">
                  <h2 id="statutes-found-h">Matching codes and sections</h2>
                  <SourceLine sources={shownCodes.map((c) => c.read)} timeZone={zone} />
                </div>
                <ul className="plain-list law-search-results">
                  {found.slice(0, FOUND).map((item) => (
                    <li key={item.id}>
                      <Link href={item.href} prefetch={false}>
                        {item.number ? <span className="bill-no">{item.number}</span> : null} {item.title}
                      </Link>{" "}
                      <span className="note">{item.context}</span>
                    </li>
                  ))}
                </ul>
              </section>
            ) : null
          ) : missing ? (
            <p className="empty">
              {missing.official ? <><OutLink href={missing.official}>Read the official copy</OutLink>, or choose another legislature.</> : "Choose another legislature."}
            </p>
          ) : (
            <>
              <section className="section" aria-labelledby="statute-codes-h">
                <div className="section-head">
                  <h2 id="statute-codes-h">{code ? "Code" : "Codes"}</h2>
                  <SourceLine sources={shownCodes.map((c) => c.read)} timeZone={zone} />
                </div>
                <div className="scroll-x">
                  <table className="t stack rules-table">
                    <thead>
                      <tr>
                        <th scope="col">Legislature</th>
                        <th scope="col">Code</th>
                        <th scope="col" className="num">Sections</th>
                        <th scope="col">As of</th>
                      </tr>
                    </thead>
                    <tbody>
                      {shownCodes.map((c) => (
                        <tr key={c.abbr}>
                          <td>
                            {code ? c.place : (
                              <Link href={statutesHref({ state: c.abbr, session: null, q: "" })} scroll={false} data-keep-scroll="" prefetch={false}>
                                {c.place}
                              </Link>
                            )}
                          </td>
                          <td data-label="Code">
                            <Link href={`/law/${c.abbr}`} prefetch={false}>{c.name}</Link>
                          </td>
                          <td className="num" data-label="Sections">{formatCount(c.sections)}</td>
                          <td data-label="As of">{c.read.asOf ? formatAsOf(c.read.asOf, c.timeZone) : "Not recorded"}</td>
                        </tr>
                      ))}
                      {code ? null : incomplete.map((c) => (
                        <tr key={c.abbr}>
                          <td>{c.name.split(" ")[0]}</td>
                          <td data-label="Code">{c.name}, <OutLink href={c.official}>official copy</OutLink></td>
                          <td className="num" data-label="Sections">Incomplete</td>
                          <td data-label="As of">Not finished</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
                {code ? (
                  <div className="row statute-ways">
                    <span className="note">Read it as</span>
                    {STATUTE_VIEWS.map((v) => (
                      <Link key={v} className="btn small" href={lawViewHref(code.abbr, null, v)} prefetch={false}>
                        {v === "treemap" ? "Treemap" : VIEW_LABELS[v]}
                      </Link>
                    ))}
                  </div>
                ) : null}
              </section>

              <section className="section" id="bills" aria-labelledby="statute-bills-h">
                <div className="section-head">
                  <h2 id="statute-bills-h">Newest bills that change the law</h2>
                  {total ? <span className="note head-count">{plural(total, "bill")}</span> : null}
                </div>
                {bills.length === 0 ? (
                  <p className="empty">{code ? `No bill on file changes the ${code.short}${session ? " in this session" : ""}.` : "No bills that change the law are on file yet."}</p>
                ) : (
                  <>
                    <StatuteBills bills={bills} abbr={code?.abbr ?? ""} places={code ? undefined : places} />
                    <Pager
                      summary={rangeSummary({ one: "Bill", many: "Bills" }, f.start, bills.length, total)}
                      firstHref={f.after ? statutesHref(f) : null}
                      nextHref={more && last ? statutesHref(f, { after: last.billId, n: f.start + bills.length }) : null}
                      nextLabel="Next 50 bills"
                    />
                  </>
                )}
              </section>
            </>
          )}
        </StatutesFilters>
      )}
    </PageShell>
  );
});
