// Who is behind a topic's bills (K-1072, decision 0936): the first sponsor's party in each
// legislature, the legislators and organizations on the most bills, and the testimony, bill by bill.
// Each part has its own read and its own placeholder (K-1074). It counts every session Kestrel holds and says so, because the filters above do not reach it.
import Link from "next/link";
import { Suspense, type ReactNode } from "react";
import { TopicLoading } from "@/components/topics/TopicLoading";
import type { PartyRow } from "@/lib/data/topicPeople";
import type { PeopleReads } from "@/lib/topics/reads";
import { TopicStatesMap } from "@/components/topics/TopicStatesMap";
import { tilesUrl } from "@/lib/map/tiles";
import { leanGroups, leanOf, type LeanKey } from "@/lib/topics/lean";
import { formatCount, plural } from "@/lib/format";
import { orgHref } from "@/lib/data/lobbyingLabels";
import { TOPIC_PLACES } from "@/lib/topicAlertKinds";
import { billsListHref, statePanelHref, type TopicAddress } from "@/lib/topics/address";
import { joinNames } from "@/lib/topics/display";
import "./topics.css";

const ROWS = 10;
/** Under this many bills with a known party, the split is told in numbers alone (design spec). */
const MIN_BAR = 20;

const place = (abbr: string) => TOPIC_PLACES[abbr] ?? abbr.toUpperCase();
const sumLaw = (rows: readonly PartyRow[], key: "law" | "demLaw" | "repLaw") => rows.reduce((n, row) => n + row[key], 0);
const letter = (party: string | null) => (party ? ` (${party.startsWith("Democrat") ? "D" : party.startsWith("Republican") ? "R" : party})` : "");
const sum = (rows: readonly PartyRow[], key: "dem" | "rep" | "other" | "unknown") => rows.reduce((n, row) => n + row[key], 0);

