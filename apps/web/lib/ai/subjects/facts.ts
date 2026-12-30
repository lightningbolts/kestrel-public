// The facts builders of the AI subjects (K-725, decision 0702). A builder reads, for one subject,
// only what Kestrel has stored and the subject's page already reads (precomputed tables, rule 25;
// decision 0687), and writes it as the facts block an answer is written from. It runs only on a
// cache miss at generate time and for the on-device input route, never when a page renders.
//
// The builders themselves are K-726, registered below: one per public kind. A kind with no
// builder answers 404 when generating (there is nothing to write from), while saved answers still
// read. ws_insights is K-729.
import type { ClientBase } from "pg";
import type { WorkspaceTx } from "@/lib/db";
import type { SubjectFacts, SubjectKind, SubjectRef } from "./presets";
import { committeeFacts } from "./facts/committee";
import { dashboardFacts } from "./facts/dashboard";
import { districtMapFacts } from "./facts/district_map";
import { personFacts } from "./facts/person";
import { trendFacts } from "./facts/trend";
import { voteFactsBuilder } from "./facts/vote";
import { wsInsightsFacts } from "./facts/ws_insights";

export type FactsContext = {
  /** The parsed id: its base and the one part it names, if any. */
  ref: SubjectRef;
  /**
   * For a workspace subject, the workspace the request is bound to (lib/db bindWorkspace), with
   * the client a guest is limited to and the transaction itself, so a builder can use the
   * workspace reads that take a WorkspaceTx (K-729). Row-level security and the helper's filter
   * both apply. Null for public subjects, whose client is a public connection (withPublic) that no
   * workspace row can reach.
   */
  workspace: { id: string; slug: string; name: string; clientId: string | null; tx: WorkspaceTx } | null;
};

/** What the subject is, for the prompt's label, with its facts; null when there is no such subject. */
export type BuiltFacts = SubjectFacts & { label: string };

/**
 * One kind's builder: `(client, subjectId, ctx) => {text, facts, asOf} | null` (plan 3.1), plus
 * the subject's label. `asOf` is the newest computed_at / as-of time behind the facts, stored as
 * ai_outputs.facts_as_of.
 */
export type FactsBuilder = (client: ClientBase, subjectId: string, ctx: FactsContext) => Promise<BuiltFacts | null>;

const BUILDERS: Partial<Record<SubjectKind, FactsBuilder>> = {
  person: personFacts,
  committee: committeeFacts,
  vote: voteFactsBuilder,
  dashboard: dashboardFacts,
  trend: trendFacts,
  district_map: districtMapFacts,
  ws_insights: wsInsightsFacts,
};

/** The builder of `kind`, or null while it has none. */
export function factsBuilder(kind: SubjectKind): FactsBuilder | null {
  return BUILDERS[kind] ?? null;
}

/**
 * Set or clear one kind's builder. K-726 registers the real builders here; tests register stubs.
 * Returns the builder it replaced, so a test can put it back.
 */
export function setFactsBuilder(kind: SubjectKind, builder: FactsBuilder | null): FactsBuilder | null {
  const before = BUILDERS[kind] ?? null;
  if (builder) BUILDERS[kind] = builder;
  else delete BUILDERS[kind];
  return before;
}
