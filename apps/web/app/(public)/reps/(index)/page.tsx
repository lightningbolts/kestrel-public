// Your legislators (spec section 17, design spec section 9): the members for the districts the
// finder stored in the cookie, each with party, tenure, committees, three recent votes, and
// contact links, then a table of how each voted this session, and for a signed-in reader, how
// they voted on the bills the reader tracks (spec section 18, B10). Every legislator, not just the
// reader's, is in the directory at /people (decisions 0039 and 0055).
import * as route from "@/lib/route";
import { AddressForm } from "@/components/AddressForm";
import { MemberCard } from "@/components/MemberCard";
import Link from "next/link";
import { PageShell } from "@/components/PageShell";
import { PAGE_WIDTHS } from "@/lib/page-widths";
import { SourceLine } from "@/components/SourceLine";
import { congressLine, districtDisplayName, districtsHeading, MIXED_LOWER, seatHeading } from "@/lib/chambers";
import { VoteGridTable } from "@/components/VoteGridTable";
import { forgetDistrictsAction } from "@/lib/actions/finder";
import { gridCursor, readDistrictCookie, yourLegislators } from "@/lib/data/reps";
import { CHAMBER_KIND_SQL } from "@/lib/data/districts";
import { BILL_PATH_SQL, FLOOR_ROLL_CALL_SQL, hearingTime, latestRead, runAsOfSql, withPublic } from "@/lib/data/public";
import { membersFor, type Member } from "@/lib/data/people";
import { hearingHref } from "@/lib/hearing-filters";
import { positionWord } from "@/lib/seats";
import { formatCount, formatDate, plural } from "@/lib/format";
import { myLegislatorsRecordOn } from "@/lib/data/myRecord";
import { MyRecordTable } from "@/components/MyRecordTable";
import { pageNumber } from "@/lib/paging";
import { cookies } from "next/headers";
import { redirect } from "next/navigation";
import { revalidatePath } from "next/cache";
import { currentUserId, requireUserId } from "@/lib/workspace-slots/server";
import { asUser, inWorkspace, NotFound, type WorkspaceTx } from "@/lib/db";
import type { ClientBase } from "pg";
import { live } from "@/lib/live/notify";
import { LimitReached } from "@/lib/data/limits";
import { ChooseFirst, inPersonalWorkspace } from "@/lib/data/personal";
import { CURRENT_WORKSPACE_COOKIE } from "@/lib/data/viewCookie";
import { followPerson, followTargetsOn, honorific, targetsForPerson } from "@/lib/workspace-slots/server";
import { ActionForm } from "@/components/ActionForm";
import { FollowButton } from "@/lib/workspace-slots/client";
import { SubmitButton, SubmitLabel } from "@/components/SubmitButton";
import { isInPlace, settled, type Settled } from "@/lib/inPlace";
import { DistrictsFlag } from "@/components/DistrictsFlag";
import { FINDER_COPY } from "@/lib/finder-copy";

export const dynamic = "force-dynamic";

export const metadata = { title: "Your legislators" };

/** The stored name of each of the reader's state districts, by "kind:code" (finding F18). */
async function districtNameMap(client: ClientBase, choice: { stateAbbr: string; districts: { kind: string; code: string }[] }) {
  const wanted = choice.districts.filter((d) => d.kind === "lower" || d.kind === "upper");
  if (wanted.length === 0) return {} as Record<string, string>;
  const { rows } = await client.query<{ kind: string; code: string; name: string }>(
    `select distinct on (${CHAMBER_KIND_SQL}, d.code) ${CHAMBER_KIND_SQL} as kind, d.code, d.name
       from core.districts d
       join core.chambers c on c.id = d.chamber_id
       join core.jurisdictions j on j.id = c.jurisdiction_id
      where j.abbr = $1 and d.kind = 'base' and d.code = any($2::text[])
      order by ${CHAMBER_KIND_SQL}, d.code, d.valid_from desc`,
    [choice.stateAbbr, wanted.map((d) => d.code)],
  );
  return Object.fromEntries(rows.map((r) => [`${r.kind}:${r.code}`, r.name]));
}

/**
 * A state member's card prints the district's stored name, not its code, wherever the name is a
 * word ("Merrimack 18"). A numeric name (Washington's "34") keeps the old words, "District 34".
 */