function PartyTable({ rows, addr }: { rows: PartyRow[]; addr: TopicAddress }) {
  return (
    <div className="box scroll-x topic-table-wrap">
      <table className="t k-tbl stack">
        <thead>
          <tr>
            <th scope="col">Legislature</th>
            <th scope="col" className="num">Democratic</th>
            <th scope="col" className="num">Republican</th>
            <th scope="col" className="num">Other</th>
            <th scope="col" className="num">Party not known</th>
            <th scope="col" className="num">Became law</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((r) => (
            <tr key={r.abbr}>
              <td data-label=""><Link href={statePanelHref(addr, r.abbr)} prefetch={false}>{r.name}</Link></td>
              <td data-label="Democratic" className="num">{formatCount(r.dem)}</td>
              <td data-label="Republican" className="num">{formatCount(r.rep)}</td>
              <td data-label="Other" className="num">{formatCount(r.other)}</td>
              <td data-label="Party not known" className="num">{formatCount(r.unknown)}</td>
              <td data-label="Became law" className="num">{formatCount(r.law)}{r.demLaw + r.repLaw > 0 ? <span className="muted">{` (${formatCount(r.demLaw)} D, ${formatCount(r.repLaw)} R)`}</span> : null}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

/** The legislatures alike and unlike in which party sponsors the topic's bills: the sentence, the map, the groups. */
function Lean({ rows, addr }: { rows: PartyRow[]; addr: TopicAddress }) {
  const groups = leanGroups(rows);
  const of = (...keys: LeanKey[]) => groups.filter((g) => keys.includes(g.lean.key)).reduce((n, g) => n + g.rows.length, 0);
  const [dem, rep, even, few] = [of("dem", "dem-some"), of("rep", "rep-some"), of("even"), of("few")];
  const [law, demLaw, repLaw] = [sumLaw(rows, "law"), sumLaw(rows, "demLaw"), sumLaw(rows, "repLaw")];
  const split = (r: PartyRow) => `${formatCount(r.dem)} Democratic, ${formatCount(r.rep)} Republican`;
  return (
    <>
      <p className="topic-verdict">
        Democrats sponsor more of these bills in <strong>{plural(dem, "legislature")}</strong>, Republicans in <strong>{formatCount(rep)}</strong>
        {even ? `, and ${formatCount(even)} ${even === 1 ? "is" : "are"} close to even` : null}
        {few ? `. ${formatCount(few)} ${few === 1 ? "has" : "have"} too few bills to tell` : null}.
        {law ? ` Of the ${plural(law, "bill")} that became law, Democrats sponsored ${formatCount(demLaw)} and Republicans ${formatCount(repLaw)}.` : null}
      </p>
      <p className="note">
        This counts each bill by its first sponsor&apos;s party. It does not say which way a bill goes, and the party that controls a legislature passes more of its own.
      </p>
      <TopicStatesMap
        tilesUrl={tilesUrl()}
        title="First sponsors"
        label="Which party sponsors more of these bills in each state. The lists after the map give the same answers."
        states={rows.filter((r) => r.abbr !== "us").map((r) => {
          const lean = leanOf(r);
          return { abbr: r.abbr, name: r.name, value: `${lean.label}: ${split(r)}`, shade: lean.shade, unknown: lean.key === "few", href: statePanelHref(addr, r.abbr) };
        })}
        keys={groups.map(({ lean }) => ({ key: lean.key, label: lean.label, swatch: lean.swatch, noData: lean.key === "few" }))}
        fallback={<p className="note">The map cannot be drawn here. The lists below hold the same answers.</p>}
      />
      <div className="topic-groups">
        {groups.map(({ lean, rows: alike }) => (
          <div key={lean.key} data-lean={lean.key}>
            <h4><i className={`swatch ${lean.swatch}`} aria-hidden="true" />{lean.label} <span className="muted">{alike.length}</span></h4>
            <ul>
              {alike.map((r) => (
                <li key={r.abbr}><Link href={statePanelHref(addr, r.abbr)} prefetch={false}>{r.name}</Link><span>{`${formatCount(r.dem)} D, ${formatCount(r.rep)} R`}</span></li>
              ))}
            </ul>
          </div>
        ))}
      </div>
    </>
  );
}

const Slow = ({ what }: { what: string }) => <p className="empty">{`This topic has too many bills to read ${what} at once. Try narrower words.`}</p>;

async function Orgs({ read }: { read: PeopleReads["orgs"] }) {
  const orgs = await read;
  if (!orgs) return <p className="empty">Lobbying reports could not be read just now.</p>;
  if (orgs.kind === "timeout") return <Slow what="its lobbying reports" />;
  return (
    <>
      {orgs.value.length ? (
        <ol>
          {orgs.value.map((o) => (
            <li key={o.id}>
              <span><Link href={orgHref(o.id)} prefetch={false}>{o.name}</Link><small>{o.places.length > 3 ? plural(o.places.length, "legislature") : joinNames(o.places.map(place))}</small></span>
              <Link href={`${orgHref(o.id)}#bills`} prefetch={false}>{plural(o.bills, "bill")}</Link>
            </li>
          ))}
        </ol>
      ) : <p className="empty">No lobbying report Kestrel holds names one of these bills.</p>}
      <p className="note">Only where lobbying reports name the bill. Lobbying on a bill does not say which side an organization took.</p>
    </>
  );
}

async function Testimony({ read, billBase }: { read: PeopleReads["testimony"]; billBase?: string }) {
  const testimony = await read;
  if (!testimony || (testimony.kind === "ok" && testimony.value.length === 0)) return null;
  return (
    <>
      <h3>Testimony, bill by bill</h3>
      {testimony.kind === "timeout" ? <Slow what="its testimony" /> : (
        <>
          <p className="note">
            Sign-ins at hearings, from the legislatures that publish them. They are not added up: supporting one bill on a topic can mean the opposite of supporting another.
          </p>
          <div className="box scroll-x topic-table-wrap">
            <table className="t k-tbl stack">
              <thead>
                <tr>
                  <th scope="col">Bill</th>
                  <th scope="col" className="num">For</th>
                  <th scope="col" className="num">Against</th>
                  <th scope="col" className="num">Other</th>
                </tr>
              </thead>
              <tbody>
                {testimony.value.map((t) => (
                  <tr key={t.billId}>
                    <td data-label=""><Link href={billBase ? `${billBase}/${t.billId}` : t.path} prefetch={false}>{`${t.abbr.toUpperCase()} ${t.identifier}`}</Link> {t.title}</td>
                    <td data-label="For" className="num">{formatCount(t.pro)}</td>
                    <td data-label="Against" className="num">{formatCount(t.con)}</td>
                    <td data-label="Other" className="num">{formatCount(t.other)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </>
      )}
    </>
  );
}

export async function TopicPeoplePanel({
  reads,
  addr,
  billBase,
  billsListBase,
  sources,
}: {
  reads: PeopleReads;
  addr: TopicAddress;
  billBase?: string;
  billsListBase?: string;
  sources: ReactNode;
}) {
  const read = await reads.sponsors;
  if (read?.kind === "ok" && read.value.parties.length === 0) return null;
  const { parties, sponsors } = read?.kind === "ok" ? read.value : { parties: [], sponsors: [] };
  const [dem, rep, other, unknown] = [sum(parties, "dem"), sum(parties, "rep"), sum(parties, "other"), sum(parties, "unknown")];
  const known = dem + rep + other;
  const list = billsListHref(addr.active.bills, billsListBase);
  return (
    <section className="section panel topic-people" data-in-place="" aria-labelledby="topic-people-title">
      <div className="section-head k-head">
        <h2 id="topic-people-title">Who is behind these bills</h2>
      </div>
      <p className="note">Counts cover every session Kestrel holds, whatever years or chamber are chosen above.</p>

      {read ? <h3>Which party sponsors them</h3> : null}
      {read?.kind === "timeout" ? <Slow what="their sponsors" /> : null}
      {read?.kind === "ok" ? (
        <p>
          {known === 0
            ? "Kestrel does not know the party of any first sponsor here."
            : <><strong>{`${formatCount(dem)} Democratic`}</strong>{`, `}<strong>{`${formatCount(rep)} Republican`}</strong>{other ? `, ${formatCount(other)} other` : ""}{unknown ? `. The party is not known on ${plural(unknown, "bill")}` : ""}.</>}
        </p>
      ) : null}
      {known >= MIN_BAR ? (
        <div className="topic-party-bar" aria-hidden="true">
          {dem ? <i className="party-dem" style={{ flexGrow: dem }} /> : null}
          {rep ? <i className="party-rep" style={{ flexGrow: rep }} /> : null}
          {other ? <i className="party-other" style={{ flexGrow: other }} /> : null}
        </div>
      ) : null}
      {known >= MIN_BAR ? <Lean rows={parties} addr={addr} /> : null}
      {parties.length ? <PartyTable rows={parties.slice(0, ROWS)} addr={addr} /> : null}
      {parties.length > ROWS ? (
        <details className="more topic-rest">
          <summary>{`Show ${parties.length - ROWS} more legislatures`}</summary>
          <PartyTable rows={parties.slice(ROWS)} addr={addr} />
        </details>
      ) : null}

      <div className="topic-people-lists">
        {sponsors.length ? (
          <div>
            <h3>Legislators who sponsor the most</h3>
            <ol>
              {sponsors.map((s) => (
                <li key={`${s.id}${s.abbr}`}>
                  <span><Link href={`/people/${s.id}`} prefetch={false}>{s.name}</Link>{letter(s.party)}<small>{place(s.abbr)}</small></span>
                  <Link href={`${list}&sponsor=${s.id}`} prefetch={false}>{plural(s.bills, "bill")}</Link>
                </li>
              ))}
            </ol>
          </div>
        ) : null}
        <div>
          <h3>Organizations that lobbied on the most</h3>
          <Suspense fallback={<TopicLoading />}><Orgs read={reads.orgs} /></Suspense>
        </div>
      </div>

      <Suspense fallback={<TopicLoading />}><Testimony read={reads.testimony} billBase={billBase} /></Suspense>
      {sources}
    </section>
  );
}
