import { isPlainObject } from "./handles";
import type { AssistantSubject } from "./rules";
import { repairToolArgs } from "./subjectArgs";

const VOTE_QUESTION = /\b(vot(?:e[ds]?|ing)|roll[ -]?calls?|ayes?|nays?|oppos(?:e[ds]?|ition)|support(?:s|ed|ers)?)\b/i;
/** "Who broke with their party?", "party-line defectors", "which Republicans crossed over" (K-1180). */
const PARTY_BREAK = /\b(?:br(?:oke|eak|eaks|oken|eaking)\b[^.?!]{0,40}\bpart(?:y|ies)|part(?:y|ies)[ -](?:breaks?|lines?|unity|splits?)|cross(?:ed|ing)? (?:over|the aisle|part(?:y|ies))|defect(?:ed|ors?|ions?)|dissent(?:ed|ers?)?|against (?:their|his|her|the) (?:own )?party)\b/i;
/** The rule of core.vote_party_majorities: these have no majority to break with. */
const PARTISAN = /^(?!independent|nonpartisan|no party)\S/i;
const asksVotes = (question: string) => VOTE_QUESTION.test(question) || PARTY_BREAK.test(question);

/** A first answer about "it" cannot skip the page's roll calls. Leave other bills to lookup. */
export function contextVoteBill(question: string, subject?: AssistantSubject | null): string | undefined {
  if (subject?.type !== "bill" || !asksVotes(question)) return;
  const named = question.match(/\b[a-z.]{1,6}[- ]?\d{2,6}\b/i)?.[0];
  const args = repairToolArgs("get_bill", named ? { bill_id: named } : {}, subject);
  return args.bill_id === subject.id ? subject.id : undefined;
}

/** A bill text lookup cannot supply roll-call IDs. Only redirect the initial lookup. */
export function voteLookup(question: string, name: string, args: Record<string, unknown>) {
  if (name === "get_bill_text" && asksVotes(question)) {
    return { name: "get_bill", args: { bill_id: args.bill_id } };
  }
  return { name, args };
}

/** Fetch the two chambers directly. For longer histories the model can request other motions. */
export function billVoteIds(question: string, bill: unknown): string[] {
  if (!asksVotes(question)) return [];
  if (!isPlainObject(bill) || !Array.isArray(bill.roll_calls)) return [];
  const calls = bill.roll_calls.filter(isPlainObject);
  const floor = calls.filter((row) => !row.committee);
  const committee = calls.filter((row) => row.committee);
  const group = /\bcommittee\b/i.test(question) ? committee : floor;
  const chamberName = question.match(/\b(house|senate)\b/gi);
  const rows = group.length ? group : calls;
  const chambers = new Map<string, string>();
  // get_bill supplies newest first within each group.
  const passage = rows.filter((row) => /final passage/i.test(String(row.motion)));
  for (const row of [...passage, ...rows]) {
    if (typeof row.vote_id !== "string") continue;
    const chamber = String(row.chamber ?? row.vote_id);
    if (chamberName?.length === 1 && row.chamber && !chamber.toLowerCase().includes(chamberName[0]!.toLowerCase())) continue;
    if (!chambers.has(chamber)) chambers.set(chamber, row.vote_id);
  }
  return [...chambers.values()].slice(0, 2);
}

type Member = Record<string, unknown>;
export const NO_PARTY = "No party listed";
/** "Aye", "Nay", or null for a tie, an independent, or no party. */
export function partyMajority(party: string, { Aye = 0, Nay = 0 }: Record<string, number>): "Aye" | "Nay" | null {
  return !PARTISAN.test(party) || Aye === Nay ? null : Aye > Nay ? "Aye" : "Nay";
}
const words = (v: unknown) => (typeof v === "string" ? v.trim() : typeof v === "number" ? String(v) : "");
const seat = (m: Member) => [words(m.party), words(m.district)].filter(Boolean).join(", ");
export const named = (m: Member) => `${words(m.name)}${seat(m) ? ` (${seat(m)})` : ""}`;

