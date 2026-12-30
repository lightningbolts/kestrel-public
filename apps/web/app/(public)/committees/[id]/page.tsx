// A committee page, shared by the public site and the workspace (spec section 17): members by role,
// upcoming hearings and the latest past ones (K-450), then "Members in the chamber" (design spec
// section 6, K-40): the chamber's seat chart colored by party, this committee highlighted and its
// chair ringed.
import { Fragment } from "react";
import Link from "next/link";
import { SeatChart } from "@/components/SeatChart";
import type { Metadata } from "next";
import { notFound } from "next/navigation";
import * as route from "@/lib/route";
import { loadCommittee } from "@/lib/data/pageLoads";
import { PersonName } from "@/components/PersonName";
import { SourceLine } from "@/components/SourceLine";
import { PageShell } from "@/components/PageShell";
import { ShareButton } from "@/lib/workspace-slots/client";
import { roleWord } from "@/components/MemberCard";
import { formatDate } from "@/lib/format";
import { legislatureLabel } from "@/lib/data/bill-filters";
import { placeLabel } from "@/lib/congress";
import { sharedRead } from "@/lib/cache";
import { jurisdiction, latestRead } from "@/lib/data/public";
import { HearingBills } from "@/components/HearingBills";
import { NO_HEARING_FILTERS, hearingHref, hearingsHref, statusNote } from "@/lib/hearing-filters";
import { AskAiSection } from "@/lib/workspace-slots/server";
import { committeePanelAsOf } from "@/lib/workspace-slots/server";

export const dynamic = "force-dynamic";

export async function generateMetadata({ params }: { params: Promise<{ id: string }> }): Promise<Metadata> {
  const data = await loadCommittee((await params).id);
  return { title: data ? data.committee.name : "Committee not found" };
}

export default route.public(async function CommitteePage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  const data = await loadCommittee(id);
  if (!data) notFound();
  const { committee: c, hearings, makeup } = data;
  // Older cache entries have no past hearings (K-450).
  const recent = data.recent ?? [];
  // The panel's as-of is the committee's own plus the hearings the page shows in the builder's own
  // windows; the chamber makeup's read time is not a fact input (K-727).
  const committeeAsOf = committeePanelAsOf(c, hearings, recent);
  // An empty hearings list still says when Kestrel last read the legislature (decision 0407).
  const read =
    hearings.length === 0
      ? await sharedRead(["legislature-read", c.abbr], async (client) => {
          const j = await jurisdiction(client, c.abbr);
          return j ? latestRead(client, j.id) : null;
        })
      : null;
  // The ring marks the chair only when a seat is the chair; otherwise the note does not promise one.
  const chairShown = makeup ? makeup.seats.some((s) => s.chair) : false;
  return (
    <PageShell
      subjectId={c.id}
      crumbs={
        <>
          <Link href="/">Kestrel</Link> / <Link href={`/bills?state=${c.abbr}`}>{placeLabel({ abbr: c.abbr, name: c.jurisdictionName })}</Link> / Committees / {c.name}
        </>
      }
      eyebrow={[
        c.chamberName ?? "Joint committee",
        c.parentId && c.parentName ? (
          <Fragment key="parent">
            Subcommittee of <Link href={`/committees/${c.parentId}`}>{c.parentName}</Link>
          </Fragment>
        ) : null,
        c.active ? null : "No longer active",
      ]}
      title={c.name}
      actions={
        <ShareButton
          small
          target={{
            type: "committee",
            id: c.id,
            url: `/committees/${c.id}`,
            title: c.name,
            jurisdiction: placeLabel({ abbr: c.abbr, name: c.jurisdictionName }),
          }}
        />
      }
      below={
        <p className="mt-4">
          <Link className="btn small" href={`/connections?kind=committee&id=${c.id}`}>
            Explore connections
          </Link>
        </p>
      }
    >
      <div className="bands">
        <div className="aside-layout pp-cols">
          <div>
            <section className="pp-sub" aria-labelledby="members-h">
          <div className="section-head">
            <h2 id="members-h">Members</h2>
            {c.sessionName ? <span className="note">{c.sessionName}</span> : null}
          </div>
          {c.members.length === 0 ? (
            <p className="empty box">No members are recorded.</p>
          ) : (
            <div className="scroll-x pp-flat">
              <table className="t">
                <thead>
                  <tr>
                    <th>Member</th>
                    <th>Role</th>
                  </tr>
                </thead>
                <tbody>
                  {c.members.map((m) => (
                    <tr key={`${m.personId}-${m.role}`}>
                      <td>
                        <PersonName id={m.personId} name={m.name} party={m.party} district={m.district} prefetch={false} />
                      </td>
                      <td>{roleWord(m.role)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
          <SourceLine sources={[{ adapter: c.adapter, asOf: c.asOf }]} timeZone={c.timeZone} />
          </section>
        </div>
        <aside className="aside">
          <h3>Upcoming hearings</h3>
          {hearings.length === 0 ? (
            <p className="note">
              None in the next 14 days.{" "}
              <Link href={`/hearings?state=${c.abbr}`}>See all hearings in {legislatureLabel({ abbr: c.abbr, name: c.jurisdictionName })}</Link>.
            </p>
          ) : (
            <ul>
              {hearings.map((h) => (
                <li key={h.id}>
                  {formatDate(h.day, { weekday: true })}, {h.time}
                  {h.status === "cancelled" ? <span className="result-bad"> Cancelled</span> : null}
                  <HearingBills items={h.items} />
                </li>
              ))}
            </ul>
          )}
          <SourceLine sources={hearings} fallback={read} timeZone={c.timeZone} />
          {recent.length > 0 ? (
            <>
              <h3>Past hearings</h3>
              <ul>
                {recent.map((h) => {
                  const status = statusNote(h.status);
                  return (
                    <li key={h.id}>
                      <Link href={hearingHref(h, true)} prefetch={false}>
                        {formatDate(h.day, { weekday: true })}, {h.time}
                      </Link>
                      {status ? <span className={h.status === "cancelled" ? "result-bad" : "note"}> {status}</span> : null}
                      <HearingBills items={h.items} />
                    </li>
                  );
                })}
              </ul>
              <p className="note">
                <Link href={hearingsHref(c.abbr, { ...NO_HEARING_FILTERS, view: "past", committee: c.id })}>
                  See every past hearing of this committee
                </Link>
                .
              </p>
              <SourceLine sources={recent} timeZone={c.timeZone} />
            </>
          ) : null}
        </aside>
          <AskAiSection
            className="pp-sub pp-ai"
            subject={{ kind: "committee", id: c.id, asOf: committeeAsOf }}
            timeZone={c.timeZone}
          />
        </div>

      {makeup ? (
        <section className="pp-sub band-main" aria-labelledby="chamber-h">
          <div className="section-head">
            <h2 id="chamber-h">Members in the chamber</h2>
          </div>
          <div>
            <p className="note">
              {makeup.seats.filter((s) => s.onCommittee).length} of {makeup.seats.length} members sit on this
              committee; the rest are faded{chairShown ? ", and the chair is ringed" : ""}.
            </p>
            <SeatChart
              seats={makeup.seats}
              mode="party"
              label={`${makeup.head.name} seats, ${c.name} highlighted`}
              count={makeup.count}
              delegates={makeup.delegates}
              ring="chair"
            />
          </div>
          <SourceLine sources={[{ adapter: makeup.head.adapter, asOf: makeup.head.asOf }]} timeZone={c.timeZone} />
        </section>
      ) : null}
      </div>
    </PageShell>
  );
});
