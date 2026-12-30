// What an event, or a run of events, reads as. No database import: the browser loads this through
// the on-device assistant (K-927), so it must never reach lib/db.
import type { Activity } from "@/lib/data/activity";
import { dayOf } from "@/lib/feedDays";
import { isStage, stageLabel, type Stage } from "@/lib/stages";
import { DEFAULT_TIME_ZONE, formatDate, formatDateTime } from "@/lib/format";

const TYPES: Record<string, string> = {
  "bill.introduced": "Introduced",
  "action.added": "New action",
  "action.removed": "An action was withdrawn from the record",
  "version.added": "New version of the text",
  "sponsor.changed": "Sponsors changed",
  "vote.recorded": "Vote recorded",
  "amendment.changed": "Amendment filed or changed",
  "hearing.scheduled": "Hearing scheduled",
  "hearing.changed": "Hearing changed",
  "fiscal_note.added": "Fiscal note published",
  "bill.enacted": "Enacted",
  "bill.vetoed": "Vetoed",
  "law.effective": "The law, or part of it, takes effect",
  "law.expires": "Part of the law expires",
  "bill.removed": "The source stopped publishing this bill",
  "lobbying.reported": "New lobbying report",
  "testimony.added": "Committee sign-ins",
};

/** The section of the bill page an event's link opens (K-1041): the Lobbying or sign-in section. */
export const SECTION_ANCHORS: Record<string, string> = { "lobbying.reported": "lobbying", "testimony.added": "who-signed-in" };

/** The workspace bill link for an event: its section for lobbying and sign-ins, not the top. */
export function eventHref(slug: string, billId: string, eventId: string | number | null | undefined, type?: string | null): string {
  const anchor = type ? SECTION_ANCHORS[type] : undefined;
  return `/w/${slug}/bills/${billId}${eventId ? `?event=${eventId}` : ""}${anchor ? `#${anchor}` : ""}`;
}

const POSITION_WORDS: Record<string, string> = { pro: "support", con: "oppose", other: "other" };

/** "A, B and 3 more": organizations by name only (rule 11), a position only where the source states one. */
function orgNames(p: Record<string, unknown>, withPosition: boolean): string {
  const orgs = Array.isArray(p["orgs"]) ? (p["orgs"] as Record<string, unknown>[]) : [];
  const names = orgs
    .map((o) => {
      const name = typeof o["name"] === "string" ? o["name"] : "";
      const pos = typeof o["position"] === "string" ? POSITION_WORDS[o["position"]] : undefined;
      return name && withPosition && pos ? `${name} (${pos})` : name;
    })
    .filter(Boolean);
  const total = typeof p["orgCount"] === "number" ? p["orgCount"] : names.length;
  const more = total - names.length;
  if (more > 0) return `${names.join(", ")} and ${more} more`;
  if (names.length > 1) return `${names.slice(0, -1).join(", ")} and ${names[names.length - 1]}`;
  return names[0] ?? "";
}

/** As alerts/message.py lobbying_line: "New lobbying report (LDA.gov): Acme Corp and Beta Inc". */
function lobbyingLine(p: Record<string, unknown>): string {
  const kinds = new Set(Array.isArray(p["kinds"]) ? (p["kinds"] as unknown[]).map(String) : []);
  let lead = "New lobbying report";
  if (kinds.size === 1 && kinds.has("registration")) lead = "New lobbying registration";
  else if (kinds.has("registration")) lead = "New lobbying registration or report";
  if (typeof p["sourceLabel"] === "string" && p["sourceLabel"]) lead += ` (${p["sourceLabel"]})`;
  const names = orgNames(p, false);
  return names ? `${lead}: ${names}` : lead;
}

/** As alerts/message.py testimony_line: organizations with their stated positions, individuals as counts. */
function testimonyLine(p: Record<string, unknown>): string {
  let lead = "Committee sign-ins";
  if (typeof p["committee"] === "string" && p["committee"]) lead += `, ${p["committee"]}`;
  const parts = [orgNames(p, true)];
  const people = (p["individuals"] ?? {}) as Record<string, unknown>;
  const words: Record<string, string> = { pro: "for", con: "against", other: "other" };
  const counted = (["pro", "con", "other"] as const).filter((k) => Number(people[k]) > 0).map((k) => `${Number(people[k])} ${words[k]}`);
  if (counted.length > 0) parts.push(`individuals ${counted.join(", ")}`);
  const body = parts.filter(Boolean).join("; ");
  return body ? `${lead}: ${body}` : lead;
}

