// The allowlisted logical views for the `query` tool (K-742, decision 0713). These are TypeScript
// descriptions of SQL, not database views: the compiler builds one subquery per view, with the
// soft-delete filters and the /bills appointment rule built in. A field, a view, or a join that is
// not here is refused. No `app` table, raw payload, email, key, or testimony individual is exposed
// (AGENTS.md rules 11 and 15).

export type ColumnType =
  | "text"
  | "integer"
  | "numeric"
  | "boolean"
  | "date"
  | "timestamptz"
  | "uuid"
  | "text_array"
  | "jsonb";

export type ColumnDef = {
  type: ColumnType;
  /** SQL expression inside the view's own subquery. Defaults to the view alias and column name. */
  expr?: string;
};

/** A fixed join path from this view to another view. `on` uses both views' subquery aliases. */
export type JoinEdge = {
  to: string;
  on: string;
};

export type ViewDef = {
  name: string;
  description: string;
  /** The FROM clause inside the view's subquery. */
  from: string;
  /** The WHERE clause inside the view's subquery; the soft-delete filters live here. */
  where: string;
  columns: Record<string, ColumnDef>;
  joins: readonly JoinEdge[];
  /** A column that names one row, for a stable order. */
  idColumn?: string;
};

const col = (type: ColumnType, expr?: string): ColumnDef => (expr ? { type, expr } : { type });

/**
 * `core.jurisdictions.timezone`, used to turn a hearing's timestamptz into a legislative date. A
 * cutoff still in the future has not decided anything yet, so the answer is null, never "blocked".
 */
const HEARD_BEFORE_CUTOFF = `case when cut.cutoff_on is null
       or cut.cutoff_on >= (now() at time zone j.timezone)::date
     then null else exists (
  select 1
    from core.hearing_items hi
    join core.hearings h on h.id = hi.hearing_id
   where hi.bill_id = a.bill_id
     and h.committee_id = a.committee_id
     and h.removed_at is null
     and h.status <> 'cancelled'
     and (h.starts_at at time zone j.timezone)::date <= cut.cutoff_on
) end`;

/**
 * A lobbying report and a bill it names. The link is an organization's for a period, and several of its
 * reports, even of two states, can share the period: the link's evidence must name this one (K-978).
 * The same rule as findLobbying's. The first test alone is one the planner turns into a join, so rows are
 * found from the links; the second then checks only those.
 */
const LOBBY_NAMES_BILL = `exists (select 1 from core.lobby_bill_links l
                       where l.bill_id = bills.id and l.org_id = lobbying.org_id
                         and l.period_start = lobbying.period_start and l.via = 'report')
              and exists (select 1 from core.lobby_bill_links l
                       join core.lobby_reports lr on lr.id = lobbying.id
                       where l.bill_id = bills.id and l.org_id = lobbying.org_id
                         and l.period_start = lobbying.period_start and l.via = 'report'
                         and (l.evidence->'reports' @> jsonb_build_array(jsonb_build_object('source_key', lr.source_key))
                              or exists (select 1 from core.lda_filings lf
                                          where lf.report_id = lr.id
                                            and l.evidence->'filings' @> jsonb_build_array(jsonb_build_object('filing_uuid', lf.filing_uuid::text)))))`;