function cardMember<T extends { kind: string; district: string | null; seatLabel: string | null }>(m: T, names: Record<string, string>): T {
  if (m.kind !== "lower" && m.kind !== "upper") return m;
  const shown = m.district ? districtDisplayName(names[`${m.kind}:${m.district}`], m.district) : "";
  if (!m.district || !shown || /^\d+$/.test(shown)) return m;
  return { ...m, district: null, seatLabel: shown };
}

/** Each table's place: the two grids by keyset cursor, the reader's record by page number. */
type Cursors = { state: string | null; federal: string | null; mine: number };

/** "/reps?older=<id>": each grid pages on its own, so a link keeps the other grids' places. */
function gridHref(c: Cursors): string {
  const q = new URLSearchParams();
  if (c.state) q.set("older", c.state);
  if (c.federal) q.set("usOlder", c.federal);
  if (c.mine > 1) q.set("mine", String(c.mine));
  const s = q.toString();
  return s ? `/reps?${s}` : "/reps";
}

/** Hearings and party breaks named in the week strip; the rest are counted and linked. */
const WEEK_SHOWN = 8;

type WeekHearing = {
  id: string; day: string; startsAt: Date; timeZone: string; abbr: string; committeeId: string | null;
  committeeName: string | null; bills: { identifier: string; path: string; people: string[] }[]; total: number;
  adapter: string | null; asOf: Date | null;
};
type WeekBreak = {
  personId: string; voteId: string; votedOn: string; motion: string; position: string | null;
  identifier: string | null; total: number; adapter: string | null; asOf: Date | null;
};

/**
 * The reader's legislators' week (K-919): hearings in the next 7 days held by a committee one sits
 * on or with a bill one sponsors on the agenda, and floor votes of the last 7 days where one broke
 * with their party, from the precomputed breaks (ml.member_party_breaks). Days are each
 * legislature's own (AGENTS.md rule 7). It follows the district cookie, so it is never shared.
 */
async function legislatorsWeek(client: ClientBase, members: Member[], committees: Map<string, { committeeId: string }[]>) {
  const committeeIds = [...new Set(members.flatMap((m) => (committees.get(m.personId) ?? []).map((c) => c.committeeId)))];
  const people = members.map((m) => m.personId);
  const places = [...new Set(members.map((m) => m.jurisdictionId))];
  // No members, no queries: the strip is not drawn for an empty section.
  if (people.length === 0) return { hearings: [] as WeekHearing[], breaks: [] as WeekBreak[], read: null as Awaited<ReturnType<typeof latestRead>> };
  {
    const hearings = (
      await client.query<WeekHearing>(
        `select h.id, to_char(h.starts_at at time zone j.timezone, 'YYYY-MM-DD') as day, h.starts_at as "startsAt",
                j.timezone as "timeZone", j.abbr, cm.id as "committeeId", cm.name as "committeeName", mine.bills,
                count(*) over ()::int as total, r.adapter, ${runAsOfSql("r.adapter", "h.jurisdiction_id")} as "asOf"
           from core.hearings h
           join core.jurisdictions j on j.id = h.jurisdiction_id
           left join core.committees cm on cm.id = h.committee_id
           left join ingest.runs r on r.id = h.last_run_id
           cross join lateral (
             select coalesce(json_agg(json_build_object('identifier', x.identifier, 'path', x.path, 'people', x.people)
                                      order by x.identifier), '[]') as bills, count(*) as n
               from (select b.identifier, ${BILL_PATH_SQL} as path, array_agg(distinct bs.person_id) as people
                       from core.hearing_items hi
                       join core.bills b on b.id = hi.bill_id
                       join core.sessions s on s.id = b.session_id
                       join core.bill_sponsors bs on bs.bill_id = b.id and bs.removed_on is null and bs.person_id = any($2::uuid[])
                      where hi.hearing_id = h.id
                      group by b.id, s.identifier) x) mine
          where h.jurisdiction_id = any($1::text[]) and h.removed_at is null and h.status <> 'cancelled'
            and h.starts_at >= now() - interval '3 hours'
            and h.starts_at < ((now() at time zone j.timezone)::date + 7)::timestamp at time zone j.timezone
            and (h.committee_id = any($3::uuid[]) or mine.n > 0)
          order by h.starts_at, h.id limit $4`,
        [places, people, committeeIds, WEEK_SHOWN],
      )
    ).rows;
    const breaks = (
      await client.query<WeekBreak>(
        `select pb.person_id as "personId", v.id as "voteId", v.voted_on::text as "votedOn", v.motion, c.position, b.identifier,
                count(*) over ()::int as total, r.adapter, ${runAsOfSql("r.adapter", "pb.jurisdiction_id")} as "asOf"
           from ml.member_party_breaks pb
           join core.votes v on v.id = pb.vote_id
           join core.jurisdictions j on j.id = pb.jurisdiction_id
           left join core.vote_casts c on c.vote_id = v.id and c.person_id = pb.person_id
           left join core.bills b on b.id = v.bill_id
           left join ingest.runs r on r.id = v.last_run_id
          where pb.person_id = any($1::uuid[]) and ${FLOOR_ROLL_CALL_SQL}
            and v.voted_on > (now() at time zone j.timezone)::date - 7
          order by v.voted_on desc, v.id, pb.person_id limit $2`,
        [people, WEEK_SHOWN],
      )
    ).rows;
    return { hearings, breaks, read: await latestRead(client, places[0]!) };
  }
}

