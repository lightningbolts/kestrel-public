// Read-only models for the core tables the web app reads. Alembic owns these tables
// (AGENTS.md rule 23), and drizzle-kit never sees them: drizzle.config.ts points at app.ts only,
// and its schemaFilter is ["app"]. The web role has select rights only (rule 2).
// Each model lists only the columns the web app uses; add columns as pages need them.
import {
  bigint,
  boolean,
  date,
  integer,
  jsonb,
  numeric,
  pgSchema,
  smallint,
  text,
  timestamp,
  uuid,
} from "drizzle-orm/pg-core";

export const core = pgSchema("core");

export const jurisdictions = core.table("jurisdictions", {
  id: text().primaryKey(),
  kind: text().notNull(),
  name: text().notNull(),
  abbr: text().notNull(),
  timezone: text().notNull(),
  legislatureName: text("legislature_name").notNull(),
});

export const chambers = core.table("chambers", {
  id: text().primaryKey(),
  jurisdictionId: text("jurisdiction_id").notNull(),
  kind: text().notNull(),
  name: text().notNull(),
  memberTitle: text("member_title").notNull(),
  seats: smallint(),
});

export const sessions = core.table("sessions", {
  id: uuid().primaryKey(),
  jurisdictionId: text("jurisdiction_id").notNull(),
  identifier: text().notNull(),
  name: text().notNull(),
  kind: text().notNull(),
  startDate: date("start_date"),
  endDate: date("end_date"),
});

export const people = core.table("people", {
  id: uuid().primaryKey(),
  fullName: text("full_name").notNull(),
  sortName: text("sort_name").notNull(),
});

export const orgs = core.table("orgs", {
  id: uuid().primaryKey(),
  name: text().notNull(),
});

export const bills = core.table("bills", {
  id: uuid().primaryKey(),
  jurisdictionId: text("jurisdiction_id").notNull(),
  sessionId: uuid("session_id").notNull(),
  originChamberId: text("origin_chamber_id"),
  billType: text("bill_type").notNull(),
  baseNumber: integer("base_number").notNull(),
  identifier: text().notNull(),
  title: text().notNull(),
  shortTitle: text("short_title"),
  stage: text().notNull(),
  introducedOn: date("introduced_on"),
  lastActionOn: date("last_action_on"),
  changedAt: timestamp("changed_at", { withTimezone: true }).notNull(),
  removedAt: timestamp("removed_at", { withTimezone: true }),
  rawObjectId: bigint("raw_object_id", { mode: "number" }),
  lastRunId: bigint("last_run_id", { mode: "number" }),
});

export const billActions = core.table("bill_actions", {
  id: uuid().primaryKey(),
  billId: uuid("bill_id").notNull(),
  ordinal: integer().notNull(),
  actedOn: date("acted_on").notNull(),
  chamberId: text("chamber_id"),
  actor: text().notNull(),
  description: text().notNull(),
  removedAt: timestamp("removed_at", { withTimezone: true }),
});

export const billSponsors = core.table("bill_sponsors", {
  id: uuid().primaryKey(),
  billId: uuid("bill_id").notNull(),
  personId: uuid("person_id"),
  nameRaw: text("name_raw").notNull(),
  kind: text().notNull(),
  ordinal: smallint().notNull(),
  removedOn: date("removed_on"),
});

export const billVersions = core.table("bill_versions", {
  id: uuid().primaryKey(),
  billId: uuid("bill_id").notNull(),
});

// OFM fiscal note packages and their agency notes (K-94, decision 0112). The bill and text pages
// read them (spec section 18).
export const fiscalNotePackages = core.table("fiscal_note_packages", {
  packageId: integer("package_id").primaryKey(),
  billId: uuid("bill_id").notNull(),
  versionId: uuid("version_id"),
  versionKey: text("version_key").notNull(),
  proposed: boolean().notNull(),
  amendment: text(),
  status: text().notNull(),
  title: text().notNull(),
  publishedOn: date("published_on").notNull(),
  sourceUrl: text("source_url").notNull(),
  removedAt: timestamp("removed_at", { withTimezone: true }),
  parseStatus: text("parse_status").notNull(),
  lastRunId: bigint("last_run_id", { mode: "number" }),
});

export const fiscalNotes = core.table("fiscal_notes", {
  id: uuid().primaryKey(),
  billId: uuid("bill_id").notNull(),
  versionId: uuid("version_id"),
  agency: text().notNull(),
  publishedOn: date("published_on").notNull(),
  amounts: jsonb().notNull(),
  fte: numeric({ precision: 8, scale: 2 }),
  localImpact: boolean("local_impact"),
  sourceUrl: text("source_url").notNull(),
  parseStatus: text("parse_status").notNull(),
  packageId: integer("package_id"),
  page: smallint(),
  agencyCode: text("agency_code"),
  form: text(),
  impact: text(),
});

export const billVersionSections = core.table("bill_version_sections", {
  id: uuid().primaryKey(),
  versionId: uuid("version_id").notNull(),
});

export const votes = core.table("votes", {
  id: uuid().primaryKey(),
  billId: uuid("bill_id"),
  chamberId: text("chamber_id").notNull(),
  committeeId: uuid("committee_id"),
  votedOn: date("voted_on").notNull(),
  motion: text().notNull(),
  motionKind: text("motion_kind").notNull(),
  threshold: text().notNull(),
  recordKind: text("record_kind").notNull(),
  result: text(),
  reportedCounts: jsonb("reported_counts").notNull(),
  countsMatch: boolean("counts_match"),
  removedAt: timestamp("removed_at", { withTimezone: true }),
  rawObjectId: bigint("raw_object_id", { mode: "number" }),
  lastRunId: bigint("last_run_id", { mode: "number" }),
});

export const voteCasts = core.table("vote_casts", {
  id: uuid().primaryKey(),
  voteId: uuid("vote_id").notNull(),
  personId: uuid("person_id"),
  nameRaw: text("name_raw").notNull(),
  position: text().notNull(),
  partyAtVote: text("party_at_vote"),
  districtAtVote: text("district_at_vote"),
});

export const committees = core.table("committees", {
  id: uuid().primaryKey(),
  name: text().notNull(),
});

export const eventKeys = core.table("event_keys", {
  id: bigint({ mode: "number" }).primaryKey(),
  billId: uuid("bill_id").notNull(),
  type: text().notNull(),
});
