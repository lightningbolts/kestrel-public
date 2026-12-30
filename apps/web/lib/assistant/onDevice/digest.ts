// K-822: the on-device model misread records it had read correctly. It called H.Res. 1690
// "adopted" when the House voted to table it, gave HB 1960's 86 to 9 vote as "9-86" with the
// parties swapped, and left out sponsors that were in the result. A short summary in plain
// words now comes first in a bill or vote result, worked out from the record itself, so the
// facts a question asks for are stated rather than left for the model to infer. The record
// follows the summary unchanged.
import { isStage, stageLabel } from "@/lib/stages";
import { eventSource, eventText } from "@/lib/eventText";

type Obj = Record<string, unknown>;
const isObj = (v: unknown): v is Obj => typeof v === "object" && v !== null && !Array.isArray(v);
const str = (v: unknown) => (typeof v === "string" ? v.trim() : "");
const day = new Intl.DateTimeFormat("en-US", { month: "short", day: "numeric", year: "numeric", timeZone: "UTC" });
const when = (v: unknown) => {
  const s = str(v);
  if (!/^\d{4}-\d{2}-\d{2}/.test(s)) return s;
  const d = new Date(s.slice(0, 10) + "T00:00:00Z");
  return Number.isNaN(d.getTime()) ? s : day.format(d);
};
const TABLE = /\btable\b/i;
const POSITION_ORDER = ["Aye", "Nay", "Absent", "Excused", "Present", "Not voting"];
const NAME_LIMIT = 15;

/** "Aye 86, Nay 9, Excused 3": every count, in the usual order, zeros left out. */
function tally(counts: unknown): string {
  if (!isObj(counts)) return "";
  const keys = [...POSITION_ORDER.filter((k) => k in counts), ...Object.keys(counts).filter((k) => !POSITION_ORDER.includes(k))];
  return keys.filter((k) => Number(counts[k]) > 0).map((k) => `${k} ${Number(counts[k])}`).join(", ");
}

/** One roll call in a sentence, saying what the motion was and whether it passed. */
function rollCallLine(call: Obj): string {
  const motion = str(call.motion);
  const where = [str(call.chamber), str(call.committee) && `${str(call.committee)} committee`].filter(Boolean).join(", ");
  const result = str(call.result).toLowerCase();
  const outcome = result === "pass" ? "passed" : result === "fail" ? "failed" : result;
  let line = `${when(call.voted_on)}, ${where}${motion ? `, on "${motion}"` : ""}: ${[outcome, tally(call.counts)].filter(Boolean).join(". ")}.`;
  if (TABLE.test(motion)) {
    line += result === "pass"
      ? " This was a vote to table the measure, which set it aside: it was not a vote to adopt it, and the measure was not adopted by this vote."
      : " This was a vote to table the measure, and it failed, so the measure was not set aside.";
  }
  return line;
}

function billSummary(bill: Obj): string[] {
  const lines: string[] = [];
  const title = str(bill.short_title) || str(bill.title);
  const where = [str(bill.jurisdiction), str(bill.session)].filter(Boolean).join(", ");
  lines.push(`${str(bill.identifier)}${where ? ` (${where})` : ""}${title ? `: ${title}` : ""}.`);
  const stage = str(bill.stage);
  if (stage && isStage(stage)) lines.push(`Stage: ${stageLabel(stage, str(bill.state).toLowerCase() || undefined)}.`);

  const sponsors = Array.isArray(bill.sponsors) ? bill.sponsors.filter(isObj) : [];
  if (sponsors.length) {
    const label = (s: Obj) => `${str(s.name)}${str(s.party) ? ` (${str(s.party)})` : ""}`;
    const primary = sponsors.filter((s) => str(s.kind) === "primary");
    const others = sponsors.filter((s) => str(s.kind) !== "primary");
    const parts: string[] = [];
    if (primary.length) parts.push(`primary sponsor${primary.length > 1 ? "s" : ""} ${primary.map(label).join(", ")}`);
    if (others.length) {
      const shown = others.slice(0, 12).map(label).join(", ");
      parts.push(`cosponsors ${shown}${others.length > 12 ? `, and ${others.length - 12} more` : ""}`);
    }
    lines.push(`Sponsors (${sponsors.length}): ${parts.join("; ")}.`);
  } else if (Array.isArray(bill.sponsors)) {
    lines.push("Sponsors: none recorded.");
  }

  const actions = Array.isArray(bill.actions) ? bill.actions.filter(isObj) : [];
  const latest = actions[0];
  if (latest) lines.push(`Latest action, ${when(latest.acted_on)}${str(latest.chamber) ? `, ${str(latest.chamber)}` : ""}: ${str(latest.description)}`);
  const effective = actions.find((a) => /\beffective\b/i.test(str(a.description)));
  if (effective) lines.push(`Effective date, from the action of ${when(effective.acted_on)}: ${str(effective.description)}`);
  const tabled = actions.find((a) => /motion to table.*agreed|\btabled\b/i.test(str(a.description)));
  if (tabled) lines.push(`Tabled ${when(tabled.acted_on)}: ${str(tabled.description)} The measure was set aside, not adopted.`);

  const calls = Array.isArray(bill.roll_calls) ? bill.roll_calls.filter(isObj) : [];
  if (calls.length) {
    lines.push(`Recorded votes (${calls.length}), newest first, each with its vote_id for get_vote:`);
    for (const call of calls.slice(0, 8)) lines.push(`- ${rollCallLine(call)} vote_id ${str(call.vote_id)}`);
  } else if (Array.isArray(bill.roll_calls)) {
    lines.push("Recorded votes: none.");
  }
  return lines;
}

