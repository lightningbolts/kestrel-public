// The facts block for "Vote outlook" (K-700, decision 0681): only what Kestrel has stored about the
// bill, never a model's guess. The sponsors with their parties, each chamber's party split today,
// the bill's committee and floor roll calls so far (counts by position, Aye and Nay), and its
// current stage. Read through the existing data helpers on a public connection (withPublic), so no
// workspace row can reach it. Returns compact text for the prompt and the list of facts used, which
// the panel shows beside the answer.
import type { ClientBase } from "pg";
import { billDetail, billVoteCounts, chambersFor } from "@/lib/data/bills";
import { billSponsors } from "@/lib/data/public";
import { sitting } from "@/lib/data/roles";
import { isStage, stageLabel } from "@/lib/stages";

export type Fact = { kind: "stage" | "sponsor" | "party_split" | "committee_vote" | "floor_vote"; text: string };

export type Facts = { text: string; facts: Fact[] };

/** How many sponsors and roll calls the block names, so a long bill's block stays compact. */
const MAX_SPONSORS = 12;
const MAX_VOTES = 12;

/** The position names the facts use: Aye and Nay (AGENTS.md rule 9), the rest as stored. */
function positionWord(p: string): string {
  if (p === "aye") return "Aye";
  if (p === "nay") return "Nay";
  return p.replace(/_/g, " ").replace(/^\w/, (c) => c.toUpperCase());
}

/** The order positions are listed in: Aye, Nay, then the rest by name. */
function positionOrder(a: string, b: string): number {
  const rank = (p: string) => (p === "aye" ? 0 : p === "nay" ? 1 : 2);
  return rank(a) - rank(b) || a.localeCompare(b);
}

/** Each chamber's sitting members counted by party, today. */
async function partySplits(client: ClientBase, jurisdictionId: string): Promise<{ chamber: string; parties: [string, number][] }[]> {
  const chambers = await chambersFor({ client }, jurisdictionId);
  if (chambers.length === 0) return [];
  const { rows } = await client.query<{ chamberId: string; party: string | null; n: number }>(
    `select r.chamber_id as "chamberId", r.party, count(*)::int as n
       from core.person_roles r
      where r.chamber_id = any($1::text[]) and r.voting and ${sitting("r")}
      group by r.chamber_id, r.party
      order by r.chamber_id, count(*) desc, r.party`,
    [chambers.map((c) => c.id)],
  );
  return chambers
    .map((c) => ({
      chamber: c.name,
      parties: rows.filter((r) => r.chamberId === c.id).map((r) => [r.party ?? "No party", Number(r.n)] as [string, number]),
    }))
    .filter((c) => c.parties.length > 0);
}

/** The stored facts about `billId`, or null for no such bill. */
export async function voteFacts(client: ClientBase, billId: string): Promise<Facts | null> {
  const bill = await billDetail({ client }, billId);
  if (!bill) return null;
  const facts: Fact[] = [];
  if (isStage(bill.stage)) {
    facts.push({
      kind: "stage",
      text: `Current stage: ${stageLabel(bill.stage, bill.abbr)}${bill.lastActionOn ? ` (last action ${bill.lastActionOn})` : ""}`,
    });
  }
  const sponsors = await billSponsors(client, billId);
  for (const s of sponsors.slice(0, MAX_SPONSORS)) {
    const role = s.kind === "primary" ? "Primary sponsor" : s.kind === "floor" ? "Floor sponsor" : "Cosponsor";
    facts.push({ kind: "sponsor", text: `${role}: ${s.name}${s.party ? ` (${s.party})` : ""}` });
  }
  if (sponsors.length > MAX_SPONSORS) {
    const byParty = new Map<string, number>();
    for (const s of sponsors) byParty.set(s.party ?? "No party", (byParty.get(s.party ?? "No party") ?? 0) + 1);
    facts.push({
      kind: "sponsor",
      text: `All ${sponsors.length} sponsors by party: ${[...byParty].map(([p, n]) => `${n} ${p}`).join(", ")}`,
    });
  }
  for (const split of await partySplits(client, bill.jurisdictionId)) {
    facts.push({
      kind: "party_split",
      text: `${split.chamber} seats today: ${split.parties.map(([p, n]) => `${n} ${p}`).join(", ")}`,
    });
  }
  const { votes, counts } = await billVoteCounts({ client }, billId);
  // Oldest first, so the block reads as the bill's history.
  for (const v of [...votes].reverse().slice(-MAX_VOTES)) {
    const tally = new Map<string, number>();
    for (const c of counts) if (c.voteId === v.id) tally.set(c.position, (tally.get(c.position) ?? 0) + c.n);
    const fromCasts = [...tally].sort(([a], [b]) => positionOrder(a, b));
    const reported = Object.entries(v.reportedCounts ?? {}).sort(([a], [b]) => positionOrder(a, b));
    const shown = (fromCasts.length ? fromCasts : reported).map(([p, n]) => `${n} ${positionWord(p)}`).join(", ");
    const result = v.result === "pass" ? "passed" : v.result === "fail" ? "failed" : "result not recorded";
    const where = v.committeeName ? `${v.committeeName} committee` : `${v.chamberName} floor`;
    facts.push({
      kind: v.committeeName ? "committee_vote" : "floor_vote",
      text: `${where} roll call, ${v.votedOn}, ${v.motion}: ${shown || "no counts recorded"}; ${result}`,
    });
  }
  const head = `${bill.abbr.toUpperCase()} ${bill.identifier}, ${bill.sessionName}: ${bill.title}`;
  return { text: [head, ...facts.map((f) => `- ${f.text}`)].join("\n"), facts };
}
