// "Your legislators" (spec section 17, `/reps`): the reader's members from the district cookie.
import { cookies } from "next/headers";
import type { ClientBase } from "pg";
import { decodeDistricts, DISTRICT_COOKIE, type DistrictChoice } from "@/lib/data/districts";
import { committeesFor, membersFor, recentVotes, sessionVoteGrid, sourcesFor, type Member } from "@/lib/data/people";
import { withPublic } from "@/lib/data/public";
import { sharedZone } from "@/lib/format";

/** The reader's districts from the finder's cookie, or null. */
export async function readDistrictCookie(): Promise<DistrictChoice | null> {
  return decodeDistricts((await cookies()).get(DISTRICT_COOKIE)?.value);
}

export async function adapterAsOf(client: ClientBase, adapter: string): Promise<Date | null> {
  const { rows } = await client.query<{ at: Date | null }>(
    "select max(finished_at) as at from ingest.runs where adapter = $1 and status = 'succeeded'",
    [adapter],
  );
  return rows[0]?.at ?? null;
}

/** A grid cursor from the query string, or null. Cursors are vote ids. */
export function gridCursor(value: string | string[] | undefined): string | null {
  const v = Array.isArray(value) ? value[0] : value;
  return v && /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(v) ? v.toLowerCase() : null;
}

/** The reader's members and what the page shows for them. Pass `held` to read on a connection the caller already holds. */
export async function yourLegislators(
  choice: DistrictChoice,
  pages: { stateBefore?: string | null; federalBefore?: string | null } = {},
  held?: ClientBase,
) {
  const run = <T>(fn: (client: ClientBase) => Promise<T>) => (held ? fn(held) : withPublic(fn));
  return run(async (client) => {
    const members = await membersFor(client, choice);
    const ids = members.map((m) => m.personId);
    const committees = await committeesFor(client, ids);
    const votes = await recentVotes(client, ids, 3);
    const state = members.filter((m) => m.kind === "upper" || m.kind === "lower");
    const federal = members.filter((m) => m.kind === "congress" || m.kind === "us-senate");
    const stateGrid = await sessionVoteGrid(client, state.map((m) => m.personId), { before: pages.stateBefore });
    const federalGrid = await sessionVoteGrid(client, federal.map((m) => m.personId), { before: pages.federalBefore });
    // Each card shows the member, committee seats, and recent votes, which come from separate
    // imports; the section's source line names all three.
    const cardSources = (group: Member[]) => {
      const mine = new Set(group.map((m) => m.personId));
      return sourcesFor(client, [
        ...group.map((m) => m.adapter),
        ...group.flatMap((m) => (committees.get(m.personId) ?? []).map((c) => c.adapter)),
        ...votes.filter((v) => mine.has(v.personId)).map((v) => v.adapter),
      ], group.map((m) => m.jurisdictionId));
    };
    const stateSources = await cardSources(state);
    const federalSources = await cardSources(federal);
    const mapsAsOf = await adapterAsOf(client, "census-tiger");
    const home = (
      await client.query<{ name: string; timezone: string }>(
        "select name, timezone from core.jurisdictions where abbr = $1 and kind <> 'federal' and kind <> 'county' and kind <> 'city'",
        [choice.stateAbbr],
      )
    ).rows[0];
    const stateName = home?.name ?? choice.stateAbbr.toUpperCase();
    // Each section's times are in its own legislature's zone: the state's, and Congress's
    // (decision 0114). The district maps are the reader's state's.
    const stateZone = home?.timezone ?? sharedZone(state.map((m) => ({ legislature: m.jurisdictionId, timeZone: m.timeZone })));
    const federalZone = sharedZone(federal.map((m) => ({ legislature: m.jurisdictionId, timeZone: m.timeZone })));
    // The state's chamber names, for the heading: "Assembly" in California (decision 0124). A
    // one-chamber legislature's name stands on the upper side, as its districts do.
    const chambers = (
      await client.query<{ side: "lower" | "upper"; name: string }>(
        `select case when c.kind = 'lower' then 'lower' else 'upper' end as side, c.name
           from core.chambers c join core.jurisdictions j on j.id = c.jurisdiction_id
          where j.abbr = $1 and j.kind <> 'federal' and j.kind <> 'county' and j.kind <> 'city'
            and c.kind in ('lower', 'upper', 'unicameral')`,
        [choice.stateAbbr],
      )
    ).rows;
    const chamberNames = Object.fromEntries(chambers.map((c) => [c.side, c.name])) as Partial<Record<"lower" | "upper", string>>;
    return {
      members, state, federal, committees, votes, stateGrid, federalGrid, stateSources, federalSources, mapsAsOf,
      stateName, stateZone, federalZone, chamberNames,
    };
  });
}
