// A roll call on an appointment or a nomination names it as one (UI test 2026-11-25, F-09): an
// Illinois appointment message "AM 1040505" read like a bill number in vote rows. The words are
// the bill-type labels in lib/bill-filters.ts.

/** SQL for the number a vote row shows, led by "Appointment" or "Nomination" when it is one. Needs `b` (core.bills). */
export const billLabelSql = (identifier = "b.identifier") => `case
    when b.classification && array['appointment'] then 'Appointment ' || ${identifier}
    when b.classification && array['nomination'] then 'Nomination ' || ${identifier}
    else ${identifier} end`;

/**
 * SQL that is true for a record Kestrel stores in `core.bills` but no reader should meet in a bill
 * or vote list by default: a gubernatorial appointment (Washington's SGA 9018, Illinois's AM
 * 1040505). It is a confirmation, not a bill, so it has no stage and its last action is a person's
 * "Deceased." or "Resigned." (K-596, decision 0624). Null when there is no bill.
 */
export const appointmentSql = (alias = "b") => `coalesce(${alias}.classification && array['appointment'], false)`;

/**
 * The same test for a WHERE clause that keeps appointments: the bare `&&` reads the
 * bills_classification index, where the coalesce in appointmentSql makes Postgres read every bill
 * (1.9 seconds against the 2-second statement timeout on 2026-12-07, so a cold /bills failed). A
 * null classification is false here as well, so the rows are the same (K-618).
 */
export const appointmentWhereSql = (alias = "b") => `${alias}.classification && array['appointment']`;