/** What the page says after "Follow all": fixed words by code, so the address never carries text. */
const FOLLOW_ALL_NOTES: Record<string, string> = {
  done: "You now follow all your legislators.",
  limit: "The Free plan follows up to 25 legislators, so no one was added. Unfollow someone or upgrade to add more.",
  choose: "You have several workspaces. Use Follow on each card to choose one.",
  role: "Your role in that workspace does not allow following legislators.",
  failed: "Something went wrong, and no one was added. Try again.",
};

/**
 * Follow every legislator of the reader's districts at once (K-919), from a form's POST alone. The
 * people come from the district cookie on the server, never from the form, and are followed in one
 * transaction: all of them, or none when the plan's limit refuses one.
 */
async function followAllLegislators(form?: FormData): Promise<Settled> {
  "use server";
  const userId = await requireUserId("/reps");
  const choice = await readDistrictCookie();
  let code = "failed";
  try {
    const people = choice ? (await withPublic((client) => membersFor(client, choice))).map((m) => m.personId) : [];
    if (people.length > 0) {
      const changes = live();
      const work = changes.bind(async (tx: WorkspaceTx) => {
        if (!tx.ws.canEdit) return null;
        for (const id of people) await followPerson(tx, id);
        return tx.ws.slug;
      });
      const slug = (await cookies()).get(CURRENT_WORKSPACE_COOKIE)?.value;
      const followedIn = await (slug
        ? inWorkspace(userId, slug, work).catch((error: unknown) => {
            // A cookie left by a workspace the reader has since left.
            if (error instanceof NotFound) return inPersonalWorkspace(userId, work);
            throw error;
          })
        : inPersonalWorkspace(userId, work));
      code = followedIn ? "done" : "role";
      if (followedIn) {
        await changes.send("follow", people);
        revalidatePath(`/w/${followedIn}`, "layout");
      }
    }
  } catch (error) {
    if (error instanceof LimitReached) code = "limit";
    else if (error instanceof ChooseFirst) code = "choose";
    else console.error("follow all legislators", error);
  }
  if (isInPlace(form)) {
    revalidatePath("/reps");
    return settled(code === "done" ? { done: FOLLOW_ALL_NOTES.done! } : { error: FOLLOW_ALL_NOTES[code]! });
  }
  redirect(`/reps?followed=${code}`);
}

