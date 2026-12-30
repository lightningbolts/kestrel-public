// Votes in the connections explorer (K-958, decision 0860). Three edges: who a legislator votes most
// and least like (ml.member_vote_pairs, counted by kestrel_ml.members), where a member broke with
// their party (ml.member_newest_breaks from the member's side, the bill's deciding votes in both
// chambers from the bill's side, K-1031, decision 0902), and one member's own vote on one bill (the
// path finder). No read joins one
// member's casts to another's, and core.vote_casts is read only by vote, or by person and vote.
// Agreement is not support: these edges carry no navy or amber.
import type { ClientBase } from "pg";
import { BILL_PATH_SQL } from "@/lib/data/public";
import { CONNECTIONS_COPY } from "@/lib/connections/copy";
import { chamberShortName } from "@/lib/chambers";
import { DECIDING_KINDS } from "@/lib/decidingVotes";
import { partyKey, partySuffix } from "@/lib/party";
import type { ConnectionEdge, ConnectionMore, ConnectionNode, OtherVotes } from "@/lib/data/connections";

/**
 * How many of each group a center draws; the rest are counted in `more`. A bill's twelve are three
 * for each party in each chamber, and the table lists everyone past them.
 */
export const VOTE_QUOTAS = { breaksOnBill: 12, breaksByMember: 8 } as const;

/** The most votes of one bill that are read. */
export const BILL_VOTES = 6;

/** The fewest contested roll calls two members are compared on (MIN_COMPARED in members/pairs.py). */
export const MIN_COMPARED = 20;

type NewEdge = Omit<ConnectionEdge, "from" | "to">;
type Add = (node: ConnectionNode, edge: NewEdge) => void;
export type VoteExtra = {
  more: ConnectionMore[];
  sources: { adapter: string; asOf: string | null }[];
  voteNotes: string[];
  rollCalls?: { label: string; href: string }[];
  otherVotes?: OtherVotes;
};

async function rows<T>(client: ClientBase, name: string, sql: string, params: unknown[]): Promise<T[]> {
  let saved = false;
  try {
    await client.query(`savepoint ${name}`);
    saved = true;
  } catch {
    // A direct caller outside a transaction block.
  }
  try {
    const out = (await client.query(sql, params)).rows as T[];
    if (saved) await client.query(`release savepoint ${name}`);
    return out;
  } catch {
    if (saved) await client.query(`rollback to savepoint ${name}`).catch(() => undefined);
    return [];
  }
}

const MOTION_WORDS: Record<string, string> = {
  passage: "final passage",
  amendment: "an amendment",
  concurrence: "concurrence",
  override: "a veto override",
  cloture: "ending debate",
  procedural: "a procedural motion",
  reconsider: "reconsidering it",
};

/** "final passage"; a motion of no known kind keeps the source's own words. */
export function motionWords(kind: string, motion: string): string {
  const known = MOTION_WORDS[kind];
  if (known) return known;
  const clean = motion.replace(/\s+/g, " ").trim();
  return clean ? `“${clean.length > 60 ? `${clean.slice(0, 59).trimEnd()}…` : clean}”` : "a motion";
}

/**
 * The vote with its chamber, so a sentence never sounds like the whole bill: "Senate passage",
 * "House concurrence", "an amendment in the House". A legislature of one chamber has no chamber to name.
 */
export function chamberVoteWords(kind: string, motion: string, chamber: string | null): string {
  if (!chamber) return motionWords(kind, motion);
  if (kind === "passage" || kind === "concurrence") return `${chamber} ${kind}`;
  return `${motionWords(kind, motion)} in the ${chamber}`;
}

/** "March 3, 2026", in full, because the date sits inside a sentence. */
const longDate = (date: string) =>
  new Date(`${date.slice(0, 10)}T00:00:00Z`).toLocaleDateString("en-US", { timeZone: "UTC", month: "long", day: "numeric", year: "numeric" });

const sideWord = (position: string) => (position === "aye" ? "Aye" : "Nay");
const otherSide = (position: string) => (position === "aye" ? "Nay" : "Aye");

