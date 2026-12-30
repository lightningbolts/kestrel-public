// Public OpenGraph and Twitter metadata builders (K-915; design spec sections 4, 9, and 10).
// Pure and public-data only: no workspace name, position, client, or draft can enter these values.
// Page modules import these builders so App Router pages export only Next.js-supported names.
import { partySuffix } from "@/lib/party";

export type BillSocialInput = {
  identifier: string;
  title: string;
  stage: string;
  sponsor: { name: string; party: string | null; district: string | null } | null;
  jurisdiction: string;
  session: string;
  url: string;
};

/** The public OpenGraph and Twitter card for a bill: number and stage, prime sponsor, and place. */
export function billSocialMetadata(input: BillSocialInput) {
  const clause = (value: string) => value.trim().replace(/[.\s]+$/, "");
  const title = `${input.identifier}, ${input.stage}`;
  const suffix = input.sponsor ? partySuffix(input.sponsor.party, input.sponsor.district) : "";
  const sponsor = input.sponsor ? `Prime sponsor ${input.sponsor.name}${suffix ? ` (${suffix})` : ""}` : null;
  const description = [`${input.identifier}, ${input.stage}`, input.title, sponsor, `${input.jurisdiction}, ${input.session}`]
    .filter((part): part is string => Boolean(part && part.trim()))
    .map(clause)
    .join(". ");
  const text = description ? `${description}.` : `${title}.`;
  return {
    title,
    description: text,
    openGraph: {
      title,
      description: text,
      url: input.url,
      siteName: "Kestrel",
      type: "article" as const,
      locale: "en_US",
    },
    twitter: {
      card: "summary" as const,
      title,
      description: text,
    },
    alternates: { canonical: input.url },
  };
}

/** A bill's prime sponsor: only a sponsor stored as primary, never the first cosponsor. */
export function primarySponsor<T extends { kind: string }>(sponsors: readonly T[]): T | null {
  return sponsors.find((s) => s.kind === "primary") ?? null;
}

export type PersonSocialInput = {
  name: string;
  party: string;
  partySuffix: string;
  district: string;
  role: string;
  chamber: string;
  legislature: string | null;
  url: string;
};

/** The public OpenGraph and Twitter card for a legislator: name, party, district, and place. */
export function personSocialMetadata(input: PersonSocialInput) {
  const clause = (value: string) => value.trim().replace(/[.\s]+$/, "");
  const title = `${input.name}${input.partySuffix ? ` (${input.partySuffix})` : ""}`;
  const partyDistrict = [input.party, input.district].filter((v) => v && v.trim()).join(", ");
  const place = [input.chamber, input.legislature].filter((v): v is string => Boolean(v && v.trim())).join(", ");
  const who = [input.name, input.role].filter((v) => v && v.trim()).join(", ");
  const description = [who, partyDistrict, place]
    .filter((part) => part && part.trim())
    .map(clause)
    .join(". ");
  const text = description ? `${description}.` : `${title}.`;
  return {
    title,
    description: text,
    openGraph: {
      title,
      description: text,
      url: input.url,
      siteName: "Kestrel",
      type: "profile" as const,
      locale: "en_US",
    },
    twitter: {
      card: "summary" as const,
      title,
      description: text,
    },
    alternates: { canonical: input.url },
  };
}

export type VoteSocialInput = {
  label: string;
  motion: string;
  result: string | null;
  tally: { aye: number; nay: number } | null;
  parties: { name: string; aye: number; nay: number }[];
  jurisdiction: string;
  session: string;
  url: string;
};

/** The public OpenGraph and Twitter card for a vote: result, tally, and party split. */
export function voteSocialMetadata(input: VoteSocialInput) {
  const clause = (value: string) => value.trim().replace(/[.\s]+$/, "");
  const title = [input.label, input.result].filter((v): v is string => Boolean(v)).map(clause).join(", ");
  const count = input.tally ? `Aye ${input.tally.aye} to Nay ${input.tally.nay}` : null;
  const parties = input.parties.map((p) => `${p.name} ${p.aye} aye, ${p.nay} nay`).join("; ");
  const outcome = [input.result, count].filter((v): v is string => Boolean(v)).map(clause).join(", ");
  const label = clause(input.label);
  const motion = clause(input.motion);
  const description = [
    label,
    motion && motion !== label ? motion : null,
    outcome,
    parties || null,
    `${input.jurisdiction}, ${input.session}`,
  ]
    .filter((part): part is string => Boolean(part && part.trim()))
    .map(clause)
    .join(". ");
  const text = description ? `${description}.` : `${title}.`;
  return {
    title: title || clause(input.label),
    description: text,
    openGraph: {
      title: title || clause(input.label),
      description: text,
      url: input.url,
      siteName: "Kestrel",
      type: "article" as const,
      locale: "en_US",
    },
    twitter: {
      card: "summary" as const,
      title: title || clause(input.label),
      description: text,
    },
    alternates: { canonical: input.url },
  };
}

/**
 * The status line in a vote citation: a numeric Aye/Nay tally belongs only to a roll call. A voice
 * or unrecorded vote names its recorded result without inventing counts, and a committee report
 * names its signatures, never Aye or Nay (AGENTS.md rule 9).
 */
export function voteCitationStatus(input: {
  recordKind: string;
  result: string | null;
  tally: { aye: number; nay: number } | null;
  report?: boolean;
}): string | null {
  if (input.report || input.recordKind === "committee_report") return "Committee report signatures";
  if (input.recordKind === "roll_call") {
    return [input.result, input.tally ? `${input.tally.aye} to ${input.tally.nay}` : null]
      .filter((part): part is string => Boolean(part))
      .join(", ") || null;
  }
  const kind = input.recordKind === "voice" ? "voice vote" : "vote without a roll call";
  if (input.result) return `${input.result} by ${kind}`;
  return kind.charAt(0).toUpperCase() + kind.slice(1);
}
