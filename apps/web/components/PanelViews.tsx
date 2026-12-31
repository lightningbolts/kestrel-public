// What the side panel shows for each kind of page (design spec section 4, decision 0042): the head
// of the full page and its first few rows, read from the same data the full page uses. Each
// section names its source and as-of time, and its links open the next record in the panel.
import Link from "next/link";
import type { ReactNode } from "react";
import type { Action, CastCount, Vote } from "@/lib/data/bills";
import type { loadBill, loadCommittee, loadPerson, loadPersonVotes } from "@/lib/data/pageLoads";
import type { billPage } from "@/lib/data/billPage";
import { districtLabel, yearsSince } from "@/lib/data/people";
import { formatCount, formatDate, formerTitle, plural, sponsorRole } from "@/lib/format";
import { partyKey } from "@/lib/party";
import type { Stage } from "@/lib/stages";
import { tally } from "@/lib/votes";
import { roleWord } from "./MemberCard";
import { PersonName } from "./PersonName";
import { PositionText } from "@/lib/workspace-slots/server";
import { SourceLine } from "./SourceLine";
import { StageBar } from "./StageBar";
import { resultWord } from "./VotePanel";
import { VoteMark } from "./Votes";

/** What a panel loader hands the panel frame. */
export type PanelContent = { title: string; eyebrow?: ReactNode | ReactNode[]; body: ReactNode };

const ROWS = 5;

function PanelSection({ title, note, children }: { title: string; note?: ReactNode; children: ReactNode }) {
  return (
    <section className="panel-section">
      <div className="section-head">
        <h3>{title}</h3>
        {note ? <span className="note">{note}</span> : null}
      </div>
      {children}
    </section>
  );
}

/** "Showing 5 of 31." under a shortened list, so no list stops without saying so. */
function More({ shown, total, href, what }: { shown: number; total: number; href: string; what: string }) {
  if (total <= shown) return null;
  return (
    <p className="note mt-2">
      Showing {formatCount(shown)} of {formatCount(total)}.{" "}
      <Link href={href} data-no-panel>
        See all {what} on the full page
      </Link>
      .
    </p>
  );
}

type Person = NonNullable<Awaited<ReturnType<typeof loadPerson>>> & Awaited<ReturnType<typeof loadPersonVotes>>;

export function personPanel(id: string, data: Person): PanelContent {
  const { m, committees, votes, bills, billTotal, billSources, voteSources, committeeSources, lastRead, sponsorsMissing } = data;
  const role = m.kind === "us-senate" ? "U.S. Senator" : m.kind === "congress" ? "U.S. Representative" : m.memberTitle;
  const years = yearsSince(m.since);
  const href = `/people/${id}`;
  // The same former-member rules as the full page (finding F15).
  const heading = m.name.replace(/\s*\((?:Deceased|Died)\)\s*$/i, "");
  const deceased = /\((?:Deceased|Died)\)\s*$/i.test(m.name) || /\b(?:deceased|died)\b/i.test(m.title ?? "");
  const where = districtLabel(m);
  return {
    title: heading,
    eyebrow: [m.current || m.upcoming ? role : formerTitle(role), m.chamberName],
    body: (
      <>
        <p className="meta mt-0">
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
        </p>
        <SourceLine sources={[{ adapter: m.adapter, asOf: m.asOf }]} timeZone={m.timeZone} />
        <PanelSection title="Committees">
          {committees.length === 0 ? (
            <p className="note">No committee seats are recorded.</p>
          ) : (
            <ul className="plain-list panel-list">
              {committees.map((c) => (
                <li key={c.committeeId}>
                  <Link href={`/committees/${c.committeeId}`}>{c.name}</Link>
                  <span className="note">, {roleWord(c.role).toLowerCase()}</span>
                </li>
              ))}
            </ul>
          )}
          <SourceLine sources={committeeSources} fallback={lastRead} timeZone={m.timeZone} />
        </PanelSection>
        <PanelSection title="Recent votes">
          {votes.length === 0 ? (
            <p className="note">No votes are recorded yet.</p>
          ) : (
            <ul className="plain-list panel-list">
              {votes.slice(0, ROWS).map((v) => (
                <li key={v.voteId}>
                  <VoteMark position={v.position} />{" "}
                  {v.billPath ? (
                    <Link className="bill-no" href={v.billPath}>
                      {v.billIdentifier}
                    </Link>
                  ) : null}{" "}
                  <Link href={`/votes/${v.voteId}`}>{v.motion}</Link>
                  <div className="note">{formatDate(v.votedOn)}</div>
                </li>
              ))}
            </ul>
          )}
          <More shown={Math.min(ROWS, votes.length)} total={votes.length} href={href} what="recent votes" />
          <SourceLine sources={voteSources} fallback={lastRead} timeZone={m.timeZone} />
        </PanelSection>
        <PanelSection title="Bills sponsored" note="Latest action first">
          {bills.length === 0 ? (
            <p className="note">
              {sponsorsMissing ? "Sponsor records are not loaded for this session yet." : "No bills are recorded as prime sponsor."}
            </p>
          ) : (
            <ul className="plain-list panel-list">
              {bills.slice(0, ROWS).map((b) => (
                <li key={b.billId}>
                  <Link className="bill-no" href={b.path}>
                    {b.identifier}
                  </Link>{" "}
                  {b.title}
                  <div className="mt-1">
                    <StageBar stage={b.stage as Stage} abbr={b.abbr} />
                  </div>
                </li>
              ))}
            </ul>
          )}
          <More shown={Math.min(ROWS, bills.length)} total={billTotal} href={`${href}#bills`} what="bills" />
          <SourceLine sources={billSources} fallback={lastRead} timeZone={m.timeZone} />
        </PanelSection>
      </>
    ),
  };
}