function breakEdge(position: string, words: string, voteId: string, when: string): NewEdge {
  return {
    kind: "vote_break",
    label: `Broke with party: ${sideWord(position)} on ${words}`,
    side: position === "aye" ? "aye" : "nay",
    detail: `${when}; most of their party voted ${otherSide(position)}`,
    proof: { label: "Roll call", href: `/votes/${voteId}` },
  };
}

const NEWEST = "v.voted_on desc, v.voted_at desc nulls last, v.day_seq desc nulls last, v.id desc";
const FLOOR = "v.removed_at is null and v.record_kind = 'roll_call' and v.committee_id is null";

/**
 * The side ('aye' or 'nay') more of the member's party took on the roll call of one cast, or null when
 * the party was split or the member has none: the rule the votes job counts breaks by. It reads one
 * party's casts on one roll call, by vote and party.
 */
const partySide = (cast: string) => `(
  select case when count(*) filter (where pc.position = 'aye') > count(*) filter (where pc.position = 'nay') then 'aye'
              when count(*) filter (where pc.position = 'nay') > count(*) filter (where pc.position = 'aye') then 'nay' end
    from core.vote_casts pc
   where pc.vote_id = ${cast}.vote_id and pc.party_at_vote = ${cast}.party_at_vote
     and ${cast}.party_at_vote !~* '^(independent|nonpartisan|no party)')`;

const PAIR_WORDS: Record<string, string> = {
  closest: "Among the closest in the chamber",
  cross_party: "Among the closest from another party",
  furthest: "Among the furthest apart",
};

export async function addVoteEdges(client: ClientBase, center: ConnectionNode, add: Add, extra: VoteExtra): Promise<void> {
  if (center.kind === "bill") await billVotes(client, center, add, extra);
  else if (center.kind === "person") await memberVotes(client, center, add, extra);
}

type Break = { id: string | null; name: string | null; sort: string | null; position: string; party: string; district: string | null };
type BillVote = {
  id: string; votedOn: string; motion: string; motionKind: string; adapter: string | null; asOf: string | null;
  chamberId: string; chamber: string | null; sides: number; noParty: number; breaks: Break[];
  /** Votes of the chamber on that day with the same words, and this one's place among them, newest first. */
  alike: number; alikeNth: number;
  /** Parties whose own members split evenly, so none of them can break. */
  split: string[];
  names?: Record<string, { name: string; sort: string | null }> | null;
  /** Floor roll calls of the bill that are not read, by kind: the same on every row. */
  others: Record<string, number> | null; path: string;
};