export const VIEWS: Readonly<Record<string, ViewDef>> = {
  bills: {
    name: "bills",
    // COPY: Neon
    description: "State and federal bills, with their legislature, session, stage, and dates.",
    from: `core.bills b
      join core.jurisdictions j on j.id = b.jurisdiction_id
      join core.sessions s on s.id = b.session_id
      left join core.chambers ch on ch.id = b.origin_chamber_id`,
    where: `b.removed_at is null and not (b.classification && array['appointment'])`,
    columns: {
      id: col("uuid", "b.id"),
      identifier: col("text", "b.identifier"),
      title: col("text", "b.title"),
      short_title: col("text", "b.short_title"),
      description: col("text", "b.description"),
      bill_type: col("text", "b.bill_type"),
      base_number: col("integer", "b.base_number"),
      stage: col("text", "b.stage"),
      introduced_on: col("date", "b.introduced_on"),
      last_action_on: col("date", "b.last_action_on"),
      enacted_on: col("date", "b.enacted_on"),
      effective_on: col("date", "b.effective_on"),
      executive_action: col("text", "b.executive_action"),
      session_law_cite: col("text", "b.session_law_cite"),
      state: col("text", "j.abbr"),
      jurisdiction: col("text", "j.name"),
      session_id: col("uuid", "b.session_id"),
      session: col("text", "s.name"),
      origin_chamber_id: col("text", "b.origin_chamber_id"),
      chamber: col("text", "ch.name"),
      subjects: col("text_array", "b.subjects"),
      classification: col("text_array", "b.classification"),
      changed_at: col("timestamptz", "b.changed_at"),
      first_seen_at: col("timestamptz", "b.first_seen_at"),
    },
    idColumn: "id",
    joins: [
      { to: "sponsors", on: "sponsors.bill_id = bills.id" },
      { to: "referrals", on: "referrals.bill_id = bills.id" },
      { to: "actions", on: "actions.bill_id = bills.id" },
      { to: "roll_calls", on: "roll_calls.bill_id = bills.id" },
      { to: "positions", on: "positions.bill_id = bills.id" },
      {
        to: "hearings",
        on: "hearings.id in (select hi.hearing_id from core.hearing_items hi where hi.bill_id = bills.id)",
      },
      { to: "cutoffs", on: "cutoffs.session_id = bills.session_id" },
      {
        to: "lobbying",
        on: LOBBY_NAMES_BILL,
      },
    ],
  },

  sponsors: {
    name: "sponsors",
    // COPY: Neon
    description: "A bill's sponsors and cosponsors, with each sponsor's role and name.",
    from: `core.bill_sponsors sp
      join core.bills b on b.id = sp.bill_id
      left join core.people p on p.id = sp.person_id
      left join core.committees c on c.id = sp.committee_id`,
    where: `sp.removed_on is null
      and b.removed_at is null
      and not (b.classification && array['appointment'])`,
    columns: {
      id: col("uuid", "sp.id"),
      bill_id: col("uuid", "sp.bill_id"),
      person_id: col("uuid", "sp.person_id"),
      sponsor_name: col("text", "coalesce(p.full_name, sp.name_raw)"),
      kind: col("text", "sp.kind"),
      ordinal: col("integer", "sp.ordinal"),
      added_on: col("date", "sp.added_on"),
      removed_on: col("date", "sp.removed_on"),
      entity: col("text", "sp.entity"),
      committee_id: col("uuid", "sp.committee_id"),
      committee: col("text", "c.name"),
    },
    idColumn: "id",
    joins: [
      { to: "bills", on: "bills.id = sponsors.bill_id" },
      { to: "committees", on: "committees.id = sponsors.committee_id" },
    ],
  },

  referrals: {
    name: "referrals",
    // COPY: Neon
    description:
      "Committee referral actions: the bill, the committee it was sent to, the date, and whether a hearing happened before the session's committee cutoff.",
    from: `core.bill_actions a
      join core.bills b on b.id = a.bill_id
      join core.jurisdictions j on j.id = b.jurisdiction_id
      join core.sessions s on s.id = b.session_id
      left join core.chambers ch on ch.id = a.chamber_id
      join core.committees cm on cm.id = a.committee_id
      left join lateral (
        select c.cutoff_on
          from core.session_cutoffs c
         where c.session_id = b.session_id
           and c.kind = case when a.chamber_id is null then null
                             when a.chamber_id = b.origin_chamber_id
                             then 'policy_committee_origin' else 'policy_committee_opposite' end
           and (c.chamber_id = a.chamber_id or c.chamber_id is null)
         order by c.chamber_id nulls last
         limit 1
      ) cut on true`,
    where: `a.removed_at is null
      and 'referral-committee' = any (a.classification)
      and a.committee_id is not null
      and b.removed_at is null
      and not (b.classification && array['appointment'])`,
    columns: {
      id: col("uuid", "a.id"),
      bill_id: col("uuid", "a.bill_id"),
      identifier: col("text", "b.identifier"),
      title: col("text", "b.title"),
      committee_id: col("uuid", "a.committee_id"),
      committee: col("text", "cm.name"),
      chamber_id: col("text", "a.chamber_id"),
      chamber: col("text", "ch.name"),
      acted_on: col("date", "a.acted_on"),
      description: col("text", "a.description"),
      state: col("text", "j.abbr"),
      session_id: col("uuid", "b.session_id"),
      session: col("text", "s.name"),
      committee_cutoff_on: col("date", "cut.cutoff_on"),
      heard_before_cutoff: col("boolean", HEARD_BEFORE_CUTOFF),
    },
    idColumn: "id",
    joins: [
      { to: "bills", on: "bills.id = referrals.bill_id" },
      { to: "committees", on: "committees.id = referrals.committee_id" },
      {
        to: "committee_members",
        on: `committee_members.committee_id = referrals.committee_id
             and committee_members.session_id = referrals.session_id`,
      },
      {
        to: "hearings",
        on: "hearings.id in (select hi.hearing_id from core.hearing_items hi where hi.bill_id = referrals.bill_id)",
      },
      { to: "cutoffs", on: "cutoffs.session_id = referrals.session_id" },
    ],
  },

  actions: {
    name: "actions",
    // COPY: Neon
    description: "Legislative actions on bills, with the chamber and committee that acted.",
    from: `core.bill_actions a
      join core.bills b on b.id = a.bill_id
      join core.jurisdictions j on j.id = b.jurisdiction_id
      join core.sessions s on s.id = b.session_id
      left join core.chambers ch on ch.id = a.chamber_id
      left join core.committees cm on cm.id = a.committee_id`,
    where: `a.removed_at is null and b.removed_at is null
      and not (b.classification && array['appointment'])`,
    columns: {
      id: col("uuid", "a.id"),
      bill_id: col("uuid", "a.bill_id"),
      identifier: col("text", "b.identifier"),
      title: col("text", "b.title"),
      ordinal: col("integer", "a.ordinal"),
      acted_on: col("date", "a.acted_on"),
      chamber_id: col("text", "a.chamber_id"),
      chamber: col("text", "ch.name"),
      actor: col("text", "a.actor"),
      committee_id: col("uuid", "a.committee_id"),
      committee: col("text", "cm.name"),
      description: col("text", "a.description"),
      classification: col("text_array", "a.classification"),
      state: col("text", "j.abbr"),
      session_id: col("uuid", "b.session_id"),
      session: col("text", "s.name"),
    },
    idColumn: "id",
    joins: [
      { to: "bills", on: "bills.id = actions.bill_id" },
      { to: "committees", on: "committees.id = actions.committee_id" },
    ],
  },

  hearings: {
    name: "hearings",
    // COPY: Neon
    description: "Hearings and work sessions, with their committee, chamber, time, and status.",
    from: `core.hearings h
      join core.jurisdictions j on j.id = h.jurisdiction_id
      left join core.sessions s on s.id = h.session_id
      left join core.chambers ch on ch.id = h.chamber_id
      left join core.committees cm on cm.id = h.committee_id`,
    where: `h.removed_at is null`,
    columns: {
      id: col("uuid", "h.id"),
      state: col("text", "j.abbr"),
      jurisdiction: col("text", "j.name"),
      session_id: col("uuid", "h.session_id"),
      session: col("text", "s.name"),
      chamber_id: col("text", "h.chamber_id"),
      chamber: col("text", "ch.name"),
      committee_id: col("uuid", "h.committee_id"),
      committee: col("text", "cm.name"),
      kind: col("text", "h.kind"),
      starts_at: col("timestamptz", "h.starts_at"),
      ends_at: col("timestamptz", "h.ends_at"),
      location: col("text", "h.location"),
      status: col("text", "h.status"),
      agenda_url: col("text", "h.agenda_url"),
      video_url: col("text", "h.video_url"),
    },
    idColumn: "id",
    joins: [
      {
        to: "bills",
        on: "bills.id in (select hi.bill_id from core.hearing_items hi where hi.hearing_id = hearings.id and hi.bill_id is not null)",
      },
      { to: "committees", on: "committees.id = hearings.committee_id" },
      {
        to: "committee_members",
        on: `committee_members.committee_id = hearings.committee_id
             and committee_members.session_id = hearings.session_id`,
      },
      { to: "cutoffs", on: "cutoffs.session_id = hearings.session_id" },
    ],
  },

  roll_calls: {
    name: "roll_calls",
    // COPY: Neon
    description: "Recorded roll-call votes, with the bill, chamber, committee, motion, and result.",
    from: `core.votes v
      join core.chambers ch on ch.id = v.chamber_id
      left join core.committees cm on cm.id = v.committee_id
      left join core.bills b on b.id = v.bill_id
      left join core.jurisdictions j on j.id = b.jurisdiction_id
      left join core.sessions s on s.id = v.session_id`,
    where: `v.removed_at is null and v.replaced_by is null and v.record_kind = 'roll_call'
      and (v.bill_id is null
           or (b.removed_at is null and not (b.classification && array['appointment'])))`,
    columns: {
      id: col("uuid", "v.id"),
      bill_id: col("uuid", "v.bill_id"),
      identifier: col("text", "b.identifier"),
      title: col("text", "b.title"),
      session_id: col("uuid", "v.session_id"),
      session: col("text", "s.name"),
      state: col("text", "j.abbr"),
      jurisdiction: col("text", "j.name"),
      chamber_id: col("text", "v.chamber_id"),
      chamber: col("text", "ch.name"),
      committee_id: col("uuid", "v.committee_id"),
      committee: col("text", "cm.name"),
      voted_on: col("date", "v.voted_on"),
      voted_at: col("timestamptz", "v.voted_at"),
      day_seq: col("integer", "v.day_seq"),
      motion: col("text", "v.motion"),
      motion_kind: col("text", "v.motion_kind"),
      threshold: col("text", "v.threshold"),
      result: col("text", "v.result"),
      reported_counts: col("jsonb", "v.reported_counts"),
      counts_match: col("boolean", "v.counts_match"),
    },
    idColumn: "id",
    joins: [
      { to: "bills", on: "bills.id = roll_calls.bill_id" },
      { to: "positions", on: "positions.vote_id = roll_calls.id" },
      { to: "committees", on: "committees.id = roll_calls.committee_id" },
    ],
  },

  positions: {
    name: "positions",
    // COPY: Neon
    description:
      "One member's position on one vote. Aye and Nay are stored as 'aye' and 'nay'; other stored values are present, not_voting, excused, absent, paired_aye, paired_nay, and the committee report signatures do_pass, do_not_pass, without_recommendation, and refer.",
    from: `core.vote_casts c
      join core.votes v on v.id = c.vote_id
      join core.chambers ch on ch.id = v.chamber_id
      left join core.bills b on b.id = v.bill_id
      left join core.jurisdictions j on j.id = b.jurisdiction_id
      left join core.sessions s on s.id = v.session_id
      left join core.people p on p.id = c.person_id
      left join core.committees cm on cm.id = v.committee_id`,
    where: `v.removed_at is null and v.replaced_by is null
      and (v.bill_id is null
           or (b.removed_at is null and not (b.classification && array['appointment'])))`,
    columns: {
      id: col("uuid", "c.id"),
      vote_id: col("uuid", "c.vote_id"),
      bill_id: col("uuid", "v.bill_id"),
      identifier: col("text", "b.identifier"),
      title: col("text", "b.title"),
      session_id: col("uuid", "v.session_id"),
      session: col("text", "s.name"),
      state: col("text", "j.abbr"),
      chamber_id: col("text", "v.chamber_id"),
      chamber: col("text", "ch.name"),
      committee_id: col("uuid", "v.committee_id"),
      committee: col("text", "cm.name"),
      voted_on: col("date", "v.voted_on"),
      voted_at: col("timestamptz", "v.voted_at"),
      day_seq: col("integer", "v.day_seq"),
      motion: col("text", "v.motion"),
      motion_kind: col("text", "v.motion_kind"),
      result: col("text", "v.result"),
      record_kind: col("text", "v.record_kind"),
      person_id: col("uuid", "c.person_id"),
      name: col("text", "coalesce(p.full_name, c.name_raw)"),
      party: col("text", "c.party_at_vote"),
      district: col("text", "c.district_at_vote"),
      seat_label: col("text", "c.seat_label"),
      position: col("text", "c.position"),
    },
    idColumn: "id",
    joins: [
      { to: "roll_calls", on: "roll_calls.id = positions.vote_id" },
      { to: "bills", on: "bills.id = positions.bill_id" },
      { to: "committees", on: "committees.id = positions.committee_id" },
    ],
  },

  committees: {
    name: "committees",
    // COPY: Neon
    description: "Committees and subcommittees, with their chamber and parent committee.",
    from: `core.committees c
      join core.jurisdictions j on j.id = c.jurisdiction_id
      left join core.chambers ch on ch.id = c.chamber_id
      left join core.committees parent on parent.id = c.parent_id`,
    where: `true`,
    columns: {
      id: col("uuid", "c.id"),
      name: col("text", "c.name"),
      short_name: col("text", "c.short_name"),
      kind: col("text", "c.kind"),
      classification: col("text", "c.classification"),
      active: col("boolean", "c.active"),
      parent_id: col("uuid", "c.parent_id"),
      parent_name: col("text", "parent.name"),
      chamber_id: col("text", "c.chamber_id"),
      chamber: col("text", "ch.name"),
      state: col("text", "j.abbr"),
      jurisdiction: col("text", "j.name"),
    },
    idColumn: "id",
    joins: [
      { to: "committee_members", on: "committee_members.committee_id = committees.id" },
      { to: "referrals", on: "referrals.committee_id = committees.id" },
      { to: "hearings", on: "hearings.committee_id = committees.id" },
      { to: "sponsors", on: "sponsors.committee_id = committees.id" },
    ],
  },

  committee_members: {
    name: "committee_members",
    // COPY: Neon
    description: "Committee membership by session, with the role (chair, vice_chair, ranking, member).",
    from: `core.committee_members cm
      join core.committees c on c.id = cm.committee_id
      join core.people p on p.id = cm.person_id
      join core.sessions s on s.id = cm.session_id
      join core.jurisdictions j on j.id = c.jurisdiction_id
      left join core.chambers ch on ch.id = c.chamber_id`,
    where: `true`,
    columns: {
      id: col("uuid", "cm.id"),
      committee_id: col("uuid", "cm.committee_id"),
      committee: col("text", "c.name"),
      person_id: col("uuid", "cm.person_id"),
      person_name: col("text", "p.full_name"),
      role: col("text", "cm.role"),
      session_id: col("uuid", "cm.session_id"),
      session: col("text", "s.name"),
      state: col("text", "j.abbr"),
      chamber_id: col("text", "c.chamber_id"),
      chamber: col("text", "ch.name"),
      start_date: col("date", "cm.start_date"),
      end_date: col("date", "cm.end_date"),
    },
    idColumn: "id",
    joins: [
      { to: "committees", on: "committees.id = committee_members.committee_id" },
      {
        to: "referrals",
        on: `referrals.committee_id = committee_members.committee_id
             and referrals.session_id = committee_members.session_id`,
      },
      {
        to: "hearings",
        on: `hearings.committee_id = committee_members.committee_id
             and hearings.session_id = committee_members.session_id`,
      },
    ],
  },

  cutoffs: {
    name: "cutoffs",
    // COPY: Neon
    description: "A session's cutoffs: the date by which a bill must clear a stage.",
    from: `core.session_cutoffs c
      join core.sessions s on s.id = c.session_id
      join core.jurisdictions j on j.id = s.jurisdiction_id
      left join core.chambers ch on ch.id = c.chamber_id`,
    where: `true`,
    columns: {
      id: col("uuid", "c.id"),
      session_id: col("uuid", "c.session_id"),
      session: col("text", "s.name"),
      state: col("text", "j.abbr"),
      jurisdiction: col("text", "j.name"),
      kind: col("text", "c.kind"),
      chamber_id: col("text", "c.chamber_id"),
      chamber: col("text", "ch.name"),
      cutoff_on: col("date", "c.cutoff_on"),
      label: col("text", "c.label"),
      exempt_note: col("text", "c.exempt_note"),
      source_url: col("text", "c.source_url"),
    },
    idColumn: "id",
    joins: [
      { to: "bills", on: "bills.session_id = cutoffs.session_id" },
      { to: "referrals", on: "referrals.session_id = cutoffs.session_id" },
      { to: "hearings", on: "hearings.session_id = cutoffs.session_id" },
    ],
  },

  lobbying: {
    name: "lobbying",
    // COPY: Neon
    description:
      "Lobbying reports: Washington PDC L-2 reports, federal LD-2 filings, and the other states Kestrel holds, with the client, filer, period, amounts, and official link. Pay is a range (compensation_low, compensation_high) or empty in some states; never add places together. Reports are linked to bills only in sessions Kestrel holds: before the first of them a count of bills is unknown, never 0. Some places' reports name no bills at all: say so, never 0 (get_organization's bills_note names them). client and filer are shown in normal case: filter them with contains, not eq. The same read K-734's find_lobbying uses.",
    from: `core.lobby_reports r
      join core.jurisdictions j on j.id = r.jurisdiction_id
      left join lateral (
        select f.filing_uuid, f.filing_type, f.document_url, f.posted_at, f.income
          from core.lda_filings f
         where f.report_id = r.id
         order by f.posted_at desc, f.filing_uuid desc
         limit 1
      ) lf on true`,
    where: `r.removed_at is null`,
    columns: {
      id: col("uuid", "r.id"),
      state: col("text", "j.abbr"),
      jurisdiction: col("text", "j.name"),
      org_id: col("uuid", "r.org_id"),
      client: col("text", "r.client_name_raw"),
      filer: col("text", "r.lobbyist_name"),
      period_start: col("date", "r.period_start"),
      period_end: col("date", "r.period_end"),
      compensation: col("numeric", "r.compensation"),
      compensation_low: col("numeric", "r.compensation_low"),
      compensation_high: col("numeric", "r.compensation_high"),
      passed_through: col("boolean", "r.passed_through"),
      expenses: col("numeric", "r.expenses"),
      sub_lobbyist_payments: col("numeric", "r.sub_lobbyist_payments"),
      income: col("numeric", "lf.income"),
      filing_uuid: col("uuid", "lf.filing_uuid"),
      filing_type: col("text", "lf.filing_type"),
      document_url: col("text", "lf.document_url"),
      posted_at: col("timestamptz", "lf.posted_at"),
      subjects: col("text_array", "r.subjects"),
      issues: col("text_array", "r.issues"),
      source_url: col("text", "r.source_url"),
      changed_at: col("timestamptz", "r.changed_at"),
    },
    idColumn: "id",
    joins: [
      {
        to: "bills",
        on: LOBBY_NAMES_BILL,
      },
    ],
  },
};

export const VIEW_NAMES = Object.keys(VIEWS);

/** The join edge from `fromView` to `toView`, or null when the registry has no such path. */
export function joinEdge(fromView: string, toView: string): JoinEdge | null {
  if (!Object.hasOwn(VIEWS, fromView)) return null;
  return VIEWS[fromView]!.joins.find((edge) => edge.to === toView) ?? null;
}