/**
 * Each party's counts and majority, and the members who voted against theirs, worked out from the
 * casts (K-1180). The same rule as core.vote_cast_flags: only Aye and Nay count, a tie has no
 * majority, and a member who is not of a party that has one cannot break with it.
 */
export function partySplit(members: readonly Member[]) {
  const parties = new Map<string, Record<string, number>>();
  for (const m of members) {
    const party = words(m.party) || NO_PARTY;
    const counts = parties.get(party) ?? {};
    const position = words(m.position) || "Unknown";
    counts[position] = (counts[position] ?? 0) + 1;
    parties.set(party, counts);
  }
  const majority = (party: string) => partyMajority(party, parties.get(party) ?? {});
  return {
    by_party: [...parties].map(([party, counts]) => ({ party, counts, majority: majority(party) })),
    broke_with_party: members.filter((m) => {
      const most = majority(words(m.party));
      return most !== null && (m.position === "Aye" || m.position === "Nay") && m.position !== most;
    }).map((m) => `${named(m)}: ${words(m.position)}`),
  };
}

/** Every "Name (party, district)" in the answer as the roll call has it, not as a model recalls it (K-1180). */
export function withTrueSeats(answer: string, members: Iterable<Member>): string {
  const seats = new Map<string, string | null>();
  for (const m of members) {
    const name = words(m.name), at = seat(m);
    if (!name || !at) continue;
    // Two members of one name cannot be told apart here, so neither is touched.
    seats.set(name, seats.has(name) && seats.get(name) !== at ? null : at);
  }
  if (!seats.size) return answer;
  return answer.replace(SEAT, (whole, party: string, at: number) => {
    const before = answer.slice(Math.max(0, at - 80), at).replace(/[*_\]]+$/, "");
    let best = "";
    for (const name of seats.keys()) if (name.length > best.length && before.endsWith(name)) best = name;
    const true_ = best ? seats.get(best) : null;
    if (!true_) return whole;
    // A short "(R)" says nothing of the district; only a wrong letter is put right.
    return /^[A-Z]$/.test(party) && !/[,-]/.test(whole) ? ` (${true_.charAt(0)})` : ` (${true_})`;
  });
}
const SEAT = / \((Democrat(?:ic)?|Republican|Independent|[DRI])(?:[,-][^()]{0,40})?\)/g;

/** Large roll calls become preview handles. Keep all names visible alongside the preview. */
export function withVoteNames(name: string, value: unknown, shown: unknown): unknown {
  if (name !== "get_vote" || !isPlainObject(shown) || !isPlainObject(value) || !Array.isArray(value.members)) return shown;
  // K-1180: the names alone were kept, so "Who broke with their party?" was answered with "the
  // records do not state party", and parties and districts were filled in from a model's memory.
  const split = partySplit(value.members.filter(isPlainObject));
  if (!shown.handle) return { ...shown, ...split };
  const names: Record<string, string[]> = Object.create(null);
  for (const member of value.members.filter(isPlainObject)) {
    if (typeof member.name === "string") (names[String(member.position)] ??= []).push(named(member));
  }
  return { ...shown, ...split, names_by_position: names };
}

/** Only a successful, empty list is evidence of no recorded roll calls. */
export function emptyVoteAnswer(question: string, name: string, value: unknown) {
  if ((name !== "get_vote" && name !== "get_bill") || !asksVotes(question)) return;
  if (isPlainObject(value) && typeof value.identifier === "string" && Array.isArray(value.roll_calls) && !value.roll_calls.length) {
    return `No recorded roll call for ${value.identifier} in Kestrel yet`;
  }
}

const voteDate = new Intl.DateTimeFormat("en-US", {
  month: "short", day: "numeric", year: "numeric", timeZone: "UTC",
});

