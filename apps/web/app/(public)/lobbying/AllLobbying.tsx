// Every place's lobbying (K-1049, decision 0918): the lobbying page with "All legislatures" chosen, which
// it is until a reader picks one. Each place has a row with its own period, reports, organizations, total
// and read time, and the newest reports of each follow. Nothing is added up across places, and the page
// says why. A period and an issue belong to one place, so those menus wait until one is chosen; a name
// searches every place.
import Link from "next/link";
import { sharedRead } from "@/lib/cache";
import { OutLink } from "@/components/OutLink";
import { nameCase } from "@/lib/nameCase";
import { PageShell } from "@/components/PageShell";
import { LobbyFilters } from "@/components/lobbying/LobbyFilters";
import { LdaNotice, LobbySources, placeZone } from "@/components/lobbying/LobbySource";
import { formatAsOf, formatCount, plural } from "@/lib/format";
import { localDay } from "@/lib/data/rulesKinds";
import { ALL_MATCHES, NEWEST_PER_PLACE, canSearchAll, readAllLobbying, siteName, type AllPlace } from "@/lib/data/lobbyingAll";
import {
  ALL_PLACES,
  amountWords,
  bareWords,
  filingLabel,
  lobbyHref,
  noAmountCell,
  orgHref,
  periodLabel,
  placeOrder,
  rangeTotalLabel,
  totalLabel,
} from "@/lib/data/lobbyingLabels";

/** Raise the number when the shape of what the entry holds changes. */
const KEY = "lobby-all-1";
// The table of places is drawn only with no name typed, so there is no search for its links to keep.
const placeHref = (abbr: string) => lobbyHref({ place: abbr, period: null, issue: null, q: null });

/** A place's total as its own page writes it, and what it counts. */
function totalOf(p: AllPlace): { amount: string; counts: string } {
  if (p.amounts === "none") return { amount: bareWords(p.abbr, siteName(p)).label, counts: "No amounts are given" };
  return {
    amount: amountWords({ exact: p.period.spend, low: p.period.spendLow, high: p.period.spendHigh }, p.abbr === "md" ? "Not published yet" : "None reported"),
    counts: p.abbr === "us" ? "Spent on lobbying, each dollar once" : p.amounts === "range" ? rangeTotalLabel(p.abbr) : totalLabel(p.abbr),
  };
}