// A bill's deciding floor votes with everyone who voted against their party's majority, in one read.
// A chamber's newest deciding vote always has a place, and a chamber with none gives its newest floor
// roll call. Each vote's casts are read by vote_id alone (`offset 0` keeps the read inside its own
// vote), and breaks are counted from the casts, so a name not linked to a person still counts.
// A party whose members split evenly has no majority to break with, so it is named instead.
const BILL_VOTES_SQL = `
  with f as materialized (
    select v.id, v.chamber_id, v.motion, v.motion_kind, v.voted_on, v.last_run_id,
           v.motion_kind = any($2::text[]) as deciding,
           row_number() over (order by ${NEWEST}) as nth,
           row_number() over (partition by v.chamber_id order by v.motion_kind = any($2::text[]) desc, ${NEWEST}) as chamber_nth,
           count(*) over same as alike, row_number() over (same order by ${NEWEST}) as alike_nth
      from core.votes v
     where v.bill_id = $1 and ${FLOOR}
    window same as (partition by v.chamber_id, v.voted_on, case when v.motion_kind = any($4::text[]) then v.motion_kind else v.motion end)
  ), picked as materialized (
    select * from f where deciding or chamber_nth = 1 order by chamber_nth = 1 desc, nth limit $3
  ), counted as materialized (
    select p.*, t.sides, t.no_party, t.breaks, t.split
      from picked p
      cross join lateral (
        with c as materialized (
          select person_id, position, party_at_vote as party, district_at_vote as district
            from core.vote_casts where vote_id = p.id offset 0
        ), majority as (
          select party, case when count(*) filter (where position = 'aye') > count(*) filter (where position = 'nay') then 'aye'
                             when count(*) filter (where position = 'nay') > count(*) filter (where position = 'aye') then 'nay' end as side,
                 count(*) filter (where position = 'aye') > 0 as voted
            from c
           where party is not null and party !~* '^(independent|nonpartisan|no party)'
           group by party
        )
        select count(*) filter (where c.position in ('aye', 'nay'))::int as sides,
               count(*) filter (where c.position in ('aye', 'nay') and c.party is null)::int as no_party,
               coalesce(jsonb_agg(jsonb_build_object('id', c.person_id, 'position', c.position, 'party', c.party, 'district', c.district))
                          filter (where c.position in ('aye', 'nay') and c.position <> m.side), '[]') as breaks,
               (select coalesce(jsonb_agg(party order by party), '[]') from majority where side is null and voted) as split
          from c left join majority m on m.party = c.party
      ) t
  )
  select p.id, p.voted_on::text as "votedOn", p.motion, p.motion_kind as "motionKind", r.adapter,
         r.finished_at::text as "asOf", p.chamber_id as "chamberId",
         case when ch.kind <> 'unicameral' then ch.name end as chamber,
         p.alike::int as alike, p.alike_nth::int as "alikeNth", p.sides, p.no_party as "noParty", p.breaks, p.split,
         -- The members' names, read in one index scan and put on the first row.
         case when p.nth = (select min(nth) from picked) then
           (select jsonb_object_agg(n.id, jsonb_build_object('name', n.full_name, 'sort', n.sort_name))
              from core.people n
             where n.id = any(array(select distinct (b->>'id')::uuid from counted k, jsonb_array_elements(k.breaks) b where b->>'id' is not null))) end as names,
         (select jsonb_object_agg(o.kind, o.n)
            from (select case when f.deciding then 'deciding' else f.motion_kind end as kind, count(*)::int as n
                    from f where f.id not in (select id from picked) group by 1) o) as others,
         (select ${BILL_PATH_SQL} from core.bills b
            join core.jurisdictions j on j.id = b.jurisdiction_id
            join core.sessions s on s.id = b.session_id
           where b.id = $1) as path
    from counted p
    join core.chambers ch on ch.id = p.chamber_id
    left join ingest.runs r on r.id = p.last_run_id
   order by p.nth`;

const count = (n: number, one: string) => `${n.toLocaleString("en-US")} ${n === 1 ? one : `${one}s`}`;
/** "Democrats", or "Progressive members" for a party with no short plural. */
const partyMembers = (party: string) => ({ dem: "Democrats", rep: "Republicans" })[partyKey(party) as string] ?? `${party} members`;
/** "a, b, and c" with the given last word. */
const listed = (items: string[], word: "and" | "or") =>
  items.length < 3 ? items.join(` ${word} `) : `${items.slice(0, -1).join(", ")}, ${word} ${items.at(-1)}`;

/** "13 amendment votes and 31 procedural votes": the bill's floor roll calls that are not read. */
function otherVoteWords(others: Record<string, number>): string {
  const n = (...kinds: string[]) => kinds.reduce((sum, k) => sum + (others[k] ?? 0), 0);
  const groups: [number, string][] = [
    [n("deciding"), "older deciding vote"],
    [n("amendment"), "amendment vote"],
    [n("procedural", "cloture", "reconsider"), "procedural vote"],
    [n("committee", "other"), "other floor vote"],
  ];
  return listed(groups.filter(([k]) => k > 0).map(([k, one]) => count(k, one)), "and");
}