type Committee = NonNullable<Awaited<ReturnType<typeof loadCommittee>>>;

export function committeePanel(data: Committee): PanelContent {
  const { committee: c, hearings } = data;
  return {
    title: c.name,
    eyebrow: [c.chamberName ?? "Joint committee", c.parentName ? `Subcommittee of ${c.parentName}` : null, c.active ? null : "No longer active"],
    body: (
      <>
        <PanelSection title="Members" note={c.sessionName ?? undefined}>
          {c.members.length === 0 ? (
            <p className="note">No members are recorded.</p>
          ) : (
            <ul className="plain-list panel-list">
              {c.members.map((m) => (
                <li key={`${m.personId}-${m.role}`}>
                  <PersonName id={m.personId} name={m.name} party={m.party} district={m.district} />
                  {m.role === "member" ? null : <span className="note">, {roleWord(m.role).toLowerCase()}</span>}
                </li>
              ))}
            </ul>
          )}
          <SourceLine sources={[{ adapter: c.adapter, asOf: c.asOf }]} timeZone={c.timeZone} />
        </PanelSection>
        <PanelSection title="Upcoming hearings">
          {hearings.length === 0 ? (
            <p className="note">No hearings are scheduled in the next 14 days.</p>
          ) : (
            <ul className="plain-list panel-list">
              {hearings.map((h) => (
                <li key={h.id}>
                  {formatDate(h.day, { weekday: true })}, {h.time}
                  {h.status === "cancelled" ? <span className="result-bad"> Cancelled</span> : null}
                  <div className="note">
                    {h.items
                      .filter((i) => i.identifier && i.path)
                      .map((i, n) => (
                        <span key={n}>
                          {n > 0 ? ", " : ""}
                          <Link className="bill-no" href={i.path!}>
                            {i.identifier}
                          </Link>
                        </span>
                      ))}
                  </div>
                </li>
              ))}
            </ul>
          )}
          {hearings.length > 0 ? <SourceLine sources={hearings} timeZone={c.timeZone} /> : null}
        </PanelSection>
      </>
    ),
  };
}

function LastActions({ actions, href }: { actions: Action[]; href: string }) {
  const latest = [...actions].reverse().slice(0, ROWS);
  return (
    <>
      {latest.length === 0 ? (
        <p className="note">No actions are recorded yet.</p>
      ) : (
        <ul className="plain-list panel-list">
          {latest.map((a) => (
            <li key={a.id}>
              {a.description}
              <div className="note">{formatDate(a.actedOn)}</div>
            </li>
          ))}
        </ul>
      )}
      <More shown={latest.length} total={actions.length} href={href} what="actions" />
    </>
  );
}

function VoteList({ votes, casts, hrefFor }: { votes: Vote[]; casts: CastCount[]; hrefFor: (id: string) => string }) {
  if (votes.length === 0) return <p className="note">No votes are recorded on this bill yet.</p>;
  return (
    <ul className="plain-list panel-list">
      {votes.slice(0, ROWS).map((v) => {
        const result = resultWord(v);
        const t = tally(
          v,
          casts.filter((c) => c.voteId === v.id),
        );
        const recorded = v.recordKind !== "voice" && v.recordKind !== "unrecorded" && t.total > 0;
        return (
          <li key={v.id}>
            {result ? <span className={result.cls}>{result.word}</span> : null}
            {result && recorded ? ", " : ""}
            {recorded ? `${formatCount(t.aye)} to ${formatCount(t.nay)}` : ""}
            {result || recorded ? " " : ""}
            <Link href={hrefFor(v.id)}>{v.motion}</Link>
            <div className="note">
              {v.committeeName ?? `${v.chamberName} floor`}, {formatDate(v.votedOn)}
            </div>
          </li>
        );
      })}
    </ul>
  );
}