function voteSummary(vote: Obj): string[] {
  const lines = [`${str(vote.identifier) ? `${str(vote.identifier)}, ` : ""}${rollCallLine(vote)}`];
  const members = Array.isArray(vote.members) ? vote.members.filter(isObj) : [];
  if (!members.length) return lines;
  const byParty = new Map<string, Map<string, number>>();
  const byPosition = new Map<string, string[]>();
  for (const m of members) {
    const party = str(m.party) || "No party listed";
    const position = str(m.position) || "Unknown";
    const counts = byParty.get(party) ?? new Map<string, number>();
    counts.set(position, (counts.get(position) ?? 0) + 1);
    byParty.set(party, counts);
    byPosition.set(position, [...(byPosition.get(position) ?? []), str(m.name)]);
  }
  const order = (positions: Iterable<string>) => [...positions].sort((a, b) => {
    const ia = POSITION_ORDER.indexOf(a), ib = POSITION_ORDER.indexOf(b);
    return (ia < 0 ? 99 : ia) - (ib < 0 ? 99 : ib);
  });
  const parties = [...byParty.entries()].sort((a, b) => b[1].size - a[1].size || a[0].localeCompare(b[0]));
  lines.push(`By party: ${parties.map(([party, counts]) => `${party} ${order(counts.keys()).map((p) => `${p} ${counts.get(p)}`).join(", ")}`).join("; ")}.`);
  for (const position of order(byPosition.keys())) {
    const names = byPosition.get(position)!;
    if (names.length <= NAME_LIMIT) lines.push(`${position} (${names.length}): ${names.join(", ")}.`);
  }
  return lines;
}

/** A plain summary of a bill or vote result for the on-device model, or null for other tools. */
/**
 * K-826: "Find Washington bills about data centers" found SB 6231 and others, then searched for
 * people and answered "no results" from that. The bills found are stated first, by number.
 */
const FOUND_LIMIT = 10;
const TITLE_LIMIT = 120;
const ACTION_LIMIT = 140;
const TABLED = /motion to table.*agreed|\btabled\b|laid on the table/i;
const cut = (text: string, limit: number) => (text.length > limit ? text.slice(0, limit - 1).trimEnd() + "…" : text);
function foundSummary(bills: unknown[]): string[] {
  const rows = bills.filter(isObj).filter((b) => str(b.identifier));
  if (!rows.length) return [];
  const line = (b: Obj) => {
    const where = [str(b.jurisdiction) || str(b.state).toUpperCase(), str(b.session)].filter(Boolean).join(", ");
    const stage = isStage(str(b.stage)) ? stageLabel(str(b.stage) as Parameters<typeof stageLabel>[0]) : "";
    const title = str(b.title);
    // A long title is cut, so a big result stays behind its handle (K-769) instead of in the summary.
    const short = title.length > TITLE_LIMIT ? title.slice(0, TITLE_LIMIT - 1).trimEnd() + "…" : title;
    // K-828: the latest action says where the bill is; "H.Res. 1690" was answered from a search
    // without its "laid on the table" action.
    const action = str(b.last_action);
    const latest = action
      ? `. Latest action${str(b.last_action_on) ? `, ${when(b.last_action_on)}` : ""}: ${cut(action, ACTION_LIMIT)}${TABLED.test(action) ? " It was tabled, so it was not adopted." : ""}`
      : "";
    return `- ${str(b.identifier)}${where ? ` (${where})` : ""}${stage ? `, ${stage}` : ""}: ${short}${latest}`;
  };
  const more = rows.length > FOUND_LIMIT ? [`And ${rows.length - FOUND_LIMIT} more in the record below.`] : [];
  return [`Kestrel found ${rows.length} bill${rows.length === 1 ? "" : "s"}. Name them by number in the answer:`, ...rows.slice(0, FOUND_LIMIT).map(line), ...more];
}