async function billVotes(client: ClientBase, center: ConnectionNode, add: Add, extra: VoteExtra) {
  const found = await rows<BillVote>(client, "conn_bill_votes", BILL_VOTES_SQL, [center.id, DECIDING_KINDS, BILL_VOTES, Object.keys(MOTION_WORDS)]);
  const names = found[0]?.names ?? {};
  const votes = found.map((v) => ({
    ...v,
    chamber: v.chamber && chamberShortName(v.chamber),
    breaks: v.breaks.map((b) => ({ ...b, name: null, sort: null, ...(b.id ? names[b.id] : undefined) })),
  }));
  if (votes.length === 0) {
    extra.voteNotes.push("No floor roll call is stored for this bill, so nobody's vote on it can show.");
    return;
  }
  // Two votes a chamber took on one day read alike, so each says which it was: "(1 of 2)", first to last.
  const day = (v: BillVote) => `${longDate(v.votedOn)}${v.alike > 1 ? ` (${v.alike - v.alikeNth + 1} of ${v.alike})` : ""}`;
  const words = (v: BillVote) => `${chamberVoteWords(v.motionKind, v.motion, v.chamber)}, ${day(v)}`;
  extra.rollCalls = votes.map((v) => ({ label: `How every member voted on ${words(v)}`, href: `/votes/${v.id}` }));
  const others = votes[0]!.others;
  if (others) extra.otherVotes = { text: otherVoteWords(others), href: `${votes[0]!.path}#votes` };
  const read = new Map<string, string | null>();
  for (const v of votes) {
    if (v.adapter && (!read.has(v.adapter) || (v.asOf && v.asOf > (read.get(v.adapter) ?? "")))) read.set(v.adapter, v.asOf);
  }
  for (const [adapter, asOf] of read) extra.sources.push({ adapter, asOf });

  // One record per member, under the chamber and party of their newest break. The chambers and
  // parties take turns, so no group crowds out another.
  type Crosser = Break & { id: string; group: string; sort: string; on: { vote: BillVote; position: string }[] };
  const people = new Map<string, Crosser>();
  for (const vote of votes) {
    for (const b of vote.breaks) {
      if (!b.id || !b.name) continue;
      const known = people.get(b.id);
      if (known) known.on.push({ vote, position: b.position });
      else people.set(b.id, { ...b, id: b.id, sort: b.sort ?? b.name, group: `${vote.chamberId}|${b.party}`, on: [{ vote, position: b.position }] });
    }
  }
  const chamberOrder = [...new Set(votes.map((v) => v.chamberId))];
  const groups = new Map<string, Crosser[]>();
  for (const p of [...people.values()].sort((a, b) => a.sort.localeCompare(b.sort, "en") || a.id.localeCompare(b.id))) {
    (groups.get(p.group) ?? groups.set(p.group, []).get(p.group)!).push(p);
  }
  const queues = [...groups].sort(([, a], [, b]) =>
    chamberOrder.indexOf(a[0]!.on[0]!.vote.chamberId) - chamberOrder.indexOf(b[0]!.on[0]!.vote.chamberId) || a[0]!.party.localeCompare(b[0]!.party),
  ).map(([, q]) => q);
  const turns: Crosser[] = [];
  for (let i = 0; turns.length < people.size; i++) for (const q of queues) if (q[i]) turns.push(q[i]!);

  for (const [i, p] of turns.entries()) {
    const newest = p.on[0]!;
    const edge = breakEdge(newest.position, chamberVoteWords(newest.vote.motionKind, newest.vote.motion, newest.vote.chamber), newest.vote.id, day(newest.vote));
    add(
      {
        key: `person:${p.id}`,
        id: p.id,
        kind: "person",
        label: p.name!,
        sublabel: partySuffix(p.party, p.district) || "Legislator",
        href: `/people/${p.id}`,
        party: partyKey(p.party),
      },
      {
        ...edge,
        ...(p.on.length > 1
          ? {
              detail: CONNECTIONS_COPY.brokeOnMany(p.on.length),
              proof: undefined,
              votes: p.on.map(({ vote, position }) => ({ label: `${sideWord(position)} on ${words(vote)}`, href: `/votes/${vote.id}` })),
            }
          : {}),
        ...(i >= VOTE_QUOTAS.breaksOnBill ? { tableOnly: true as const } : {}),
      },
    );
  }
  if (turns.length > VOTE_QUOTAS.breaksOnBill) {
    extra.more.push({ edge: "vote_break", kind: "person", shown: VOTE_QUOTAS.breaksOnBill, total: turns.length, label: "legislators who broke with their party" });
  }

  // What the names cannot say, one chamber at a time.
  for (const id of chamberOrder) {
    const mine = votes.filter((v) => v.chamberId === id);
    const clean = mine.filter((v) => v.breaks.length === 0 && v.sides > 0 && v.noParty === 0);
    if (clean.length) {
      const where = clean[0]!.chamber ? ` in the ${clean[0]!.chamber}` : "";
      const on = listed(clean.map((v) => `${where && v.motionKind === "passage" ? "passage" : motionWords(v.motionKind, v.motion)}, ${day(v)}`), "or");
      extra.voteNotes.push(CONNECTIONS_COPY.nobodyBroke(where, on));
    }
    for (const v of mine) {
      if (v.split.length) extra.voteNotes.push(CONNECTIONS_COPY.splitEvenly(listed(v.split.map(partyMembers), "and"), words(v)));
      const missing = v.breaks.filter((b) => !b.id || !b.name).length;
      const total = v.breaks.length;
      if (missing > 0) {
        // The whole count, because the view may be showing another question's links.
        const names = missing < total ? `${missing} of those names` : missing === 1 ? "that name" : "those names";
        extra.voteNotes.push(
          `${total} ${total === 1 ? "legislator" : "legislators"} voted against their party on ${words(v)}, but Kestrel has not matched ${names} to a legislator's page.`,
        );
      } else if (total === 0 && v.sides === 0) {
        extra.voteNotes.push(`The stored record of the floor vote on ${words(v)} does not say how each member voted.`);
      } else if (total === 0 && v.noParty > 0) {
        extra.voteNotes.push(
          `No vote against a party's majority is stored on ${words(v)}, but the record gives no party for ${v.noParty} of the ${v.sides} votes.`,
        );
      }
    }
  }
}

