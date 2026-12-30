/**
 * "Holds this role on a given day", the one rule every "current member" query uses (decision 0470).
 *
 * A role is held from its start_date up to, but not on, its end_date: person_roles ranges are
 * [start, end), the ingest ends an old role on its successor's start, and the table's exclusion
 * constraint uses the same range. A role that starts later (a member-elect's seat, stored after the
 * election with a January start) is not held yet. Today is the day in the jurisdiction's own zone
 * (AGENTS.md rule 7), never the database's UTC date.
 *
 * Every argument is a SQL expression the caller writes (a column, a constant zone), never input.
 */

/** Today in a zone, as a date. `now` lets a test fix the clock. */
export function localToday(zone: string, now = "now()"): string {
  return `(${now} at time zone ${zone})::date`;
}

/** The time zone of the jurisdiction a chamber belongs to. */
export function chamberZone(chamberId: string): string {
  return `(select tz_j.timezone from core.chambers tz_c join core.jurisdictions tz_j on tz_j.id = tz_c.jurisdiction_id
            where tz_c.id = ${chamberId})`;
}

/** The time zone of the jurisdiction a committee belongs to. */
function committeeZone(committeeId: string): string {
  return `(select tz_j.timezone from core.committees tz_k join core.jurisdictions tz_j on tz_j.id = tz_k.jurisdiction_id
            where tz_k.id = ${committeeId})`;
}

/** Role alias `r` is held on `day` (a date expression). */
export function holdsOn(r: string, day: string): string {
  return `(${r}.start_date <= ${day} and (${r}.end_date is null or ${r}.end_date > ${day}))`;
}

/**
 * Role alias `r` (core.person_roles) is held today. `zone` is the jurisdiction's zone when the
 * query already joins it (j.timezone); without it the zone is read from the role's chamber.
 */
export function sitting(r: string, zone?: string, now?: string): string {
  return holdsOn(r, localToday(zone ?? chamberZone(`${r}.chamber_id`), now));
}

/**
 * Committee seat alias `m` (core.committee_members) is held today. A seat with no start date has
 * held since its session began, as before.
 */
export function seated(m: string, now?: string): string {
  const day = localToday(committeeZone(`${m}.committee_id`), now);
  return `((${m}.start_date is null or ${m}.start_date <= ${day}) and (${m}.end_date is null or ${m}.end_date > ${day}))`;
}

/** Role alias `r` starts after today: a member-elect's seat. */
export function upcoming(r: string, zone?: string): string {
  return `(${r}.start_date > ${localToday(zone ?? chamberZone(`${r}.chamber_id`))})`;
}

/**
 * One role for a person named in a list (a sponsor, a committee member): the one held today, else
 * the newest (a member-elect's next seat, or a former member's last). Exactly one row per person,
 * for a `left join lateral (...) r on true`, so a member with a current and a next-term seat is
 * listed once.
 */
export function listedRole(personId: string): string {
  return `(select r.party, r.district_id from core.person_roles r
            where r.person_id = ${personId}
            order by ${sitting("r")} desc, r.start_date desc limit 1)`;
}
