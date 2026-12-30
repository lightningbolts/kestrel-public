// Detailed summaries and related bills for the public bill page (K-54, decision 0065). The text
// worker writes both (kestrel_ingest.text.detail and .related); these are plain reads of the
// precomputed core rows (AGENTS.md rules 24 and 25). Nothing here asks a model for anything.
import { POLICY_PROMPT, policyMatches } from "@/lib/data/policyDirection";
import type { PolicyDirection, PolicyMatch } from "@/lib/policyDirection";
import type { Reader } from "@/lib/data/bills";
import { BILL_PATH_SQL } from "@/lib/data/public";

export type DetailSection = { section: string; cite: string | null; change: string };

export type DetailBody = {
  overview: string;
  changes: string[];
  affected: string[];
  money: string[];
  dates: string[];
  sections: DetailSection[];
};

export type DetailedSummary = {
  policy?: PolicyDirection | null;
  versionId: string;
  versionLabel: string;
  versionDate: string | null;
  model: string;
  promptVersion: string;
  body: DetailBody;
  inputChars: number;
  textChars: number;
  createdAt: Date;
};

export type RelatedBill = {
  policyMatch?: PolicyMatch;
  policy?: boolean;
  billId: string;
  identifier: string;
  title: string;
  jurisdictionName: string;
  abbr: string;
  sessionName: string;
  sameJurisdiction: boolean;
  rank: number;
  similarity: number;
  href: string;
  computedAt: Date;
};

const strings = (v: unknown): string[] => (Array.isArray(v) ? v.filter((s): s is string => typeof s === "string" && s.trim() !== "") : []);

/** The stored body, read defensively: unknown keys are dropped and missing lists are empty. */
export function detailBody(raw: unknown): DetailBody | null {
  const o = (typeof raw === "string" ? JSON.parse(raw) : raw) as Record<string, unknown> | null;
  if (!o || typeof o !== "object" || typeof o.overview !== "string" || !o.overview.trim()) return null;
  const sections = Array.isArray(o.sections)
    ? o.sections.flatMap((s): DetailSection[] => {
        const r = s as Record<string, unknown> | null;
        if (!r || typeof r.section !== "string" || typeof r.change !== "string") return [];
        return [{ section: r.section, cite: typeof r.cite === "string" && r.cite ? r.cite : null, change: r.change }];
      })
    : [];
  return {
    overview: o.overview,
    changes: strings(o.changes),
    affected: strings(o.affected),
    money: strings(o.money),
    dates: strings(o.dates),
    sections,
  };
}

/** The detailed summary of the bill's newest version that has one, or null. */
export async function detailedSummary(tx: Reader, billId: string): Promise<DetailedSummary | null> {
  const { rows } = await tx.client.query<Omit<DetailedSummary, "body"> & { body: unknown }>(
    `select d.version_id as "versionId", v.version_label as "versionLabel", v.version_date as "versionDate",
            d.model, d.prompt_version as "promptVersion", d.body, d.input_chars as "inputChars",
            d.text_chars as "textChars", d.created_at as "createdAt",
            case when p.bill_id is not null then json_build_object(
              'topic', p.topic, 'object', p.object, 'direction', p.direction, 'confidence', p.confidence,
              'basis', p.basis, 'version_id', p.version_id, 'as_of', p.created_at) end as policy
       from core.detailed_summaries d
       join core.bill_versions v on v.id = d.version_id
       left join core.policy_directions p on p.bill_id = v.bill_id and p.prompt_version = $2
         and p.version_id = d.version_id and p.summary_prompt_version = d.prompt_version
      where v.bill_id = $1 and v.removed_at is null
      order by v.ordinal desc, v.version_date desc nulls last, v.id desc, d.created_at desc, d.prompt_version desc
      limit 1`,
    [billId, POLICY_PROMPT],
  );
  const row = rows[0];
  if (!row) return null;
  const body = detailBody(row.body);
  return body ? { ...row, body } : null;
}

// MinHash may finish after the policy pass. Hide a later shared-text match in either direction.
export const POLICY_MATCHES_SQL = `select p.* from ml.policy_matches p
  where p.bill_id = $1 and not exists (
    select 1 from core.related_bills t
     where (t.bill_id = p.bill_id and t.related_bill_id = p.related_bill_id)
        or (t.bill_id = p.related_bill_id and t.related_bill_id = p.bill_id)
  )`;