type MemberSession = { sessionId: string; sessionName: string; rollCalls: number; broke: number; countedAt: string | null };

async function memberVotes(client: ClientBase, center: ConnectionNode, add: Add, extra: VoteExtra) {
  const pairs = await rows<{
    id: string; name: string; kind: string; same: number; compared: number; sessionId: string; sessionName: string;
    party: string | null; district: string | null;
  }>(
    client,
    "conn_member_pairs",
    `select mp.other_id as id, p.full_name as name, mp.kind, mp.same, mp.compared, mp.session_id as "sessionId",
            s.name as "sessionName", r.party, r.district
       from ml.member_vote_pairs mp
       join core.people p on p.id = mp.other_id
       join core.sessions s on s.id = mp.session_id
       left join lateral (
         select pr.party, d.code as district
           from core.person_roles pr left join core.districts d on d.id = pr.district_id
          where pr.person_id = p.id
          order by pr.end_date desc nulls first, pr.start_date desc nulls last
          limit 1
       ) r on true
      where mp.person_id = $1
      order by array_position(array['closest', 'cross_party', 'furthest'], mp.kind), mp.rank`,
    [center.id],
  );
  const words = new Map<string, string[]>();
  for (const r of pairs) words.set(r.id, [...(words.get(r.id) ?? []), PAIR_WORDS[r.kind]!]);
  for (const r of pairs) {
    const [first, ...rest] = words.get(r.id)!;
    add(
      {
        key: `person:${r.id}`,
        id: r.id,
        kind: "person",
        label: r.name,
        sublabel: partySuffix(r.party, r.district) || "Legislator",
        href: `/people/${r.id}`,
        party: partyKey(r.party),
      },
      {
        kind: "votes_with",
        label: `Votes together: ${Math.round((100 * r.same) / r.compared)}% of ${r.compared.toLocaleString("en-US")} contested votes`,
        agreement: { same: r.same, compared: r.compared },
        detail: `${[first, ...rest.map((w) => w.replace("Among", "and among"))].join(" ")}, ${r.sessionName}`,
        proof: { label: "Their voting record", href: `/people/${r.id}?vsession=${r.sessionId}&vote=voted#votes` },
      },
    );
  }

  const session = (
    await rows<MemberSession>(
      client,
      "conn_member_session",
      `select m.session_id as "sessionId", s.name as "sessionName", m.roll_calls as "rollCalls", m.broke, r.refreshed_at::text as "countedAt"
         from ml.member_session_votes m
         join core.sessions s on s.id = m.session_id
         left join ml.member_vote_refreshes r on r.jurisdiction_id = m.jurisdiction_id
        where m.person_id = $1
        order by m.last_voted_on desc, m.session_id desc
        limit 1`,
      [center.id],
    )
  )[0];
  if (!session) {
    extra.voteNotes.push(await noVotesNote(client, center.id));
    return;
  }
  extra.sources.push({ adapter: "kestrel-member-votes", asOf: session.countedAt });
  if (pairs.length === 0) {
    extra.voteNotes.push(
      `No comparison with other legislators is stored: that takes a current seat and at least ${MIN_COMPARED} contested roll calls in common.`,
    );
  }
  const noBreaks = `No vote against their party's majority is stored for the ${session.sessionName}.`;
  if (session.broke === 0) {
    if (center.party !== "ind") extra.voteNotes.push(noBreaks);
    return;
  }

  // Their newest breaks, kept by the votes job (ml.member_newest_breaks, at most eight a session), so
  // the read is the same size whatever the member's history. A vote can be corrected after the count,
  // so each is checked against the casts stored now: only an Aye or a Nay against the party's
  // majority is a break.
  const checked = await rows<{
    voteId: string; votedOn: string; motion: string; motionKind: string; position: string; broke: boolean;
    billId: string | null; identifier: string; title: string; abbr: string; path: string;
  }>(
    client,
    "conn_member_breaks",
    `with top as materialized (
       select n.vote_id, v.id, v.bill_id, v.voted_on, v.voted_at, v.day_seq, v.motion, v.motion_kind, c.position,
              v.id is not null and c.position in ('aye', 'nay') and c.position <> ${partySide("c")} as broke
         from (select vote_id from ml.member_newest_breaks where person_id = $1 and session_id = $2
                order by voted_on desc, vote_id desc limit $3) n
         left join core.votes v on v.id = n.vote_id and v.removed_at is null
         left join core.vote_casts c on c.vote_id = v.id and c.person_id = $1
     )
     select v.vote_id as "voteId", v.voted_on::text as "votedOn", v.motion, v.motion_kind as "motionKind", v.position,
            coalesce(v.broke, false) as broke,
            b.id as "billId", b.identifier, coalesce(b.short_title, b.title) as title, j.abbr, ${BILL_PATH_SQL} as path
       from top v
       left join core.bills b on b.id = v.bill_id and b.removed_at is null
       left join core.jurisdictions j on j.id = b.jurisdiction_id
       left join core.sessions s on s.id = b.session_id
      order by ${NEWEST}`,
    [center.id, session.sessionId, VOTE_QUOTAS.breaksByMember],
  );
  const breaks = checked.filter((r) => r.broke && r.billId);
  // The count is as old as the last refresh: a vote seen here not to be a break leaves it.
  const total = session.broke - checked.filter((r) => !r.broke).length;
  if (total <= 0) {
    extra.voteNotes.push(noBreaks);
    return;
  }
  for (const r of breaks) {
    const billId = r.billId!;
    const title = r.title.replace(/\s+/g, " ").trim();
    add(
      {
        key: `bill:${billId}`,
        id: billId,
        kind: "bill",
        label: `${r.abbr.toUpperCase()} ${r.identifier}`,
        sublabel: title.length > 85 ? `${title.slice(0, 84).trimEnd()}…` : title,
        href: r.path,
      },
      breakEdge(r.position, motionWords(r.motionKind, r.motion), r.voteId, longDate(r.votedOn)),
    );
  }
  // Two breaks on one bill draw one line, so the count left out is of votes with no line of their own.
  const shown = new Set(breaks.map((r) => r.billId)).size;
  if (total > shown) {
    extra.more.push({ edge: "vote_break", kind: "bill", shown, total, label: `votes against their party in the ${session.sessionName}` });
  }
}

