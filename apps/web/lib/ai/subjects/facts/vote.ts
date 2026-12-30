// Facts about one roll call (K-726, decision 0702; plan 3.1). The same read the public vote page
// makes (publicVotePage): the tally, each party's Aye and Nay counts and majority, the members who
// voted against their party, the members who changed sides across the bill's roll calls, and the
// split districts. Positions say Aye and Nay (rule 9); a committee report's signatures are never
// counted as votes.
import { publicVotePage } from "@/lib/data/votePage";
import { formatDate } from "@/lib/format";
import { partyKey } from "@/lib/party";
import type { FactsBuilder } from "../facts";
import type { SubjectFact } from "../presets";
import { assemble, clean, fact, positionWord } from "./util";

/** How many people and districts the block names. */
const MAX_BROKE = 10;
const MAX_CHANGED = 10;
const MAX_SPLIT = 10;

function partyName(party: string | null): string {
  const key = partyKey(party);
  if (key === "dem") return "Democrats";
  if (key === "rep") return "Republicans";
  return party ? `Independents (${party})` : "No party";
}

function resultWord(result: "pass" | "fail" | null): string {
  if (result === "pass") return "passed";
  if (result === "fail") return "failed";
  return "result not recorded";
}

export const voteFactsBuilder: FactsBuilder = async (client, voteId) => {
  const body = await publicVotePage({ client }, voteId, null);
  if (!body) return null;
  const { head, seats, split, changed } = body;
  const voteHref = `/votes/${head.id}`;
  const label = `${head.billLabel ? `${head.billLabel}, ` : ""}${head.motion}, ${head.chamberName}, ${formatDate(head.votedOn)}`;
  const facts: SubjectFact[] = [];

  facts.push(fact("vote", `Roll call: ${clean(head.motion)}, ${formatDate(head.votedOn)}, ${head.chamberName}`, voteHref));
  if (head.billPath && head.billLabel) {
    facts.push(fact("bill", `Bill: ${head.billLabel}${head.billTitle ? `, ${clean(head.billTitle)}` : ""}`, head.billPath));
  }
  if (head.recordKind === "roll_call") {
    facts.push(
      fact(
        "result",
        `Result: ${resultWord(head.result)}; Aye ${head.aye}, Nay ${head.nay}, not voting ${head.notVoting}`,
        voteHref,
      ),
    );
  } else {
    facts.push(
      fact(
        "result",
        `Record kind: ${head.recordKind.replace(/_/g, " ")}, not a roll call; no Aye or Nay counts`,
        voteHref,
      ),
    );
  }

  // Only a roll call has Aye and Nay casts. A committee report's signatures and a voice vote's
  // unnamed members are never counted as votes (rule 9; K-726 review).
  if (head.recordKind === "roll_call") {
    // Each party's Aye and Nay counts on this vote, from the seats' stored party and position.
    const parties = new Map<string, { party: string | null; aye: number; nay: number; majority: string | null }>();
    for (const s of seats) {
      const key = s.party ?? "";
      const row = parties.get(key) ?? { party: s.party, aye: 0, nay: 0, majority: s.partyMajority };
      if (s.position === "aye") row.aye += 1;
      if (s.position === "nay") row.nay += 1;
      if (s.partyMajority) row.majority = s.partyMajority;
      parties.set(key, row);
    }
    const partyOrder = ["dem", "rep", "ind"];
    for (const row of [...parties.values()].sort(
      (a, b) => partyOrder.indexOf(partyKey(a.party)) - partyOrder.indexOf(partyKey(b.party)),
    )) {
      if (row.aye + row.nay === 0) continue;
      const majority = row.majority ? `, majority ${positionWord(row.majority)}` : "";
      facts.push(fact("party", `${partyName(row.party)}: Aye ${row.aye}, Nay ${row.nay}${majority}`, voteHref));
    }

    const broke = seats.filter((s) => s.brokeWithParty);
    facts.push(fact("party", `Members against their party majority: ${broke.length}`, voteHref));
    for (const s of broke.slice(0, MAX_BROKE)) {
      const who = s.fullName || s.name;
      const where = s.district ? `, District ${s.district}` : "";
      const majority = s.partyMajority ? ` while the party majority voted ${positionWord(s.partyMajority)}` : "";
      const href = s.personId ? `/people/${s.personId}` : voteHref;
      facts.push(
        fact(
          "party",
          `Against party: ${who}${s.party ? ` (${s.party})` : ""}${where} voted ${positionWord(s.position ?? "")}${majority}`,
          href,
        ),
      );
    }

    if (head.billId) {
      facts.push(fact("changed", `Members who changed sides across the bill's roll calls: ${changed.members.length}`, voteHref));
      for (const m of changed.members.slice(0, MAX_CHANGED)) {
        facts.push(fact("changed", `Changed sides: ${m.name}${m.party ? ` (${m.party})` : ""}`, `/people/${m.personId}`));
      }
    }

    facts.push(fact("split", `Split districts: ${split.length}`, voteHref));
    for (const s of split.slice(0, MAX_SPLIT)) {
      facts.push(fact("split", `District ${s.district}: Aye ${s.aye}, Nay ${s.nay}`, voteHref));
    }
  }

  return { label, asOf: head.asOf ? head.asOf.toISOString() : null, ...assemble(label, facts) };
};