export default route.public(async function RepsPage({
  searchParams,
}: {
  searchParams: Promise<Record<string, string | string[] | undefined>>;
}) {
  const sp = await searchParams;
  const stateBefore = gridCursor(sp.older);
  const federalBefore = gridCursor(sp.usOlder);
  const minePage = pageNumber(sp.mine);
  const at: Cursors = { state: stateBefore, federal: federalBefore, mine: minePage };
  const choice = await readDistrictCookie();
  if (!choice) {
    return (
      <PageShell
        width={PAGE_WIDTHS["/reps"]}
        crumbs="Kestrel / Your legislators"
        title="Your legislators"
        meta="Enter your street address to see who represents you in your state legislature and Congress."
      >
        <DistrictsFlag on={false} />
        <AddressForm />
        <p className="note mt-5">
          Or browse <Link href="/people">every sitting legislator and member of Congress</Link>.
        </p>
        <HowItWorks />
      </PageShell>
    );
  }
  // At most two connections at a time (decisions 0831 and 0833). One public connection reads the
  // members, the district names, and both week strips, one after another. The reader's id needs
  // nothing from the members, so it starts beside them and ends before the second connection
  // opens. That second connection, as the reader, takes the follows and the record together once
  // the members are known; it opens while the public one is still on the week strips.
  const idRead = currentUserId();
  idRead.catch(() => undefined); // awaited below; this keeps an early failure from going unhandled
  let membersKnown!: (value: Awaited<ReturnType<typeof yourLegislators>>) => void;
  let publicFailed!: (reason: unknown) => void;
  const members = new Promise<Awaited<ReturnType<typeof yourLegislators>>>((resolve, reject) => {
    membersKnown = resolve;
    publicFailed = reject;
  });
  members.catch(() => undefined);
  const publicRead = withPublic(async (client) => {
    const data = await yourLegislators(choice, { stateBefore, federalBefore }, client);
    membersKnown(data);
    const districtNames = await districtNameMap(client, choice);
    const stateWeek = await legislatorsWeek(client, data.state, data.committees);
    const federalWeek = await legislatorsWeek(client, data.federal, data.committees);
    return { data, districtNames, stateWeek, federalWeek };
  });
  publicRead.catch(publicFailed);
  const readerRead = members.then(async (found) => {
    const userId = await idRead;
    if (!userId) return { userId, follows: null, record: null };
    const ids = [...found.state, ...found.federal].map((m) => m.personId);
    // Follows are per reader, and so is the record (B10): both go through asUser, never shared.
    // Sent together on one connection; Postgres runs them in order (decision 0824).
    const [follows, record] = await asUser(
      userId,
      (db, client) =>
        Promise.all([ids.length > 0 ? followTargetsOn(client, userId, ids) : null, myLegislatorsRecordOn(db, client, userId, ids)]),
      { readOnly: true, pipeline: true },
    );
    return { userId, follows, record };
  });
  const [{ data, districtNames, stateWeek, federalWeek }, { userId, follows, record }] = await Promise.all([publicRead, readerRead]);
  const congress = choice.districts.find((d) => d.kind === "congress")?.code;
  // A New Hampshire reader is in a base and a floterial House district. The cookie keeps both,
  // base first, and the heading lists both; districtsHeading names the first (K-606).
  const lowerCodes = choice.districts.filter((d) => d.kind === "lower").map((d) => d.code);
  const title = [
    districtsHeading(choice, data.stateName, data.chamberNames, districtNames),
    ...lowerCodes
      .slice(1)
      .map((code) => seatHeading(data.chamberNames.lower ?? MIXED_LOWER, districtDisplayName(districtNames[`lower:${code}`], code))),
  ].join(", ");
  const here = gridHref(at);
  const people = [...data.state, ...data.federal].map((m) => m.personId);
  // The one workspace "Follow all" would use, as the action picks it. With several and none of
  // them current there is no one place, so the button is left out and each card's Follow asks.
  const spaces = follows?.workspaces ?? [];
  const current = spaces.length > 1 ? ((await cookies()).get(CURRENT_WORKSPACE_COOKIE)?.value ?? null) : null;
  const space = spaces.length === 1 ? spaces[0]! : (spaces.find((w) => w.slug === current) ?? null);
  const canFollowAll =
    follows !== null &&
    people.length > 0 &&
    (spaces.length === 0 || (space !== null && space.canEdit));
  // Followed, the button stays and says so, so the ones after it do not move.
  const followsAll = space !== null && people.every((id) => space.people.includes(id));
  const followNote = typeof sp.followed === "string" && Object.hasOwn(FOLLOW_ALL_NOTES, sp.followed) ? FOLLOW_ALL_NOTES[sp.followed] : null;
  const follow = (m: { personId: string; name: string; kind: string }) => (
    <FollowButton
      kind="person"
      target={m.personId}
      name={[honorific(m.kind), m.name].filter(Boolean).join(" ")}
      back={here}
      places={follows ? targetsForPerson(follows, m.personId) : userId ? [] : null}
    />
  );
  return (
    <PageShell
      crumbs="Kestrel / Your legislators"
      title={title}
      meta={
        <>
          {congress ? `${congressLine(congress)} ` : ""}
          Current official district boundaries.
        </>
      }
      below={<SourceLine sources={[{ adapter: "census-tiger", asOf: data.mapsAsOf }]} timeZone={data.stateZone} />}
      actions={
        <>
          <Link className="btn" href="/people">
            Every legislator
          </Link>
          {canFollowAll ? (
            <ActionForm action={followAllLegislators}>
              <SubmitButton disabled={followsAll}>
                <SubmitLabel off="Follow all my legislators" done="✓ Following all" on={followsAll} />
              </SubmitButton>
            </ActionForm>
          ) : null}
          <form action={forgetDistrictsAction}>
            <button className="btn" type="submit">
              Use a different address
            </button>
          </form>
        </>
      }
    >
      <DistrictsFlag on />
      {userId && followNote ? (
        <p className="note" role="status">
          {followNote}
        </p>
      ) : null}

      <section className="pp-sec" aria-labelledby="state-h">
        <div className="section-head">
          <h2 id="state-h">In the legislature</h2>
        </div>
        <LegislatorsWeek title="This week for your legislators" week={stateWeek!} members={data.state} committees={data.committees} timeZone={data.stateZone} />
        {data.state.length === 0 ? (
          <p className="empty box">We have no current members on file for these state districts yet.</p>
        ) : (
          <div className="reps3">
            {data.state.map((m) => (
              <MemberCard
                key={m.personId}
                member={cardMember(m, districtNames)}
                committees={data.committees.get(m.personId) ?? []}
                votes={data.votes.filter((v) => v.personId === m.personId)}
                follow={follow(m)}
              />
            ))}
          </div>
        )}
        <SourceLine sources={data.stateSources} timeZone={data.stateZone} />
      </section>

      <section className="pp-sec pp-band" aria-labelledby="federal-h">
        <div className="section-head">
          <h2 id="federal-h">In Congress</h2>
        </div>
        <LegislatorsWeek title="This week for your members of Congress" week={federalWeek!} members={data.federal} committees={data.committees} timeZone={data.federalZone} />
        {data.federal.length === 0 ? (
          <p className="empty box">We have no current members of Congress on file for these districts yet.</p>
        ) : (
          <div className="reps3">
            {data.federal.map((m) => (
              <MemberCard
                key={m.personId}
                member={m}
                committees={data.committees.get(m.personId) ?? []}
                votes={data.votes.filter((v) => v.personId === m.personId)}
                follow={follow(m)}
              />
            ))}
          </div>
        )}
        <SourceLine sources={data.federalSources} timeZone={data.federalZone} />
      </section>

      <section className="pp-sec" aria-labelledby="state-votes-h">
        <div className="section-head">
          <h2 id="state-votes-h">How they voted this session</h2>
          <span className="note">Floor roll calls, newest first</span>
        </div>
        <VoteGridTable
          members={data.state}
          grid={data.stateGrid}
          olderHref={data.stateGrid.older ? gridHref({ ...at, state: data.stateGrid.older }) : null}
          newestHref={stateBefore ? gridHref({ ...at, state: null }) : null}
        />
      </section>

      <section className="pp-sec pp-band" aria-labelledby="federal-votes-h">
        <div className="section-head">
          <h2 id="federal-votes-h">How your members of Congress voted</h2>
          <span className="note">Floor roll calls, newest first</span>
        </div>
        <VoteGridTable
          members={data.federal}
          grid={data.federalGrid}
          olderHref={data.federalGrid.older ? gridHref({ ...at, federal: data.federalGrid.older }) : null}
          newestHref={federalBefore ? gridHref({ ...at, federal: null }) : null}
        />
      </section>

      <section className="pp-sec" aria-labelledby="mine-h">
        <div className="section-head">
          <h2 id="mine-h">On the bills you track</h2>
          <span className="note">Each legislator&apos;s latest vote to pass a bill, agree to changes, or override a veto. Otherwise, their latest floor vote. Only you can see this table.</span>
        </div>
        {record ? (
          <MyRecordTable
            members={[...data.state, ...data.federal]}
            record={record}
            page={minePage}
            pageHref={(mine) => gridHref({ ...at, mine })}
          />
        ) : (
          <p className="empty box">
            <Link href={`/sign-in?redirect_url=${encodeURIComponent(here)}`} prefetch={false}>
              Sign in
            </Link>{" "}
            to see how your legislators voted on the bills you track.
          </p>
        )}
      </section>

      <HowItWorks />
    </PageShell>
  );
});

