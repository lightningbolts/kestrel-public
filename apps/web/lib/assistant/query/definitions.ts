// Plain-language definitions an answer must state first when it uses a derived measure (K-742,
// decision 0713). The query tool returns one with the result; the model repeats it before its
// numbers, so "blocked in committee" can never be read as a bill's official status.

import { QueryError, type QuerySpec } from "./types";

export const QUERY_DEFINITIONS = {
  // COPY: Neon
  blocked_in_committee:
    "Blocked in committee means the bill was referred to the committee and given no hearing before the session's committee cutoff.",
  // COPY: Neon
  committee_chair:
    "A committee chair is the person whose committee role for that session is chair.",
  // COPY: Neon
  positions:
    "Vote positions are stored as aye and nay, plus present, not_voting, excused, absent, paired_aye, paired_nay, and the committee report signatures do_pass, do_not_pass, without_recommendation, and refer.",
  // COPY: Neon
  as_of:
    "As of is the newest source time in the rows returned, never the time of the question.",
} as const;

export type DefinitionName = keyof typeof QUERY_DEFINITIONS;

function bad(message: string): QueryError {
  return new QueryError(message, "validation");
}

export type BlockedInCommitteeOptions = {
  /** A two-letter, lower-case legislature code, such as wa. */
  state?: string;
  /** The session id. Required, so a chair from another session is never counted. */
  sessionId: string;
  /** Rows to return, 1 to 10,000. Default 100. */
  limit?: number;
};

export type BlockedInCommitteeQuestion = {
  query: QuerySpec;
  definition: string;
};

/**
 * The "committee chairs" question: referrals with no hearing before the session's committee cutoff,
 * grouped by committee and chair, most bills first. The session id is required: without it the
 * committee_members join matches every session's chairs to every session's referrals, which on
 * production removed 30.7M rows before returning nothing (decision 0713).
 */
export function blockedInCommittee(options: BlockedInCommitteeOptions): BlockedInCommitteeQuestion {
  const state = options.state?.trim().toLowerCase();
  if (state !== undefined && !/^[a-z]{2}$/.test(state)) {
    // COPY: Neon
    throw bad("state must be a lower-case two-letter code, such as wa.");
  }
  const sessionId = options.sessionId;
  if (
    typeof sessionId !== "string" ||
    !/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(sessionId)
  ) {
    // COPY: Neon
    throw bad("sessionId is required, and must be a session id from another Kestrel result.");
  }
  const limit = options.limit ?? 100;
  // COPY: Neon
  if (!Number.isInteger(limit) || limit < 1 || limit > 10_000) {
    throw bad("limit must be a whole number from 1 to 10,000.");
  }

  const where: QuerySpec["where"] = [
    { field: "referrals.heard_before_cutoff", op: "eq", value: false },
    { field: "committee_members.role", op: "eq", value: "chair" },
  ];
  where.push({ field: "referrals.session_id", op: "eq", value: sessionId });
  where.push({ field: "committee_members.session_id", op: "eq", value: sessionId });
  if (state) where.push({ field: "referrals.state", op: "eq", value: state });

  return {
    definition: QUERY_DEFINITIONS.blocked_in_committee,
    query: {
      from: "referrals",
      join: ["committees", "committee_members"],
      where,
      group_by: ["referrals.committee_id", "committees.name", "committee_members.person_name"],
      aggregates: [{ fn: "count_distinct", field: "referrals.bill_id", as: "blocked_bills" }],
      order_by: [
        { field: "blocked_bills", dir: "desc" },
        { field: "committees.name", dir: "asc" },
        { field: "committee_members.person_name", dir: "asc" },
      ],
      limit,
    },
  };
}