const AYE = new Set(["aye", "yea", "yes", "y"]);
const NAY = new Set(["nay", "no", "n"]);

/** A roll call's Aye and Nay totals from an event's counts, or null when it names neither. */
function ayeNay(counts: unknown): [number, number] | null {
  if (!counts || typeof counts !== "object") return null;
  let aye = 0;
  let nay = 0;
  for (const [k, v] of Object.entries(counts as Record<string, unknown>)) {
    const n = typeof v === "number" ? v : typeof v === "string" && /^\d+$/.test(v) ? Number(v) : NaN;
    if (!Number.isFinite(n)) continue;
    if (AYE.has(k.toLowerCase())) aye += n;
    else if (NAY.has(k.toLowerCase())) nay += n;
  }
  return aye === 0 && nay === 0 ? null : [aye, nay];
}

function sectionsPhrase(sections: unknown[]): string {
  const s = sections.map(String);
  return s.length === 1 ? `section ${s[0]}` : `sections ${s.slice(0, -1).join(", ")} and ${s[s.length - 1]}`;
}

/** "Takes effect Jul 1, 2027: the act, except section 4", as the email says it (alerts/message.py). */
function lawDateLine(type: string, p: Record<string, unknown>): string | null {
  if (!p["on_date"] && !p["whole_act"] && !Array.isArray(p["sections"])) return null;
  let lead = type === "law.effective" ? "Takes effect" : "Expires";
  if (typeof p["on_date"] === "string" && /^\d{4}-\d{2}-\d{2}/.test(p["on_date"])) lead += ` ${formatDate(p["on_date"])}`;
  const parts: string[] = [];
  if (p["whole_act"]) {
    const except = Array.isArray(p["except_sections"]) && p["except_sections"].length > 0 ? `, except ${sectionsPhrase(p["except_sections"])}` : "";
    parts.push(`the act${except}`);
  }
  if (Array.isArray(p["sections"]) && p["sections"].length > 0) parts.push(sectionsPhrase(p["sections"]));
  return parts.length > 0 ? `${lead}: ${parts.join("; ")}` : lead;
}

/** A hearing in plain words: committee, time in the legislature's zone, room, and any status. */
function hearingLine(type: string, p: Record<string, unknown>, timeZone: string | undefined): string {
  const startsAt = typeof p["starts_at"] === "string" ? p["starts_at"] : "";
  if (p["kind"] === "floor") {
    // The House floor schedule for a week (decision 0253).
    const week = /^\d{4}-\d{2}-\d{2}/.test(startsAt) ? ` for the week of ${formatDate(startsAt.slice(0, 10))}` : "";
    return `${p["removed"] ? "Taken off" : "On"} the House floor schedule${week}`;
  }
  // A source that marks an updated hearing with the status "changed" means the hearing changed,
  // not that "changed" is a status to read out after the room (K-757).
  const changed = p["status"] === "changed";
  let lead = type === "hearing.scheduled" && !changed ? "Hearing scheduled" : "Hearing changed";
  if (p["removed"]) lead = "Taken off a hearing agenda";
  const parts: string[] = [];
  if (typeof p["committee"] === "string" && p["committee"]) parts.push(p["committee"]);
  if (startsAt) {
    const when = new Date(startsAt);
    parts.push(Number.isNaN(when.getTime()) ? startsAt : formatDateTime(when, timeZone ?? DEFAULT_TIME_ZONE));
  }
  if (typeof p["location"] === "string" && p["location"]) parts.push(p["location"]);
  if (typeof p["status"] === "string" && p["status"] && p["status"] !== "scheduled" && !changed) parts.push(p["status"]);
  return parts.length > 0 ? `${lead}: ${parts.join(", ")}` : lead;
}

/**
 * Exactly what changed, in the words the alert email uses (alerts/message.py, describe): where a
 * bill moved and from where, the motion and its Aye and Nay totals, the hearing's committee, time,
 * and room, the sponsor's name, the text version, and the fiscal note. The bell, the Activity view,
 * and the email read the same (technical spec section 10, "Message content"; decision 0654). Pass
 * the legislature's zone so a hearing's time names it (decision 0038).
 */