/**
 * What can be said of a legislator with no counted vote. Only the chamber's newest five floor roll
 * calls are looked at, so the sentence speaks of those and no others.
 * The casts are counted one roll call at a time: a join under `exists` can be planned as a scan of
 * every cast, betting on an early match that a chamber naming nobody never gives.
 */
async function noVotesNote(client: ClientBase, personId: string): Promise<string> {
  const seat = (
    await rows<{ chamber: string; place: string; federal: boolean; looked: number; linked: number }>(
      client,
      "conn_member_chamber",
      `select ch.name as chamber, j.name as place, j.kind = 'federal' as federal,
              n.looked, n.linked
         from (select chamber_id from core.person_roles where person_id = $1
                order by end_date desc nulls first, start_date desc limit 1) pr
         join core.chambers ch on ch.id = pr.chamber_id
         join core.jurisdictions j on j.id = ch.jurisdiction_id
         cross join lateral (
           select count(*)::int as looked,
                  (count(*) filter (where (select count(*) from core.vote_casts c where c.vote_id = v.id and c.person_id is not null) > 0))::int as linked
             from (select v.id from core.votes v where v.chamber_id = ch.id and ${FLOOR} order by ${NEWEST} limit 5) v
         ) n`,
      [personId],
    )
  )[0];
  const none = "Kestrel has counted no roll call vote by this legislator.";
  if (!seat || seat.linked > 0) return none;
  const where = seat.federal ? `U.S. ${seat.chamber}` : `${seat.place} ${seat.chamber}`;
  if (seat.looked === 0) return `${none} No floor roll call is stored for the ${where}.`;
  const calls = seat.looked === 1 ? "The newest floor roll call" : `The newest ${seat.looked} floor roll calls`;
  return `${none} ${calls} stored for the ${where} ${seat.looked === 1 ? "names" : "name"} no legislator Kestrel can match.`;
}