/** The bill's related bills, its own jurisdiction first, each group in rank order. */
export async function relatedBills(tx: Reader, billId: string): Promise<RelatedBill[]> {
  const { rows } = await tx.client.query<RelatedBill>(
    `select b.id as "billId", b.identifier, coalesce(b.short_title, b.title) as title,
            j.name as "jurisdictionName", j.abbr, s.name as "sessionName",
            r.same_jurisdiction as "sameJurisdiction", r.rank, r.similarity, r.policy,
            ${BILL_PATH_SQL} as href, r.computed_at as "computedAt"
       from (
         select bill_id, related_bill_id, same_jurisdiction, rank, similarity, computed_at, false as policy
           from core.related_bills where bill_id = $1
         union all
         select bill_id, related_bill_id, same_jurisdiction, rank, similarity, computed_at, true
           from (${POLICY_MATCHES_SQL}) p
       ) r
       join core.bills b on b.id = r.related_bill_id and b.removed_at is null
       join core.jurisdictions j on j.id = b.jurisdiction_id
       join core.sessions s on s.id = b.session_id
      where r.bill_id = $1
      order by r.policy, r.same_jurisdiction desc, r.rank`,
    [billId],
  );
  const matches = await policyMatches(tx.client, billId, rows.map((r) => r.billId));
  return rows.map((r) => ({ ...r, policyMatch: matches.get(r.billId), similarity: Number(r.similarity), rank: Number(r.rank) }));
}

// Summary lengths (K-61, decision 0072): one sentence, 100 words, and a legal detail of a version,
// written by the summarize_detail job into core.summary_lengths. A length the model did not give
// is null.
export type LegalDetail = {
  sections: { section: string; effect: string }[];
  statutes: { cite: string; action: string }[];
  definitions: { term: string; meaning: string }[];
  effectiveDates: string[];
  penalties: string[];
};

export type SummaryLengths = {
  versionId: string;
  model: string;
  promptVersion: string;
  oneSentence: string | null;
  hundredWords: string | null;
  legal: LegalDetail | null;
  inputChars: number;
  textChars: number;
  createdAt: Date;
};

function pairs<A extends string, B extends string>(v: unknown, a: A, b: B): Record<A | B, string>[] {
  if (!Array.isArray(v)) return [];
  return v.flatMap((item) => {
    const r = item as Record<string, unknown> | null;
    if (!r || typeof r[a] !== "string" || typeof r[b] !== "string" || !r[a].trim() || !r[b].trim()) return [];
    return [{ [a]: r[a], [b]: r[b] } as Record<A | B, string>];
  });
}

/** The stored legal detail, read defensively; null when every part is empty. */
export function legalDetail(raw: unknown): LegalDetail | null {
  const o = (typeof raw === "string" ? JSON.parse(raw) : raw) as Record<string, unknown> | null;
  if (!o || typeof o !== "object" || Array.isArray(o)) return null;
  const out: LegalDetail = {
    sections: pairs(o.sections, "section", "effect"),
    statutes: pairs(o.statutes, "cite", "action"),
    definitions: pairs(o.definitions, "term", "meaning"),
    effectiveDates: strings(o.effective_dates),
    penalties: strings(o.penalties),
  };
  return Object.values(out).some((l) => l.length > 0) ? out : null;
}

/** The newest prompt version's summary lengths of each version of the bill. */
export async function summaryLengths(tx: Reader, billId: string): Promise<SummaryLengths[]> {
  const { rows } = await tx.client.query<Omit<SummaryLengths, "legal"> & { legal: unknown }>(
    `select distinct on (l.version_id)
            l.version_id as "versionId", l.model, l.prompt_version as "promptVersion",
            l.one_sentence as "oneSentence", l.hundred_words as "hundredWords", l.legal,
            l.input_chars as "inputChars", l.text_chars as "textChars", l.created_at as "createdAt"
       from core.summary_lengths l
       join core.bill_versions v on v.id = l.version_id
      where v.bill_id = $1 and v.removed_at is null
      order by l.version_id, l.created_at desc`,
    [billId],
  );
  return rows.map((r) => ({
    ...r,
    oneSentence: r.oneSentence?.trim() ? r.oneSentence : null,
    hundredWords: r.hundredWords?.trim() ? r.hundredWords : null,
    legal: r.legal == null ? null : legalDetail(r.legal),
  }));
}