/**
 * K-828: "How has Chris Corry voted recently?" read 50 votes and answered that the text did not
 * say. The member's votes are stated first, newest first, with the position in words.
 */
const VOTES_LIMIT = 10;
function personVotesSummary(value: Obj): string[] {
  const votes = (Array.isArray(value.votes) ? value.votes : []).filter(isObj);
  const session = isObj(value.session) ? str(value.session.name) : "";
  if (!votes.length) return [`No recorded votes${session ? ` in the ${session}` : ""}.`];
  const line = (v: Obj) => {
    const bill = [str(v.bill_identifier), str(v.bill_title) && cut(str(v.bill_title), 80)].filter(Boolean).join(", ");
    const result = str(v.result).toLowerCase();
    const outcome = result === "pass" ? "passed" : result === "fail" ? "failed" : result;
    return `- ${when(v.voted_on)}${bill ? `, ${bill}` : ""}${str(v.motion) ? `, on "${str(v.motion)}"` : ""}: voted ${str(v.position) || "unknown"}${outcome ? `; the motion ${outcome}` : ""}${tally(v.counts) ? ` (${tally(v.counts)})` : ""}.`;
  };
  const head = `This member's recorded votes${session ? ` in the ${session}` : ""}, newest first (${votes.length} on this page):`;
  return [head, ...votes.slice(0, VOTES_LIMIT).map(line)];
}

/**
 * K-838: "Who serves on the Washington House Finance committee?" read the committee, then read it
 * again by id, then read a member, because the raw record buried the member list. The summary names
 * the committee, its leaders and members, and its next hearing, so one read answers the question.
 */
function committeeSummary(value: Obj): string[] {
  const c = isObj(value.committee) ? value.committee : {};
  const members = (Array.isArray(c.members) ? c.members : []).filter(isObj);
  const name = [str(c.jurisdiction) || str(c.state), str(c.chamber), str(c.name)].filter(Boolean).join(" ");
  const lead = members.filter((m) => str(m.role) && !/^member$/i.test(str(m.role)));
  const who = (m: Obj) => `${str(m.name)}${str(m.party) ? ` (${str(m.party).charAt(0)})` : ""}`;
  const next = (Array.isArray(value.upcoming) ? value.upcoming : []).filter(isObj)[0];
  return [
    `${name || "This committee"}${str(c.session) ? `, ${str(c.session)}` : ""}.`,
    lead.length ? `Leaders: ${lead.map((m) => `${who(m)}, ${str(m.role).toLowerCase()}`).join("; ")}.` : "",
    members.length ? `Members (${members.length}): ${members.map(who).join(", ")}.` : "No members are recorded.",
    next ? `Next hearing: ${when(next.day)}${str(next.time) ? ` at ${str(next.time)}` : ""}${str(next.location) ? `, ${str(next.location)}` : ""}${str(next.status) && !/^scheduled$/i.test(str(next.status)) ? ` (${str(next.status)})` : ""}.` : "No upcoming hearing is scheduled.",
  ].filter(Boolean);
}

/** K-828: "Compare how Chris Corry and Drew Stokesbary voted" read the comparison, then answered from an empty call. */
function compareSummary(value: Obj): string[] {
  const s = isObj(value.summary) ? value.summary : {};
  const people = (Array.isArray(value.people) ? value.people : []).filter(isObj).map((p) => str(p.name)).filter(Boolean);
  const session = isObj(value.session) ? str(value.session.name) : "";
  const n = (k: string) => Number(s[k] ?? 0);
  const pct = (a: number, b: number) => (b > 0 ? ` (${Math.round((a / b) * 100)}%)` : "");
  if (str(value.mode) === "two_people" && people.length >= 2) {
    return [
      `${people[0]} and ${people[1]}${session ? `, ${session}` : ""}: both voted Aye or Nay on ${n("compared")} roll calls.`,
      `They voted the same way on ${n("agreed")}${pct(n("agreed"), n("compared"))} and differently on ${n("disagreed")}${pct(n("disagreed"), n("compared"))}.`,
    ];
  }
  if (people.length) {
    return [`${people[0]}${session ? `, ${session}` : ""}: voted with the ${str(value.party) || "party"} majority on ${n("withParty")} of ${n("eligible")} roll calls${pct(n("withParty"), n("eligible"))} and against it on ${n("broke")}.`];
  }
  return [];
}