/** The strip's two lists, over one section's cards. Every line opens the hearing or the roll call behind it. */
function LegislatorsWeek({
  title,
  week,
  members,
  committees,
  timeZone,
}: {
  title: string;
  week: Awaited<ReturnType<typeof legislatorsWeek>>;
  members: Member[];
  committees: Map<string, { committeeId: string }[]>;
  timeZone: string;
}) {
  if (members.length === 0) return null;
  const nameOf = new Map(members.map((m) => [m.personId, [honorific(m.kind), m.name].filter(Boolean).join(" ")]));
  const seated = (committeeId: string | null) =>
    committeeId === null
      ? []
      : members.filter((m) => (committees.get(m.personId) ?? []).some((c) => c.committeeId === committeeId)).map((m) => nameOf.get(m.personId)!);
  const names = (ids: string[]) => ids.map((id) => nameOf.get(id)).filter(Boolean).join(", ");
  const hearingTotal = week.hearings[0]?.total ?? 0;
  const breakTotal = week.breaks[0]?.total ?? 0;
  return (
    <>
      <h3>{title}</h3>
      <h4>Hearings in the next 7 days</h4>
      {week.hearings.length === 0 ? (
        <p className="note">None on their committees or for bills they sponsor.</p>
      ) : (
        <ul className="plain-list">
          {week.hearings.map((h) => {
            const on = seated(h.committeeId);
            return (
              <li key={h.id}>
                <Link href={hearingHref(h, false)} prefetch={false}>
                  {formatDate(h.day, { weekday: true })}, {hearingTime(h.startsAt, h.timeZone)}, {h.committeeName ?? "Floor session"}
                </Link>
                <span className="note">
                  {on.length > 0 ? <>, {on.join(", ")} {on.length === 1 ? "sits" : "sit"} on it</> : null}
                  {h.bills.map((b) => (
                    <span key={b.path}>
                      , <Link className="bill-no" href={b.path} prefetch={false}>{b.identifier}</Link> sponsored by {names(b.people)}
                    </span>
                  ))}
                </span>
              </li>
            );
          })}
        </ul>
      )}
      {hearingTotal > week.hearings.length ? (
        <p className="note">
          Showing the first {week.hearings.length} of {formatCount(hearingTotal)}.{" "}
          <Link href="/hearings?mine=legislators">See every hearing of your legislators&rsquo; committees and bills</Link>.
        </p>
      ) : null}
      <h4>Broke with their party in the last 7 days</h4>
      {week.breaks.length === 0 ? (
        <p className="note">No floor votes where one of them voted against most of their party.</p>
      ) : (
        <ul className="plain-list">
          {week.breaks.map((b) => (
            <li key={`${b.voteId}-${b.personId}`}>
              {nameOf.get(b.personId)}
              {b.position ? ` voted ${positionWord(b.position)}` : ""} on{" "}
              <Link href={`/votes/${b.voteId}`} prefetch={false}>
                {b.identifier ? `${b.identifier}, ${b.motion}` : b.motion}
              </Link>
              <span className="note">, {formatDate(b.votedOn)}</span>
            </li>
          ))}
        </ul>
      )}
      {breakTotal > week.breaks.length ? (
        <p className="note">
          Showing the newest {week.breaks.length} of {plural(breakTotal, "vote")}. Each legislator&rsquo;s page has the rest.
        </p>
      ) : null}
      <SourceLine sources={[...week.hearings, ...week.breaks]} fallback={week.read} timeZone={timeZone} />
    </>
  );
}

/**
 * "How the lookup works", moved here from /find (audit 2026-12-06, finding 17). The address form's
 * privacy line links to this id, so it exists on every /reps view, with or without a saved address.
 */
function HowItWorks() {
  return (
    <section id="how-it-works" className="pp-sec" aria-labelledby="how-h">
      <h2 id="how-h">How the lookup works</h2>
      <p>{FINDER_COPY.howItWorks}</p>
      <p>
        We do not store or log your address. We keep only your state and district numbers, in a cookie on this
        device, so the site can show your legislators on bill and vote pages.
      </p>
    </section>
  );
}
