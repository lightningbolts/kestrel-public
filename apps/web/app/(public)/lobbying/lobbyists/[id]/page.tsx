// A lobbyist or firm (K-939, decision 0840): its clients by period, the bills its reports name,
// and its issues. The address is the source's own id, so it never changes between loads:
// /lobbying/lobbyists/pdc-<PDC filer id> (Washington), lda-registrant-<id> (a federal firm, or an
// organization that files for itself), lda-lobbyist-<id> (a federal lobbyist). One shared entry of
// the rollup tables (rule 25).
import type { Metadata } from "next";
import { noPositionNote } from "@/lib/data/lobbyingLabels";
import Link from "next/link";
import { notFound } from "next/navigation";
import * as route from "@/lib/route";
import { nameCase } from "@/lib/nameCase";
import { PageShell } from "@/components/PageShell";
import { FollowButton } from "@/lib/workspace-slots/client";
import { ShareButton } from "@/lib/workspace-slots/client";
import { followProps } from "@/lib/workspace-slots/server";
import { LdaNotice, LobbySource } from "@/components/lobbying/LobbySource";
import { ReportedPositions } from "@/components/lobbying/ReportedPositions";
import { LobbyPager, pageOf, type PageSearch } from "@/components/lobbying/LobbyPaging";
import { formatCount, plural } from "@/lib/format";
import { loadLobbyFiler } from "@/lib/data/lobbyingLoads";
import {
  FILER_BILLS_SHOWN,
  LOBBY_PLACES,
  NO_AMOUNT_HERE,
  REGISTRATION_NOTE,
  bareWords,
  amountIsExpenses,
  amountNote,
  amountWords,
  filerAmountHead,
  filerHref,
  filerKindLabel,
  orgHref,
  parseFilerKey,
  periodLabel,
  noAmounts,
  HALF_YEAR_NOTE,
  noAmountCell,
  BILLS_NOT_COUNTED,
  noBillsNote,
  countNouns,
  reportNouns,
  showsFilerId,
  spendingNotes,
  type FilerPeriod,
  type LobbyFiler,
} from "@/lib/data/lobbyingPublic";
import { capitalizeFirst } from "@/lib/sources";

export const dynamic = "force-dynamic";

type Params = { params: Promise<{ id: string }>; searchParams?: Promise<PageSearch> };

const PAGES = ["periods", "bills"] as const;

async function load(raw: string): Promise<LobbyFiler | null> {
  let key: string;
  try {
    key = decodeURIComponent(raw);
  } catch {
    return null;
  }
  if (!parseFilerKey(key)) return null;
  return loadLobbyFiler(key);
}

export async function generateMetadata({ params }: Params): Promise<Metadata> {
  const data = await load((await params).id);
  return { title: data ? `${nameCase(data.name)}: lobbying` : "Lobbyist not found" };
}

/** Periods to a page: each holds its clients, so a page is six of them. */
const PERIODS_SHOWN = 6;
const BILL_ROWS = 25;