export function eventText(a: Pick<Activity, "type" | "dedupeKey" | "payload" | "abbr"> & { timeZone?: string | null }): string {
  const p = a.payload ?? {};
  if (a.type === "stage.changed") {
    const [fromKey, toKey] = a.dedupeKey.split(">") as [string | undefined, string | undefined];
    const to = (toKey ?? (typeof p["to"] === "string" ? p["to"] : undefined)) as Stage | undefined;
    if (!to || !isStage(to)) return "Stage changed";
    const label = stageLabel(to, a.abbr);
    // "To the President" already begins with "to", so "Moved to to the president" (W6).
    const moved = /^to\s/i.test(label) ? `Moved ${label.toLowerCase()}` : `Moved to ${label.toLowerCase()}`;
    const from = fromKey ?? (typeof p["from"] === "string" ? p["from"] : undefined);
    return from && isStage(from) && from !== to ? `${moved} (was ${stageLabel(from, a.abbr).toLowerCase()})` : moved;
  }
  if (a.type === "vote.recorded") {
    const motion = typeof p["motion"] === "string" && p["motion"] ? p["motion"] : "Roll call vote";
    const counts = ayeNay(p["counts"]);
    return counts ? `${motion}, ${counts[0]} Aye to ${counts[1]} Nay` : motion;
  }
  if (a.type === "version.added") {
    const label = p["version_label"];
    return typeof label === "string" && label ? `New bill text: ${label}` : "New bill text";
  }
  if (a.type === "sponsor.changed" && typeof p["name"] === "string" && p["name"]) {
    return `${p["change"] === "remove" ? "Sponsor removed" : "Sponsor added"}: ${p["name"]}`;
  }
  if (a.type === "hearing.scheduled" || a.type === "hearing.changed") return hearingLine(a.type, p, a.timeZone ?? undefined);
  if (a.type === "fiscal_note.added") {
    const status = typeof p["status"] === "string" && p["status"] ? p["status"].charAt(0).toUpperCase() + p["status"].slice(1) : "";
    const text = status ? `${status} fiscal note published` : "Fiscal note published";
    if (p["amendment"] && !p["proposed"]) return `${text} on amendment ${String(p["amendment"])}`;
    return p["proposed"] ? `${text} on a proposed substitute` : text;
  }
  if (a.type === "law.effective" || a.type === "law.expires") {
    const line = lawDateLine(a.type, p);
    if (line) return line;
  }
  if (a.type === "lobbying.reported") return lobbyingLine(p);
  if (a.type === "testimony.added") return testimonyLine(p);
  const description = a.payload?.["description"];
  if (a.type === "action.added" && typeof description === "string") {
    // The official record differs from a hint we sent. First: an LIS result that corrects the
    // press gallery is itself an early result (decision 0244).
    const corrects = a.payload?.["corrects"] as Record<string, unknown> | undefined;
    if (corrects && typeof corrects === "object") {
      const label = String(corrects["source_label"] ?? corrects["source"] ?? "an unofficial source");
      return `Correction: ${description} (official record; the ${label} had reported: ${String(corrects["description"] ?? "")})`;
    }
    // The source a hint or early result came from goes in the source line (eventSource), not here.
    return description;
  }
  return TYPES[a.type] ?? a.type;
}

/**
 * The source line under an action that a feed other than the official record reported: a hint from
 * a faster unofficial source says it is not yet official (decision 0152), and an early result from
 * a chamber's own record names that record (decision 0153). Null for any other event. A correction
 * names what was corrected in its own words, so it has no second line.
 */
export function eventSource(a: Pick<Activity, "type" | "payload">): string | null {
  const p = a.payload;
  if (a.type !== "action.added" || typeof p?.["description"] !== "string") return null;
  if (p["corrects"] && typeof p["corrects"] === "object") return null;
  if (p["official"] === false) {
    return `Source: ${String(p["source_label"] ?? p["source"] ?? "an unofficial source")}; not yet the official record`;
  }
  if (p["official"] === true && p["early_action_id"]) return `Source: ${String(p["source_label"] ?? p["source"])}`;
  return null;
}

