// After enactment (spec section 18, B7; K-68, decision 0256): the dates a Washington session law
// states and the sections the governor vetoed, as the text worker parsed them
// (services/ingest/src/kestrel_ingest/text/after_enactment.py). A date that did not parse is null,
// and the panel shows "Not available" with a link to the official text; nothing is estimated.
import type { Reader } from "@/lib/data/bills";

export type EnactmentDate = {
  kind: "effective" | "expires" | "contingent";
  /** YYYY-MM-DD, or null when the words give no date that parses. */
  onDate: string | null;
  /** The sections it covers; empty is the whole act, less exceptSections. */
  sections: number[];
  exceptSections: number[];
  cite: string;
  quote: string;
};

export type VetoedSection = { section: number; partial: boolean; heading: string; excerpt: string };

export type Enactment = {
  versionId: string;
  versionLabel: string;
  /** The session law's official PDF. */
  url: string;
  sessionLaw: string | null;
  approvedOn: string | null;
  partialVeto: boolean;
  vetoMessage: string | null;
  asOf: Date;
  dates: EnactmentDate[];
  vetoed: VetoedSection[];
};

/** The bill's newest parsed session law, or null when none has been read. */
export async function enactmentForBill(tx: Reader, billId: string): Promise<Enactment | null> {
  const { rows } = await tx.client.query<Omit<Enactment, "dates" | "vetoed">>(
    `select e.version_id as "versionId", v.version_label as "versionLabel", v.url,
            b.session_law_cite as "sessionLaw", e.approved_on::text as "approvedOn",
            e.partial_veto as "partialVeto", e.veto_message as "vetoMessage", e.changed_at as "asOf"
       from core.enactments e
       join core.bill_versions v on v.id = e.version_id
       join core.bills b on b.id = e.bill_id
      where e.bill_id = $1 and v.removed_at is null
      order by v.ordinal desc, e.first_parsed_at desc
      limit 1`,
    [billId],
  );
  const head = rows[0];
  if (!head) return null;
  const dates = await tx.client.query<EnactmentDate>(
    `select kind, on_date::text as "onDate", sections, except_sections as "exceptSections", cite, quote
       from core.enactment_dates where version_id = $1 order by ordinal`,
    [head.versionId],
  );
  const vetoed = await tx.client.query<VetoedSection>(
    `select section, partial, heading, excerpt from core.vetoed_sections where version_id = $1 order by section`,
    [head.versionId],
  );
  return { ...head, dates: dates.rows, vetoed: vetoed.rows };
}

/** "section 4", "sections 3 and 5", "sections 1, 2, and 7". */
export function sectionsPhrase(sections: number[]): string {
  if (sections.length === 1) return `section ${sections[0]}`;
  if (sections.length === 2) return `sections ${sections[0]} and ${sections[1]}`;
  return `sections ${sections.slice(0, -1).join(", ")}, and ${sections[sections.length - 1]}`;
}

/** What a date row covers, in plain words: "The act, except section 4", "Section 3". */
export function coverage(d: Pick<EnactmentDate, "sections" | "exceptSections">): string {
  if (d.sections.length > 0) {
    const s = sectionsPhrase(d.sections);
    return s.charAt(0).toUpperCase() + s.slice(1);
  }
  return d.exceptSections.length > 0 ? `The act, except ${sectionsPhrase(d.exceptSections)}` : "The act";
}

export const KIND_LABEL: Record<EnactmentDate["kind"], string> = {
  effective: "Takes effect",
  expires: "Expires",
  contingent: "Depends on a condition",
};