export function rollCallLabel(call: Record<string, unknown>) {
  const motion = typeof call.motion === "string" ? call.motion.trim().replace(/^Final passage/i, "final passage") : "";
  const heading = [call.chamber, motion].filter(Boolean).join(" ");
  const date = call.voted_on && voteDate.format(new Date(String(call.voted_on)));
  const counts = call.counts;
  const tally = isPlainObject(counts) ? ["Aye", "Nay"].filter(p => typeof counts[p] === "number")
    .map(p => counts[p] + " " + p).join(", ") : "";
  return [[heading, date].filter(Boolean).join(", "), tally].filter(Boolean).join(": ");
}

export function voterPosition(question: string) {
  if (PARTY_BREAK.test(question)) return;
  if (/\b(why|explain|compare|how many)\b/i.test(question)) return;
  if (!/\b(who|which (?:members|legislators|senators|representatives)|list)\b/i.test(question)) return;
  const nay = /\b(against|nays?|no|opposed?)\b/i.test(question);
  const aye = /\b(voted? for|ayes?|yes|in favor|supported)\b/i.test(question);
  if (nay !== aye) return nay ? "Nay" : "Aye";
}

/** A question only about who broke with their party; one that also asks for something else is the model's. */
function asksOnlyBreaks(question: string) {
  return PARTY_BREAK.test(question) && /^\W*(?:who|which|did|list|show|name)\b/i.test(question) && question.length < 160
    && !/\b(?:why|explain|compare|how|committees?|and|districts?|states?|usually|often|other|democrats?|republicans?)\b/i.test(question);
}

/** Who broke with their party on each of a bill's roll calls, from the counts and never from a model (K-1180). */
export function partyBreakAnswer(question: string, value: unknown): string | undefined {
  if (!asksOnlyBreaks(question) || !isPlainObject(value) || !Array.isArray(value.roll_calls)) return;
  const chamber = question.match(/\b(house|senate)\b/gi);
  const calls = value.roll_calls.filter(isPlainObject)
    .filter((call) => chamber?.length !== 1 || String(call.chamber).toLowerCase().includes(chamber[0]!.toLowerCase()));
  const groups: string[] = [];
  for (const call of calls) {
    if (!call.label || !Array.isArray(call.by_party) || !Array.isArray(call.broke_with_party)) return;
    const sides = call.by_party.filter(isPlainObject).filter((p) => p.majority);
    // Signatures and roll calls without members' parties show no break either way.
    if (!sides.length) continue;
    const split = sides.map((p) => {
      const counts = isPlainObject(p.counts) ? p.counts : {};
      return `${p.party} ${Number(counts.Aye ?? 0)} Aye, ${Number(counts.Nay ?? 0)} Nay`;
    }).join("; ");
    const broke = call.broke_with_party.map((name) => `- ${name}`).join("\n");
    groups.push(`[${call.label}](${call.source})\nBy party: ${split}.\n\n${broke || "Nobody broke with their party."}`);
  }
  if (groups.length) return [`[${value.identifier}](${value.source})`, ...groups].join("\n\n");
}

/** Only a stand-alone bill vote lookup has everything needed for a voter list. */
export function voterAnswer(question: string, value: unknown) {
  const breaks = partyBreakAnswer(question, value);
  if (breaks) return breaks;
  const position = voterPosition(question);
  if (!position || !isPlainObject(value) || !Array.isArray(value.roll_calls)) return;
  const chamber = question.match(/\b(house|senate)\b/gi);
  const calls = value.roll_calls.filter(isPlainObject)
    .filter(call => chamber?.length !== 1 || String(call.chamber).toLowerCase().includes(chamber[0]!.toLowerCase()))
    .sort((a, b) => String(b.voted_on).localeCompare(String(a.voted_on)));
  const groups: string[] = [];
  for (const call of calls) {
    const names = call[position];
    if (!call.label || !Array.isArray(names)) return;
    if (!names.length && isPlainObject(call.counts) && call.counts[position] === 0) continue;
    groups.push(`[${call.label}](${call.source})\n${position}: ${names.join(", ") || "Names unavailable"}`);
  }
  if (calls.length && !groups.length) {
    return `No ${position} votes in these roll calls for [${value.identifier}](${value.source}).`;
  }
  if (groups.length) return [`[${value.identifier}](${value.source})`, ...groups].join("\n\n");
}