/** eventSource as a field to spread into a row, absent when there is no source line. */
export function sourceField(a: Pick<Activity, "type" | "payload">): { source?: string } {
  const source = eventSource(a);
  return source ? { source } : {};
}

/** The sponsor a sponsor.changed event adds or removes, or null for any other event. */
export function sponsorOf(e: Pick<Activity, "type" | "payload">): { change: "add" | "remove"; name: string } | null {
  const name = e.payload?.["name"];
  if (e.type !== "sponsor.changed" || typeof name !== "string" || !name) return null;
  return { change: e.payload?.["change"] === "remove" ? "remove" : "add", name };
}

/** How many sponsors a grouped line names before "and N more". */
export const SPONSORS_NAMED = 3;

/** "12 sponsors added: A, B, C, and 9 more"; one sponsor reads as eventText says it. */
export function sponsorsLine(change: "add" | "remove", names: readonly string[]): string {
  const did = change === "remove" ? "removed" : "added";
  if (names.length === 1) return `Sponsor ${did}: ${names[0]}`;
  const rest = names.length - SPONSORS_NAMED;
  const said = rest > 0 ? `${names.slice(0, SPONSORS_NAMED).join(", ")}, and ${rest} more` : names.length === 2 ? names.join(" and ") : `${names.slice(0, -1).join(", ")}, and ${names[names.length - 1]}`;
  return `${names.length} sponsors ${did}: ${said}`;
}

/** The version a version.added event names, so one version under a second URL is one row (W6). */
function versionKey(e: Pick<Activity, "billId" | "dedupeKey" | "payload">): string {
  const label = e.payload?.["version_label"];
  return `${e.billId}|${typeof label === "string" && label ? label : e.dedupeKey}`;
}

/** Two consecutive events that read the same, so the feed can keep one with a count (W6). */
function collapseKey(e: Activity): string {
  if (e.type === "version.added") return `version|${versionKey(e)}`;
  if (e.type === "action.removed") return `${e.billId}|action.removed`;
  // Anything else repeats only when it is the same event: two votes with the same words and the
  // same bill are still two votes (W6).
  // The words no longer name an action's source, so two sources stay two rows.
  return `${e.billId}|${e.type}|${e.dedupeKey}|${e.occurredOn ?? ""}|${eventSource(e) ?? ""}`;
}

/**
 * The feed's display rows (W6): one row for a run of identical events, with `count`, and one row
 * per version even when the source published it under two URLs. The caller keeps the raw order
 * for the keyset cursor; only what the reader sees is condensed.
 */
export function condenseActivity(events: readonly Activity[]): Activity[] {
  const out: Activity[] = [];
  const sponsors = new Map<string, number>();
  const versions = new Map<string, number>();
  for (const e of events) {
    // One bill's sponsors seen on one day are one row that names them (K-1063): a bill that gains
    // 40 cosponsors at once used to push every other bill off the page.
    const sponsor = sponsorOf(e);
    if (sponsor) {
      const key = `${e.billId}|${e.position}|${e.clientName ?? ""}|${sponsor.change}|${dayOf(e.detectedAt)}`;
      const at = sponsors.get(key);
      if (at !== undefined) {
        const first = out[at]!;
        const names = first.sponsorNames ?? [];
        out[at] = {
          ...first,
          sponsorNames: names.includes(sponsor.name) ? names : [...names, sponsor.name],
          alerted: first.alerted || e.alerted,
        };
        continue;
      }
      sponsors.set(key, out.length);
      out.push({ ...e, count: 1, sponsorNames: [sponsor.name] });
      continue;
    }
    if (e.type === "version.added") {
      const key = versionKey(e);
      const seen = versions.get(key);
      if (seen !== undefined) {
        // Keep the dated copy: the feed used to show the same version twice, once undated.
        if (!out[seen]!.occurredOn && e.occurredOn) out[seen] = { ...e, count: out[seen]!.count };
        continue;
      }
      versions.set(key, out.length);
    }
    const prev = out[out.length - 1];
    if (prev && collapseKey(prev) === collapseKey(e)) {
      out[out.length - 1] = { ...prev, count: (prev.count ?? 1) + 1 };
      continue;
    }
    out.push({ ...e, count: 1 });
  }
  return out;
}
