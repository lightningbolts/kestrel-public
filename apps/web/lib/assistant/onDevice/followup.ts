import { stateCode } from "../coerce";
import type { AssistantSubject } from "../rules";
import { billInQuestion, committeeInQuestion, personInQuestion } from "../subjectArgs";

export type ChatSubject = AssistantSubject & { state?: string; workspace?: string };
type Row = Record<string, unknown>;
const row = (v: unknown): v is Row => !!v && typeof v === "object" && !Array.isArray(v);
const text = (v: unknown) => typeof v === "string" ? v : "";
const compact = (s: string) => s.toLowerCase().replace(/[^a-z0-9]/g, "");

/** Keep one resolved record. Never promote a nested sponsor, roll call or arbitrary search hit. */
export function readSubject(tool: string, value: unknown, question: string): ChatSubject | undefined {
  if (!row(value)) return;
  let record = value;
  if (tool === "get_committee" && row(value.committee)) record = value.committee;
  if (tool === "get_hearings" && Array.isArray(value.hearings)) {
    const hearings = value.hearings.filter(row);
    const first = hearings[0];
    if (first && hearings.every(h => h.committee_id === first.committee_id)) {
      record = { ...first, name: first.committee };
    }
  }
  if (tool === "get_person_votes") record = { ...value, name: personInQuestion(question) };
  if (tool === "get_bill_text") record = { ...value, identifier: billInQuestion(question)?.bill_id };
  if (tool === "get_list" && Array.isArray(value.candidates)) record = value.candidates[0];
  const matches = tool === "search_people" ? value.people : /^(find|search)_bills$/.test(tool) ? value.bills : null;
  if (Array.isArray(matches)) {
    const asked = compact(billInQuestion(question)?.bill_id ?? question);
    const hits = matches.filter(row).filter(r => {
      const title = text(r.identifier ?? r.name);
      return title && (r.identifier ? asked === compact(title) : asked.includes(compact(title)));
    });
    if (hits.length !== 1) return;
    record = hits[0]!;
  }
  if (!row(record)) return;
  for (const type of ["list", "person", "committee", "bill"]) {
    const id = text(record[type + "_id"]);
    const title = text(type === "bill" ? record.identifier : record.name);
    if (id && title) return { type, id, title, state: stateCode(text(record.state ?? record.jurisdiction)) ?? undefined,
      workspace: text(record.workspace) || undefined };
  }
}

export function followup(question: string, previous?: ChatSubject) {
  if (!previous) return;
  if (previous.type === "list" && /\bto (?:it|(?:the |my |that |this )?(?:first )?(?:one|list))\b/i.test(question)) return previous;
  if (billInQuestion(question) || personInQuestion(question) || committeeInQuestion(question) || /\b(?:hb|sb) *\d+/i.test(question)) return;
  if (/\b(?:he|his|him|she|her|hers|they|their|them|it|its)\b/i.test(question)
    || /\b(?:this|that|the) (bill|person|committee|list)\b/i.exec(question)?.[1]?.toLowerCase() === previous.type) return previous;
}

/** Anchor the first read even if Nano answers immediately or asks for an unrelated search. */
export function firstRead(question: string, subject: ChatSubject | undefined, tools: string[]): { name: string; args: Row } | undefined {
  // "What's on my lists?", "Show my lists", "which bills are on my list" with no other subject.
  if (/\bmy (?:bill )?lists?\b/i.test(question) && !/^add\b/i.test(question.trim()) && !billInQuestion(question) && tools.includes("get_list")) return { name: "get_list", args: {} };
  if (/^ask about /i.test(question) && !committeeInQuestion(question) && !billInQuestion(question) && tools.includes("get_person")) {
    const person = personInQuestion(question);
    if (person) return { name: "get_person", args: { person_id: person } };
  }
  if (!subject) return;
  const { type } = subject;
  const bill = billInQuestion(question);
  if (type === "list" && bill && /^add\b/i.test(question) && tools.includes("get_bill")) return { name: "get_bill", args: { ...bill } };
  const name = type === "person" && /\b(vot\w*|polic\w*|support\w*|oppos\w*)\b/i.test(question) ? "get_person_votes"
    : type === "person" && /\b(bills|sponsor\w*)\b/i.test(question) ? "find_bills"
    : type === "committee" && /agenda|hearings?/i.test(question) ? "get_hearings"
    : type === "bill" && /\btext\b/i.test(question) ? "get_bill_text" : "get_" + type;
  if (!tools.includes(name)) return;
  return { name, args: {} };
}

export function scopeRead(name: string, args: Row, subject?: ChatSubject): Row {
  if (!subject) return args;
  const { type, id, state, workspace } = subject;
  if (type === "person" && ["find_bills", "count_bills"].includes(name)) {
    return { ...args, sponsor: id, ...(state && { states: [state] }) };
  }
  if (type === "list" && ["get_list", "recent_events"].includes(name)) return { ...args, workspace, list_id: id };
  if (name === "get_" + type || type === "person" && name === "get_person_votes"
    || type === "committee" && name === "get_hearings"
    || type === "bill" && (name === "get_bill_text" || name === "get_vote" && !args.vote_id)) {
    return { ...args, [type + "_id"]: id };
  }
  return args;
}

export function listProposal(question: string, list: ChatSubject | undefined, bill: ChatSubject | undefined) {
  if (list?.type !== "list" || !list.workspace || bill?.type !== "bill") return;
  const asked = billInQuestion(question);
  // "Add WA HB 1960 to the first one", "...to my first list", "...to that list", "...to it". A named
  // list other than the one read is not matched here; the reader's own key handles that.
  if (!/^(?:please )?add\b.+\bto (?:it|(?:the |my |that |this )?(?:first )?(?:one|list))[.!?]?$/i.test(question.trim())
    || !asked?.state || asked.state !== bill.state || compact(asked.bill_id) !== compact(bill.title)) return;
  return { name: "propose_add_to_list", args: { workspace: list.workspace, list_id: list.id, bill_ids: [bill.id] } };
}