export async function AllLobbying({ q }: { q: string | null }) {
  // The same for every reader. The day is in the key, because which period is newest turns with it.
  const data = await sharedRead([KEY, q, localDay("America/New_York")], (client) => readAllLobbying(client, q), {
    pipeline: true,
    snapshot: true,
    // As one place's page: an answer from before any totals does not outlive the first load (K-1005).
    keep: (d) => d.places.length > 0,
  });
  const { places, matches } = data;
  const names = new Map(data.menu.map((p) => [p.abbr, siteName(p)]));
  const sources = <LobbySources sources={places.map((p) => ({ place: p.abbr, name: siteName(p), readAt: p.readAt, adapter: p.adapter }))} />;
  const federal = places.find((p) => p.abbr === "us");
  const sentence = matches
    ? !canSearchAll(q!)
      ? "Type at least 3 letters or digits in a row, or choose one legislature."
      : matches.length === 0
        ? `No organization is named like “${q}”.`
        : `${data.more ? `The first ${ALL_MATCHES} organizations` : plural(matches.length, "organization")} named like “${q}”.`
    : places.length === 0
      ? "No lobbying totals are ready yet."
      : `Lobbying reports from ${plural(places.length, "place")}.`;
  return (
    <PageShell
      crumbs={
        <>
          <Link href="/">Kestrel</Link> / Lobbying
        </>
      }
      title="Lobbying"
      meta="Who reports lobbying, and what their reports say, in each place Kestrel reads."
    >
      <LobbyFilters
        place={ALL_PLACES}
        places={data.menu.map((p) => ({ value: p.abbr, label: siteName(p) }))}
        period={null}
        periodChosen={false}
        periods={[]}
        periodValue={null}
        issue={null}
        issues={[]}
        q={q}
        sentence={sentence}
        clearHref={q ? "/lobbying" : null}
      >
        {matches ? (
          matches.length > 0 ? (
            <section className="section" aria-labelledby="matches-h">
              <div className="section-head">
                <h2 id="matches-h">Organizations</h2>
                {sources}
              </div>
              <div className="scroll-x">
                <table className="t lobby-table stack">
                  <thead>
                    <tr>
                      <th scope="col">Organization</th>
                      <th scope="col">Reports in</th>
                    </tr>
                  </thead>
                  <tbody>
                    {matches.map((m) => (
                      <tr key={m.orgId}>
                        <td>
                          <Link href={orgHref(m.orgId)} prefetch={false}>
                            {nameCase(m.name)}
                          </Link>
                        </td>
                        <td data-label="Reports in">{placeOrder(m.places).join(", ")}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              {data.more ? <p className="note">Type more of the name, or choose one legislature, to see the rest.</p> : null}
            </section>
          ) : null
        ) : places.length === 0 ? (
          <p className="empty">Totals appear here once the first reports are added up.</p>
        ) : (
          <>
            <section className="section" aria-labelledby="places-h">
              <div className="section-head">
                <h2 id="places-h">By legislature</h2>
                {sources}
              </div>
              <p className="note">There is no total for all of them: each place reports different things for a different period.</p>
              <div className="scroll-x">
                <table className="t lobby-table lobby-all stack">
                  <thead>
                    <tr>
                      <th scope="col">Legislature</th>
                      <th scope="col">Period</th>
                      <th scope="col" className="num">
                        Reports
                      </th>
                      <th scope="col" className="num">
                        Organizations
                      </th>
                      <th scope="col" className="num">
                        Total
                      </th>
                      <th scope="col">As of</th>
                    </tr>
                  </thead>
                  <tbody>
                    {places.map((p) => {
                      const total = totalOf(p);
                      return (
                        <tr key={p.id}>
                          <td>
                            <Link href={placeHref(p.abbr)} prefetch={false}>
                              {siteName(p)}
                            </Link>
                          </td>
                          <td data-label="Period">
                            {periodLabel(p.abbr, p.period.start)}
                            {p.period.complete ? null : <span className="note block">In progress</span>}
                          </td>
                          <td className="num" data-label="Reports">
                            {formatCount(p.period.reports)}
                          </td>
                          <td className="num" data-label="Organizations">
                            <Link href={`${placeHref(p.abbr)}#spenders`} prefetch={false}>
                              {formatCount(p.period.orgs)}
                            </Link>
                          </td>
                          <td className="num" data-label="Total">
                            <span className="lobby-all-total">
                              {total.amount}
                              <span className="note block">{total.counts}</span>
                            </span>
                          </td>
                          <td data-label="As of">{p.readAt ? formatAsOf(p.readAt, placeZone(p.abbr)) : "Not recorded"}</td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            </section>
            {data.newest.length > 0 ? (
              <section className="section" aria-labelledby="newest-h">
                <div className="section-head">
                  <h2 id="newest-h">Newest reports</h2>
                  {sources}
                </div>
                <p className="note">Up to {NEWEST_PER_PLACE} from each place&apos;s newest period with reports.</p>
                <div className="scroll-x">
                  <table className="t lobby-table lobby-newest stack">
                    <thead>
                      <tr>
                        <th scope="col">Organization</th>
                        <th scope="col">Legislature</th>
                        <th scope="col">Period</th>
                        <th scope="col">Filed by</th>
                        <th scope="col" className="num">
                          Amount
                        </th>
                      </tr>
                    </thead>
                    <tbody>
                      {data.newest.map((r, i) => {
                        const amount = amountWords({ exact: r.amount, low: r.low, high: r.high }, noAmountCell(r.place));
                        const period = filingLabel(r.place, r.start, r.end, r.low === null ? r.amount : undefined);
                        return (
                          <tr key={`${r.place}-${i}`}>
                            <td>
                              <Link href={orgHref(r.orgId)} prefetch={false}>
                                {nameCase(r.org)}
                              </Link>
                            </td>
                            <td data-label="Legislature">{names.get(r.place)}</td>
                            <td data-label="Period">
                              <OutLink href={r.url} fallback={period}>
                                {period}
                              </OutLink>
                            </td>
                            <td data-label="Filed by">{nameCase(r.filer)}</td>
                            <td className="num" data-label="Amount">
                              {amount}
                            </td>
                          </tr>
                        );
                      })}
                    </tbody>
                  </table>
                </div>
              </section>
            ) : null}
          </>
        )}
        {federal ? <LdaNotice readAt={federal.readAt} /> : null}
      </LobbyFilters>
    </PageShell>
  );
}
