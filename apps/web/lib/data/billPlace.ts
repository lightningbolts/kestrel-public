// Where a bill whose number is exactly what was typed sorts (K-1037, decision 0907). One rule, read
// by Best match in the bill list (bestKeys in lib/data/public.ts) and by global search
// (orderExactBills in lib/data/search.ts), so the two agree.
//
// A session is current when it has begun (its start date is today or earlier in its legislature's
// time zone, or it has none) and no later numbering session of the same legislature has begun; a
// special session never makes another one older. Current sessions come first; then sessions not
// begun (prefiled bills); then older sessions; within each, Congress's ahead of the others.
// Within a place the newest action decides.

/**
 * A place is 1 + 2 x tier + Congress: tier 2 for a current session, 1 for one not begun, 0 for an
 * older one, and Congress adds 1 within its tier. So 6 is Congress's current session and 1 another
 * legislature's older one; a Congress not begun (4) never passes a current session (5).
 */
export const EXACT_PLACE = { current: 2, notBegun: 1, older: 0, congress: 1 } as const;

/**
 * EXACT_PLACE for the bill alias `b`, from 1 to 6: one probe of its session and legislature by
 * primary key, and of that legislature's sessions (sessions_jurisdiction_id_identifier_key). The
 * aliases inside (ps, pj, pt, po) leave `b`, `cur`, `j` and `s` free for the caller.
 */
export function exactPlaceSql(b: string): string {
  return `(select 1
      + 2 * (case when ps.start_date > pt.today then ${EXACT_PLACE.notBegun}
                  when ps.start_date is not null and exists (
                         select 1 from core.sessions po
                          where po.jurisdiction_id = ps.jurisdiction_id and po.kind <> 'special'
                            and po.start_date > ps.start_date and po.start_date <= pt.today)
                  then ${EXACT_PLACE.older}
                  else ${EXACT_PLACE.current} end)
      + ${EXACT_PLACE.congress} * (pj.abbr = 'us')::int
    from core.sessions ps
    join core.jurisdictions pj on pj.id = ps.jurisdiction_id
    cross join lateral (select (now() at time zone pj.timezone)::date as today) pt
   where ps.id = ${b}.session_id)`;
}

/**
 * EXACT_PLACE for a row read without its place (a caller's own rows): the newest begun session
 * among the rows of its legislature stands for its current one.
 */
export function exactPlace(r: { abbr: string; sessionStart: string | null }, newestBegun: string | undefined, today: string): number {
  const begun = r.sessionStart === null || r.sessionStart <= today;
  const older = r.sessionStart !== null && begun && newestBegun !== undefined && newestBegun > r.sessionStart;
  const tier = !begun ? EXACT_PLACE.notBegun : older ? EXACT_PLACE.older : EXACT_PLACE.current;
  return 1 + 2 * tier + EXACT_PLACE.congress * (r.abbr === "us" ? 1 : 0);
}
