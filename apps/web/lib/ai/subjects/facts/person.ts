// Facts about one legislator (K-726, decision 0702; plan 3.1). Read through the same helpers the
// person page uses, on the request's public connection: the seat and chamber, committee seats, the
// bills they prime-sponsor, and their voting record from ml.member_session_votes,
// ml.member_party_breaks and ml.member_party_unity. Never ml.legislator_scores (no writer;
// scoresFor is not called). A missing person is null.
import type { ClientBase } from "pg";
import { districtLabel, memberById, committeesFor, countSponsoredBills, sponsoredBills } from "@/lib/data/people";
import { voteRecord } from "@/lib/data/voteRecord";
import { honorific } from "@/lib/data/follows";
import { formatCount, formatDate, formatPercent, plural } from "@/lib/format";
import { partyLetter } from "@/lib/party";
import { isStage, stageLabel } from "@/lib/stages";
import type { FactsBuilder } from "../facts";
import type { SubjectFact } from "../presets";
import { assemble, clean, countText, fact, newestIso, roleWord } from "./util";

/** How many committees, sessions, bills, and party breaks the block names. */
const MAX_COMMITTEES = 12;
const MAX_SESSIONS = 6;
const MAX_SPONSORED = 40;
const MAX_BREAKS = 10;

type UnityRow = {
  sessionId: string;
  chamberId: string;
  chamberName: string;
  withParty: number;
  eligible: number;
  broke: number;
  unity: string | number;
  votesComputedAt: Date | null;
};

/**
 * The person's party unity by session and chamber, from ml.member_party_unity, with the newest
 * ml.member_session_votes computed_at beside it. Both are read by person_id, the first column of
 * each table's primary key: a few rows for one person, no scan. One statement. The chamber's name
 * distinguishes a member who held two chambers in one session.
 */
export const PERSON_UNITY_SQL = `with u as (
       select u.session_id as "sessionId", u.chamber_id as "chamberId", c.name as "chamberName",
              u.with_party as "withParty", u.eligible, u.broke_with_party as broke, u.unity
         from ml.member_party_unity u
         join core.chambers c on c.id = u.chamber_id
        where u.person_id = $1
     ), v as (
       select max(computed_at) as "votesComputedAt"
         from ml.member_session_votes
        where person_id = $1
     )
     select v."votesComputedAt", u.*
       from v left join u on true
      order by u."sessionId" desc nulls last, u."chamberId"`;

async function partyUnity(client: ClientBase, personId: string): Promise<UnityRow[]> {
  const { rows } = await client.query<UnityRow>(PERSON_UNITY_SQL, [personId]);
  return rows;
}

export const personFacts: FactsBuilder = async (client, personId) => {
  const m = await memberById(client, personId);
  if (!m) return null;
  const committees = (await committeesFor(client, [personId])).get(personId) ?? [];
  const billTotal = await countSponsoredBills(client, personId);
  const bills = await sponsoredBills(client, personId, MAX_SPONSORED);
  // "Broke with party" gives the newest session's figures and the roll calls behind its break
  // count, so the block names actual roll calls rather than a bare number.
  const record = await voteRecord(client, personId, { session: null, filter: "broke", q: "", before: null }, MAX_BREAKS);
  const unity = await partyUnity(client, personId);

  const heading = m.name.replace(/\s*\((?:Deceased|Died)\)\s*$/i, "");
  const party = m.party ? ` (${partyLetter(m.party)})` : "";
  const seat = districtLabel(m);
  const where = [m.jurisdictionName, m.chamberName].filter(Boolean).join(" ");
  const label = `${honorific(m.kind)} ${heading}${party}, ${where}${seat ? `, ${seat}` : ""}`.trim();
  const personHref = `/people/${personId}`;
  const facts: SubjectFact[] = [];

  facts.push(fact("profile", `Party: ${m.party ?? "not recorded"}`, personHref));
  if (seat || m.since) {
    facts.push(
      fact(
        "profile",
        `Seat: ${seat || "not recorded"}${m.since ? `; in office since ${formatDate(m.since)}` : ""}`,
        personHref,
      ),
    );
  }
  for (const c of committees.slice(0, MAX_COMMITTEES)) {
    facts.push(
      fact(
        "committee",
        `Committee: ${c.name} (${roleWord(c.role)})${c.chamberName ? `, ${c.chamberName}` : ""}`,
        `/committees/${c.committeeId}`,
      ),
    );
  }
  if (committees.length === 0) facts.push(fact("committee", "Committees: not recorded", personHref));
  // The voting record and party unity come before the sponsored list: a long list of bill titles
  // must never push them out of the block (K-726 review).
  if (record.session) {
    const sessionHref = `${personHref}?vsession=${record.session.id}#votes`;
    facts.push(
      fact(
        "votes",
        `Voting record, ${record.session.name}: voted on ${plural(record.stats.voted, "roll call")}, missed ${
          record.stats.missed === 0 ? "none" : formatCount(record.stats.missed)
        }, broke with party on ${record.stats.broke === 0 ? "none" : formatCount(record.stats.broke)}`,
        sessionHref,
      ),
    );
    for (const s of record.sessions.slice(0, MAX_SESSIONS)) {
      facts.push(fact("votes", `${s.name}: ${plural(s.rollCalls, "roll call")}`, `${personHref}?vsession=${s.id}#votes`));
    }
    const sessionId = record.session.id;
    // Only the newest session's unity counts. Another session's figures must never appear under
    // this session's name, and a member who held two chambers gets one line for each.
    const rows = unity.filter((row) => row.sessionId === sessionId);
    const votesHref = `${personHref}?vsession=${sessionId}&vote=voted#votes`;
    if (rows.length === 0) {
      facts.push(fact("unity", "Party unity: not recorded", votesHref));
    } else {
      for (const u of rows) {
        facts.push(
          fact(
            "unity",
            `Party unity, ${record.session.name}, ${u.chamberName}: ${countText(Number(u.withParty))} of ${countText(
              Number(u.eligible),
            )} Aye and Nay votes with the party majority (${formatPercent(Number(u.unity) * 100)})`,
            votesHref,
          ),
        );
      }
    }
    for (const r of record.rows) {
      facts.push(
        fact(
          "break",
          `Broke with party: ${formatDate(r.votedOn)}, ${clean(r.motion)}${r.billIdentifier ? ` (${r.billIdentifier})` : ""}`,
          `/votes/${r.voteId}`,
        ),
      );
    }
  } else {
    facts.push(fact("votes", "Voting record: not recorded", `${personHref}#votes`));
    facts.push(fact("unity", "Party unity: not recorded", `${personHref}#votes`));
  }
  facts.push(fact("sponsor", `Bills sponsored: ${formatCount(billTotal)}`, `${personHref}#bills`));
  for (const b of bills) {
    const stage = isStage(b.stage) ? ` (${stageLabel(b.stage, b.abbr)})` : "";
    facts.push(fact("sponsor", `Sponsored: ${b.identifier}, ${clean(b.title)}${stage}`, b.path));
  }

  // The as-of is the profile's own time and the voting data's, never the time Kestrel last read
  // the legislature (K-727): that moves after every ingest run, without the subject changing.
  const asOf = newestIso(m.asOf, unity[0]?.votesComputedAt ?? null);
  return { label, asOf, ...assemble(label, facts) };
};