export default route.public(async function LobbyFilerPage({ params, searchParams }: Params) {
  const sp = (await searchParams) ?? {};
  const { id } = await params;
  const data = await load(id);
  if (!data) notFound();
  const place = data.place;
  const source = data.sources.find((x) => x.j === place);
  const readAt = source?.readAt ?? null;
  const src = <LobbySource place={place} readAt={readAt} adapter={source?.adapter} />;
  const path = `/lobbying/lobbyists/${encodeURIComponent(data.key)}`;
  const periodSlice = pageOf(data.periods, sp, "periods", PERIODS_SHOWN);
  const billSlice = pageOf(data.bills, sp, "bills", BILL_ROWS);
  const lobbyist = data.kind === "lda-lobbyist";
  // A place of registrations has no amounts, and one whose reports name no bill has none to list (K-978).
  // Neither is known until its first totals are written: then this filer's own rows decide.
  const registrations = source?.registrations === true;
  // A place that reports what was spent, and no pay: the amount of a row is its expenses (K-1005).
  const expensesOnly = amountIsExpenses(place);
  const showAmounts = expensesOnly ? data.periods.some((p) => p.expenses !== null) : !noAmounts(
    source ? source.registrations : undefined,
    data.periods.map((p) => ({ exact: p.compensation, low: p.compensationLow, noAmount: p.noAmount, reports: p.reports })),
  );
  const noBillsWords = source?.namesBills === false ? noBillsNote([{ abbr: place, name: data.placeName }]) : data.periods.length > 0 && data.periods.every((p) => p.bills === null) ? BILLS_NOT_COUNTED : `No ${countNouns(place, "report").one} names a bill Kestrel holds`;
  const firmPay = !(place in LOBBY_PLACES) && data.periods.some((p) => p.clientList.some((c) => c.sub));
  const stated = data.bills.some((b) => b.positions?.length);
  const amountHead = lobbyist ? "Through" : filerAmountHead(place);
  const counted = reportNouns(place);
  // A count's head: "Reports", or what the place's rows are.
  const named = countNouns(place, "report");
  const countHead = capitalizeFirst(named.many);
  const showId = showsFilerId(place);
  const span =
    data.firstPeriod === data.lastPeriod
      ? periodLabel(place, data.firstPeriod)
      : `${periodLabel(place, data.firstPeriod)} to ${periodLabel(place, data.lastPeriod)}`;

  const periodTable = (rows: FilerPeriod[]) => (
    <div className="scroll-x">
      <table className="t lobby-table lobby-clients stack">
        <thead>
          <tr>
            <th scope="col">{place === "us" ? "Quarter" : "Year"}</th>
            <th scope="col">Client</th>
            {showAmounts ? (
              <th scope="col" className={lobbyist ? undefined : "num"}>
                {amountHead}
              </th>
            ) : null}
          </tr>
        </thead>
        {rows.map((p) => (
          <tbody key={p.start}>
            {p.clientList.map((c, i) => (
              <tr key={`${p.start}-${c.orgId ?? c.name}-${i}`} className={i === 0 ? "lobby-group" : undefined}>
                {i === 0 ? (
                  <th scope="rowgroup" rowSpan={p.clientList.length} className="lobby-period">
                    {periodLabel(place, p.start)}
                    {!lobbyist && (p.compensation !== null || p.compensationLow !== null) ? (
                      <span className="note">{amountWords({ exact: p.compensation, low: p.compensationLow, high: p.compensationHigh })} in all</span>
                    ) : null}
                    {showAmounts && p.noAmount ? <span className="note">{amountNote({ exact: p.compensation, low: p.compensationLow }, p.noAmount, place)}</span> : null}
                  </th>
                ) : null}
                <td>
                  {c.orgId && !c.own ? (
                    <Link href={orgHref(c.orgId)} prefetch={false}>
                      {nameCase(c.name)}
                    </Link>
                  ) : (
                    nameCase(c.name)
                  )}
                  {c.own ? <span className="note">{expensesOnly ? ", what the lobbyist spent" : ", own funds"}</span> : c.sub ? <span className="note">, subcontracted</span> : null}
                </td>
                {showAmounts ? (
                <td className={lobbyist ? undefined : "num"} data-label={amountHead}>
                  {lobbyist ? (
                    c.viaKey ? (
                      <Link href={filerHref(c.viaKey)} prefetch={false}>
                        {nameCase(c.via ?? "")}
                      </Link>
                    ) : (
                      nameCase(c.via ?? "")
                    )
                  ) : expensesOnly ? (
                    <>
                      {amountWords({ exact: c.expenses }, noAmountCell(place))}
                      {c.expenses !== null && data.halfYear === p.start ? <span className="note block">{HALF_YEAR_NOTE}</span> : null}
                    </>
                  ) : c.own ? (
                    amountWords({ exact: c.expenses }, "None")
                  ) : place === "ky" && c.amount === null && c.expenses !== null ? (
                    // A Kentucky employer's own report states its expenses and no pay (decision 0948).
                    `${amountWords({ exact: c.expenses })} in its own expenses`
                  ) : (
                    // With no expenses either, the row is a registration where the place has them (North Carolina).
                    amountWords({ exact: c.amount, low: c.low, high: c.high }, c.expenses === null ? noAmountCell(place) : undefined)
                  )}
                </td>
                ) : null}
              </tr>
            ))}
          </tbody>
        ))}
      </table>
    </div>
  );

  const follow = await followProps({ kind: "lobbyist", target: decodeURIComponent(id) }, `/lobbying/lobbyists/${id}`);
  return (
    <PageShell
      subjectId={data.key}
      crumbs={
        <>
          <Link href="/">Kestrel</Link> / <Link href={`/lobbying?j=${place}`}>Lobbying</Link> / {nameCase(data.name)}
        </>
      }
      eyebrow={[filerKindLabel(data.kind, data.placeName, place), span]}
      title={nameCase(data.name)}
      actions={
        <>
          <FollowButton small {...follow} name={nameCase(data.name)} />
          <Link className="btn small" href={`/connections?kind=lobbyist&id=${encodeURIComponent(data.key)}`} prefetch={false}>
            See connections
          </Link>
          <ShareButton
            small
            target={{
              type: "lobbyist",
              id: data.key,
              url: `/lobbying/lobbyists/${id}`,
              title: nameCase(data.name),
              jurisdiction: data.placeName,
            }}
          />
        </>
      }
      meta={`${plural(data.reports, counted.one, counted.many)}${data.billCount ? ` naming ${plural(data.billCount, "bill")}` : ""}${showId ? `, ${data.kind === "pdc" ? "PDC id" : data.kind === "state" ? "filer id" : "LDA id"} ${data.sourceId}` : ""}.`}
    >
      <div className="dash bands">
        <section className="section" aria-labelledby="facts-h">
          <div className="section-head">
            <h2 id="facts-h">{filerKindLabel(data.kind, data.placeName, place)}</h2>
            {src}
          </div>
          <dl className="facts">
            <dt>Name</dt>
            <dd>{nameCase(data.name)}</dd>
            <dt>Kind</dt>
            <dd>{filerKindLabel(data.kind, data.placeName, place)}</dd>
            {showId ? (
              <>
                <dt>{data.kind === "pdc" ? "PDC id" : data.kind === "state" ? "Filer id" : "LDA id"}</dt>
                <dd>{data.sourceId}</dd>
              </>
            ) : null}
            <dt>Reporting</dt>
            <dd>{span}</dd>
            <dt>{expensesOnly ? "Filings" : countHead}</dt>
            <dd>{plural(data.reports, counted.one, counted.many)}</dd>
            <dt>Bills</dt>
            <dd>{data.billCount > 0 ? <a href="#bills">{plural(data.billCount, "bill")} named in its {named.many}</a> : noBillsWords}</dd>
            <dt>Connections</dt>
            <dd>
              <Link href={`/connections?kind=lobbyist&id=${encodeURIComponent(data.key)}`} prefetch={false}>
                Who it is connected to
              </Link>
            </dd>
          </dl>
        </section>

        <section className="section" id="clients" aria-labelledby="clients-h">
          <div className="section-head">
            <h2 id="clients-h">Clients by period</h2>
            {src}
          </div>
          {data.periods.length === 0 ? (
            <p className="empty">No {named.one} lists a client.</p>
          ) : (
            <>
              {periodTable(periodSlice.rows)}
              <LobbyPager
                path={path}
                sp={sp}
                keys={PAGES}
                param="periods"
                anchor="clients"
                noun={place === "us" ? { one: "Quarter", many: "Quarters" } : { one: "Year", many: "Years" }}
                slice={periodSlice}
                total={data.periods.length}
              />
            </>
          )}
          {registrations ? (
            <p className="note">{bareWords(place, data.placeName).label}. {bareWords(place, data.placeName).note}</p>
          ) : !showAmounts ? (
            <p className="note">{expensesOnly ? REGISTRATION_NOTE : NO_AMOUNT_HERE}</p>
          ) : expensesOnly ? (
            <p className="note">{spendingNotes(place).total} {REGISTRATION_NOTE}</p>
          ) : firmPay ? (
            <p className="note">Compensation as reported. Pay from a lobbying firm to its own people is marked subcontracted: it is not counted in any organization&apos;s total, because the clients&apos; payments to the firm already are.</p>
          ) : place === "wa" ? (
            <p className="note">Compensation as the lobbyist reported it. A subcontracted lobbyist&apos;s pay is also inside the firm&apos;s, so the organization&apos;s page counts it once.</p>
          ) : lobbyist ? (
            <p className="note">Federal reports give income by firm, not by lobbyist, so the firm&apos;s page carries the amounts.</p>
          ) : null}
        </section>

        <section className="section" id="bills" aria-labelledby="bills-h">
          <div className="section-head">
            <h2 id="bills-h">Bills its {named.many} name</h2>
            {data.billCount > FILER_BILLS_SHOWN ? <span className="k-src">The newest {FILER_BILLS_SHOWN} of {formatCount(data.billCount)}</span> : null}
            {src}
          </div>
          {data.bills.length === 0 ? (
            <p className="empty">{noBillsWords}.</p>
          ) : (
            <>
              <p className="note">{stated ? `A position is shown as this lobbyist's or firm's ${named.many} state it.` : noPositionNote([place], "the bills listed here", "A report names the bills lobbied on. It does not say for or against.")}</p>
              <div className="scroll-x">
                {/* "Newest declaration" is wider than the shared label column on a phone. */}
                <table className={`t lobby-table stack${named.one.length > 8 ? " lobby-wide" : ""}`}>
                  <thead>
                    <tr>
                      <th scope="col">Bill</th>
                      <th scope="col">Title</th>
                      {stated ? <th scope="col">Position</th> : null}
                      <th scope="col">Newest {named.one}</th>
                      <th scope="col" className="num">
                        {countHead}
                      </th>
                    </tr>
                  </thead>
                  <tbody>
                    {billSlice.rows.map((b) => (
                      <tr key={b.billId}>
                        <td className="nowrap">
                          <Link className="bill-no" href={b.path} prefetch={false}>
                            {b.identifier}
                          </Link>
                        </td>
                        <td data-label="Title">{b.title}</td>
                        {stated ? (
                          <td data-label="Position">
                            <ReportedPositions positions={b.positions} />
                          </td>
                        ) : null}
                        <td data-label={`Newest ${named.one}`}>{periodLabel(place, b.last)}</td>
                        <td className="num" data-label={countHead}>
                          {formatCount(b.reports)}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              <LobbyPager
                path={path}
                sp={sp}
                keys={PAGES}
                param="bills"
                anchor="bills"
                noun={{ one: "Bill", many: "Bills" }}
                slice={billSlice}
                total={data.bills.length}
              />
            </>
          )}
        </section>

        <section className="section" aria-labelledby="issues-h">
          <div className="section-head">
            <h2 id="issues-h">Issues</h2>
            {src}
          </div>
          {data.issues.length === 0 ? (
            <p className="empty">No report names an issue.</p>
          ) : (
            <ul className="lobby-list lobby-cols">
              {data.issues.map((i) => (
                <li key={i.code}>
                  <Link href={`/lobbying?j=${place}&issue=${encodeURIComponent(i.code)}`} prefetch={false}>
                    {i.label}
                  </Link>{" "}
                  <span className="note">{plural(i.reports, named.one)}</span>
                </li>
              ))}
            </ul>
          )}
          {data.positions.length > 0 ? (
            <>
              <h3 className="lobby-h3">Covered positions disclosed</h3>
              <ul className="lobby-list">
                {data.positions.map((x) => (
                  <li key={x}>{x}</li>
                ))}
              </ul>
            </>
          ) : null}
          {place === "us" ? <LdaNotice readAt={readAt} /> : place !== "wa" ? null : <p className="note">Lobbying records from {LOBBY_PLACES.wa!.source}.</p>}
        </section>
      </div>
    </PageShell>
  );
});