type PublicBill = NonNullable<Awaited<ReturnType<typeof loadBill>>>;

export function billPanel(href: string, data: PublicBill): PanelContent {
  const { bill, actions, votes, sponsors } = data;
  const source = [{ adapter: bill.adapter, asOf: bill.asOf }];
  const lastAction = actions[actions.length - 1];
  return {
    title: bill.shortTitle ?? bill.title,
    eyebrow: [<span key="no" className="bill-no">{bill.identifier}</span>, bill.sessionName],
    body: (
      <>
        <StageBar stage={bill.stage} lastLive={bill.lastLive} abbr={bill.abbr} />
        {lastAction ? (
          <p className="mb-0">
            Last action, {formatDate(lastAction.actedOn)}: {lastAction.description}
          </p>
        ) : null}
        {bill.description ? (
          <div className="mt-3">
            <p className="summary">{bill.description}</p>
          </div>
        ) : null}
        <SourceLine sources={source} timeZone={bill.timeZone} />
        <PanelSection title="Sponsors">
          {sponsors.length === 0 ? (
            <p className="note">No sponsors are recorded.</p>
          ) : (
            <ul className="plain-list panel-list">
              {sponsors.slice(0, ROWS).map((s, i) => (
                <li key={`${s.personId ?? s.name}-${i}`}>
                  <PersonName id={s.personId} name={s.name} party={s.party} district={s.district} />
                  {sponsorRole(s.kind) ? <span className="note">, {sponsorRole(s.kind)}</span> : null}
                </li>
              ))}
            </ul>
          )}
          <More shown={Math.min(ROWS, sponsors.length)} total={sponsors.length} href={href} what="sponsors" />
        </PanelSection>
        <PanelSection title="History" note={actions.length > 0 ? plural(actions.length, "action") : undefined}>
          <LastActions actions={actions} href={href} />
        </PanelSection>
        <PanelSection title="Votes" note={votes.votes.length > 0 ? `${formatCount(votes.votes.length)} recorded` : undefined}>
          <VoteList votes={votes.votes} casts={votes.counts} hrefFor={(id) => `/votes/${id}`} />
          <More shown={Math.min(ROWS, votes.votes.length)} total={votes.votes.length} href={href} what="votes" />
        </PanelSection>
      </>
    ),
  };
}

type WorkspaceBill = NonNullable<Awaited<ReturnType<typeof billPage>>>;

export function workspaceBillPanel(href: string, data: WorkspaceBill): PanelContent {
  const { ws, bill, items, actions, votes, versions, drafts } = data;
  const base = `/w/${ws.slug}`;
  return {
    title: bill.shortTitle ?? bill.title,
    eyebrow: [<span key="no" className="bill-no">{bill.identifier}</span>, bill.sessionName],
    body: (
      <>
        <StageBar stage={bill.stage} lastLive={bill.lastLive} abbr={bill.abbr} />
        <p className="note mb-0">
          {plural(versions.length, "version")}, {plural(drafts.length, "amendment draft")}.
        </p>
        <SourceLine sources={[{ adapter: bill.adapter, asOf: bill.asOf }]} timeZone={bill.timeZone} />
        <PanelSection title="In this workspace">
          {items.length === 0 ? (
            <p className="note">Not on any list yet.</p>
          ) : (
            <ul className="plain-list panel-list">
              {items.map((i) => (
                <li key={i.itemId}>
                  <Link href={`${base}/lists/${i.watchlistId}`}>{i.listName}</Link>
                  {i.clientName ? <span className="note">, {i.clientName}</span> : null}
                  <div className="mt-1">
                    <PositionText value={i.position} />
                  </div>
                </li>
              ))}
            </ul>
          )}
        </PanelSection>
        <PanelSection title="History" note={actions.length > 0 ? plural(actions.length, "action") : undefined}>
          <LastActions actions={actions} href={`${href}?tab=history`} />
        </PanelSection>
        <PanelSection title="Votes" note={votes.votes.length > 0 ? `${formatCount(votes.votes.length)} recorded` : undefined}>
          <VoteList votes={votes.votes} casts={votes.counts} hrefFor={(id) => `${base}/votes/${id}`} />
          <More shown={Math.min(ROWS, votes.votes.length)} total={votes.votes.length} href={`${href}?tab=votes`} what="votes" />
        </PanelSection>
      </>
    ),
  };
}