/** One member's own Aye or Nay on the newest deciding vote of a bill they voted on, else on its newest floor roll call they voted on, or null. */
export async function directCastEdge(client: ClientBase, a: ConnectionNode, b: ConnectionNode): Promise<ConnectionEdge | null> {
  const bill = a.kind === "bill" ? a : b.kind === "bill" ? b : null;
  const person = a.kind === "person" ? a : b.kind === "person" ? b : null;
  if (!bill || !person) return null;
  const r = (
    await rows<{ id: string; votedOn: string; motion: string; motionKind: string; position: string; broke: boolean | null; chamber: string | null }>(
      client,
      "conn_direct_cast",
      `with d as materialized (
         select v.id, v.chamber_id, v.voted_on, v.motion, v.motion_kind, c.vote_id, c.position, c.party_at_vote
           from core.votes v join core.vote_casts c on c.vote_id = v.id and c.person_id = $2
          where v.bill_id = $1 and ${FLOOR} and c.position in ('aye', 'nay')
          order by v.motion_kind = any($3::text[]) desc, ${NEWEST}
          limit 1
       )
       select d.id, d.voted_on::text as "votedOn", d.motion, d.motion_kind as "motionKind", d.position,
              d.position <> ${partySide("d")} as broke,
              case when ch.kind <> 'unicameral' then ch.name end as chamber
         from d join core.chambers ch on ch.id = d.chamber_id`,
      [bill.id, person.id, DECIDING_KINDS],
    )
  )[0];
  if (!r) return null;
  return {
    from: a.key,
    to: b.key,
    kind: "voted",
    label: `Voted ${sideWord(r.position)} on ${chamberVoteWords(r.motionKind, r.motion, r.chamber && chamberShortName(r.chamber))}, ${longDate(r.votedOn)}`,
    side: r.position === "aye" ? "aye" : "nay",
    ...(r.broke ? { detail: `Broke with party: most of their party voted ${otherSide(r.position)}` } : {}),
    proof: { label: "Roll call", href: `/votes/${r.id}` },
  };
}
