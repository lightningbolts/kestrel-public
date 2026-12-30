// Facts about one committee (K-726, decision 0702; plan 3.1). Read through the committee page's
// own helpers on the public connection: the committee and its members by party, the next 14 days
// of hearings and the most recent ones, and the chamber's seats today. Agendas are capped, so a
// busy committee stays inside the facts block.
import { committeeById, upcomingHearings, pastHearings, pastHearingCount } from "@/lib/data/public";
import { chamberMakeup } from "@/lib/data/votePage";
import { hearingHref, hearingsHref, NO_HEARING_FILTERS } from "@/lib/hearing-filters";
import { formatDate } from "@/lib/format";
import type { FactsBuilder } from "../facts";
import type { SubjectFact } from "../presets";
import { assemble, clean, fact, newestIso, partyCountList, roleWord } from "./util";

/** The caps that keep a committee's block compact. */
const MAX_MEMBERS = 40;
const MAX_UPCOMING = 10;
const MAX_AGENDA_BILLS = 25;
const MAX_PAST = 10;

export const committeeFacts: FactsBuilder = async (client, committeeId) => {
  const c = await committeeById(client, committeeId);
  if (!c) return null;
  const upcoming = await upcomingHearings(client, { committeeId, days: 14 });
  const past = await pastHearings(client, { committeeId, limit: MAX_PAST });
  const pastTotal = await pastHearingCount(client, { committeeId });
  const makeup = c.chamberId ? await chamberMakeup({ client }, c.chamberId, committeeId, { unity: false }) : null;

  const committeeHref = `/committees/${committeeId}`;
  const allHearings = hearingsHref(c.abbr, { ...NO_HEARING_FILTERS, committee: committeeId });
  const pastHearingsHref = hearingsHref(c.abbr, { ...NO_HEARING_FILTERS, view: "past", committee: committeeId });
  const label = `${c.name}, ${c.chamberName ?? "Joint committee"}, ${c.jurisdictionName}`;
  const facts: SubjectFact[] = [];

  facts.push(fact("profile", `Chamber: ${c.chamberName ?? "Joint committee"}`, committeeHref));
  if (c.sessionName) facts.push(fact("profile", `Session: ${c.sessionName}`, committeeHref));
  if (c.parentName) facts.push(fact("profile", `Subcommittee of: ${c.parentName}`, `/committees/${c.parentId}`));
  if (!c.active) facts.push(fact("profile", "Status: no longer active", committeeHref));

  facts.push(fact("members", `Members by party: ${partyCountList(c.members)}`, committeeHref));
  // Leaders are listed once, in the members loop, where their role is the suffix (K-726 review).
  for (const m of c.members.slice(0, MAX_MEMBERS)) {
    facts.push(
      fact(
        "members",
        `Member: ${m.name}${m.party ? ` (${m.party})` : ""}${m.district ? `, District ${m.district}` : ""} - ${roleWord(m.role)}`,
        `/people/${m.personId}`,
      ),
    );
  }
  if (c.members.length === 0) facts.push(fact("members", "Members: not recorded", committeeHref));

  facts.push(
    fact(
      "hearings",
      `Upcoming hearings: ${upcoming.length} in the next 14 days`,
      allHearings,
    ),
  );
  let agendaBills = 0;
  for (const h of upcoming.slice(0, MAX_UPCOMING)) {
    const room = MAX_AGENDA_BILLS - agendaBills;
    const items = h.items
      .filter((i) => i.identifier || i.description)
      .slice(0, Math.max(0, room))
      .map((i) => (i.identifier ? `${i.identifier}${i.title ? `, ${clean(i.title)}` : ""}` : clean(i.description)));
    agendaBills += items.length;
    const agenda = items.length > 0 ? items.join("; ") : "agenda not posted";
    facts.push(
      fact(
        "hearings",
        `Hearing: ${formatDate(h.day, { weekday: true })}, ${h.time}${h.location ? `, ${clean(h.location)}` : ""}; ${agenda}`,
        hearingHref(h, false),
      ),
    );
  }
  if (upcoming.length === 0) facts.push(fact("hearings", "Upcoming hearings: none recorded in the next 14 days", allHearings));
  facts.push(fact("hearings", `Past hearings: ${pastTotal} recorded`, pastHearingsHref));
  for (const h of past.slice(0, MAX_PAST)) {
    facts.push(
      fact("hearings", `Past hearing: ${formatDate(h.day, { weekday: true })}, ${h.time}`, hearingHref(h, true)),
    );
  }

  if (makeup) {
    facts.push(
      fact(
        "makeup",
        `Chamber seats today, ${makeup.head.name}: ${partyCountList(makeup.seats)}`,
        committeeHref,
      ),
    );
  }

  const asOf = newestIso(
    c.asOf,
    ...upcoming.map((h) => h.asOf),
    ...past.map((h) => h.asOf),
  );
  return { label, asOf, ...assemble(label, facts) };
};