/**
 * K-830: "What bills has Chris Corry sponsored this session?" found the member with search_people,
 * then answered that the records had no bills. Each person line says how to list their bills.
 */
function peopleSummary(people: unknown[]): string[] {
  const rows = people.filter(isObj).slice(0, 5);
  if (!rows.length) return ["No person matched."];
  return rows.map((p) => {
    const where = [str(p.party), str(p.chamber), str(p.legislature) || str(p.state), str(p.district) && `district ${str(p.district)}`].filter(Boolean).join(", ");
    return `- ${str(p.name)}${where ? ` (${where})` : ""}, person_id ${str(p.person_id)}. Their bills: find_bills with sponsor ${str(p.person_id)}. Their votes: get_person_votes.`;
  });
}

/** K-830: "What changed on my bills this week?" read 100 raw events and timed out writing the answer. */
const EVENTS_LIMIT = 10;
function eventsSummary(value: Obj): string[] {
  const events = (Array.isArray(value.events) ? value.events : []).filter(isObj);
  if (!events.length) return ["No changes on the workspace's bills in this period."];
  // K-831: each change in the activity feed's own words ("Moved to passed the House"); the model
  // had turned the type code stage.changed into "was staged changed".
  const kind = (e: Obj) => {
    const event = { type: str(e.type), dedupeKey: "", payload: isObj(e.details) ? e.details : {}, abbr: str(e.state).toLowerCase() };
    const words = eventText(event);
    if (words === str(e.type)) return str(e.type).replace(/[._]/g, " ");
    // The model has no source line beside the words, so it keeps the source with them.
    const source = eventSource(event);
    return source ? `${words} (${source})` : words;
  };
  const line = (e: Obj) => {
    const bill = [str(e.identifier), str(e.title) && cut(str(e.title), 70)].filter(Boolean).join(", ");
    return `- ${when(e.occurred_on)}${bill ? `, ${bill}` : ""}: ${cut(kind(e), 160)}`;
  };
  return [`${events.length} changes on the workspace's bills${events.length > EVENTS_LIMIT ? `; the ${EVENTS_LIMIT} newest` : ""}:`, ...events.slice(0, EVENTS_LIMIT).map(line)];
}

export function summarize(tool: string, value: unknown): string | null {
  if (!isObj(value)) return null;
  if (tool === "get_person" && str(value.name)) {
    const rows = (v: unknown) => Array.isArray(v) ? v.filter(isObj) : [];
    const committees = rows(value.committees).map(c => str(c.name)).filter(Boolean);
    const bills = rows(value.bills).slice(0, 3).map(b => [str(b.identifier), cut(str(b.title), 90)].filter(Boolean).join(" — "));
    const votes = rows(value.votes).slice(0, 3).map(v => [str(v.identifier), str(v.motion), str(v.position)].filter(Boolean).join(", "));
    return [
      [value.name, value.party, value.chamber, value.jurisdiction || value.state, value.district && "district " + value.district].filter(Boolean).join(", "),
      committees.length && "Committees: " + committees.join(", "),
      typeof value.bills_total === "number" && "Sponsored bills: " + value.bills_total,
      bills.length && "Recent sponsored bills: " + bills.join("; "),
      votes.length && "Recent votes: " + votes.join("; "),
    ].filter(Boolean).join("\n");
  }
  const lines = tool === "get_bill" && str(value.identifier)
    ? billSummary(value)
    : tool === "get_vote" && (isObj(value.counts) || Array.isArray(value.members))
      ? voteSummary(value)
      : (tool === "search_bills" || tool === "find_bills" || tool === "get_list") && Array.isArray(value.bills)
        ? foundSummary(value.bills)
        : tool === "get_person_votes" && Array.isArray(value.votes)
          ? personVotesSummary(value)
          : tool === "get_committee" && isObj(value.committee)
            ? committeeSummary(value)
          : tool === "compare_votes" && isObj(value.summary)
            ? compareSummary(value)
            : tool === "search_people" && Array.isArray(value.people)
              ? peopleSummary(value.people)
              : tool === "recent_events" && Array.isArray(value.events)
                ? eventsSummary(value)
                : null;
  return lines?.length ? `Summary of this record, in plain words:\n${lines.join("\n")}` : null;
}
