// The bill page's summary box with its lengths (K-61, decision 0072): one sentence, the plain
// summary (K-53, decision 0064), 100 words, and a legal detail, all of one version. The text worker
// writes them with a language model; the page only reads the stored rows. Each length names the
// version it describes, says it is machine-written, and carries its model, date, and source
// (AGENTS.md section 8). A length with no stored row has no segment: never a placeholder or mock text.
import type { ReactNode } from "react";
import { CitedSummaryBody } from "@/components/CitedSummary";
import { LengthSwitch } from "@/components/LengthSwitch";
import { plainSummaries } from "@/components/PlainSummary";
import { SourceLine } from "@/components/SourceLine";
import { coveredPercent, formatDate } from "@/lib/format";
import type { LegalDetail, SummaryLengths } from "@/lib/data/machineText";
import type { CitedSentence, Summary, Version } from "@/lib/data/versions";

/** The lengths in the order the control shows them, shortest first. */
export const LENGTHS = [
  { value: "sentence", label: "One sentence" },
  { value: "plain", label: "Plain English" },
  { value: "words", label: "100 words" },
  { value: "legal", label: "Legal detail" },
] as const;

export type LengthValue = (typeof LENGTHS)[number]["value"];

/** The length a reader sees first: the plain summary, the one the box showed before K-61. */
export const DEFAULT_LENGTH: LengthValue = "plain";

export type LengthChoice = {
  value: LengthValue;
  label: string;
  model: string;
  createdAt: Date | string;
  adapter: "bill-summary" | "bill-summary-lengths";
  /** The model read only the first part of the version's text. */
  partial: boolean;
  /** The share of the version's text the model read, as a whole percent. */
  pct?: number;
  /** A cited plain summary's sentences and their Spanish version (K-72). */
  cited?: { sentences: CitedSentence[]; spanish: CitedSentence[] | null };
} & ({ kind: "text"; body: string } | { kind: "legal"; legal: LegalDetail });

/**
 * The newest version (versions run oldest first) with a plain summary or any stored length, and
 * every length stored for it, in control order. Null when no version has one. All lengths come
 * from one version, so switching never mixes an older version's summary with a newer one's.
 */
export function summaryChoices(
  versions: Version[],
  summaries: Summary[],
  lengths: SummaryLengths[],
): { version: Version; choices: LengthChoice[] } | null {
  const plain = plainSummaries(summaries);
  const byVersion = new Map(lengths.map((l) => [l.versionId, l] as const));
  for (let i = versions.length - 1; i >= 0; i--) {
    const version = versions[i]!;
    const p = plain.get(version.id);
    const l = byVersion.get(version.id);
    const fromLengths = l
      ? { model: l.model, createdAt: l.createdAt, adapter: "bill-summary-lengths" as const, partial: l.inputChars < l.textChars, pct: coveredPercent(l.inputChars, l.textChars) }
      : null;
    const choices: LengthChoice[] = [];
    for (const { value, label } of LENGTHS) {
      if (value === "plain" && p) {
        const cited = p.sentences ? { sentences: p.sentences, spanish: p.spanish } : undefined;
        choices.push({ value, label, kind: "text", body: p.body, model: p.model, createdAt: p.createdAt, adapter: "bill-summary", partial: false, cited });
      } else if (value === "sentence" && fromLengths && l?.oneSentence) {
        choices.push({ value, label, kind: "text", body: l.oneSentence, ...fromLengths });
      } else if (value === "words" && fromLengths && l?.hundredWords) {
        choices.push({ value, label, kind: "text", body: l.hundredWords, ...fromLengths });
      } else if (value === "legal" && fromLengths && l?.legal) {
        choices.push({ value, label, kind: "legal", legal: l.legal, ...fromLengths });
      }
    }
    if (choices.length > 0) return { version, choices };
  }
  return null;
}

/** The length the address asks for when this version has it, else the default, else the first. */
export function pickLength(choices: LengthChoice[], asked: string | null | undefined): LengthValue {
  const has = (v: string | null | undefined) => choices.find((c) => c.value === v)?.value;
  return has(asked) ?? has(DEFAULT_LENGTH) ?? choices[0]!.value;
}

function describes(version: Version): string {
  return `${version.label}${version.versionDate ? `, ${formatDate(version.versionDate)}` : ""}`;
}

function Items({ title, items }: { title: string; items: ReactNode[] }) {
  if (items.length === 0) return null;
  return (
    <>
      <h3>{title}</h3>
      <ul>
        {items.map((item, i) => (
          <li key={i}>{item}</li>
        ))}
      </ul>
    </>
  );
}

export function LegalDetailBody({ legal }: { legal: LegalDetail }) {
  return (
    <div className="legal-detail">
      <Items
        title="Sections"
        items={legal.sections.map((s) => (
          <>
            <strong>{s.section}</strong>: {s.effect}
          </>
        ))}
      />
      <Items
        title="Statutes"
        items={legal.statutes.map((s) => (
          <>
            <strong>{s.cite}</strong>: {s.action}
          </>
        ))}
      />
      <Items
        title="Definitions"
        items={legal.definitions.map((d) => (
          <>
            <strong>{d.term}</strong>: {d.meaning}
          </>
        ))}
      />
      <Items title="Effective dates" items={legal.effectiveDates} />
      <Items title="Penalties" items={legal.penalties} />
    </div>
  );
}

/** One length in its box (the machine-written label, the body, the model and date), the source under it. */
export function LengthPanel({
  choice,
  version,
  timeZone,
  textHref,
}: {
  choice: LengthChoice;
  version: Version;
  timeZone?: string;
  /** The text page on this version, which a cited sentence's line reference opens. */
  textHref: string;
}) {
  return (
    <>
    <div className="box pad" data-length={choice.value}>
      <p className="note m-0">
        <strong>Machine-written</strong> from {describes(version)}.
        {choice.partial ? ` Covers only the first ${choice.pct}% of this version's text; later sections are not summarized.` : ""}
      </p>
      {choice.kind === "legal" ? (
        <LegalDetailBody legal={choice.legal} />
      ) : choice.cited ? (
        <CitedSummaryBody sentences={choice.cited.sentences} spanish={choice.cited.spanish} textHref={textHref} officialUrl={version.url} />
      ) : (
        <p className="summary">{choice.body}</p>
      )}
      <p className="note m-0">
        Generated with {choice.model}. Machine summaries can miss or misstate details; check the official text before relying on it.
      </p>
    </div>
    <SourceLine sources={[{ adapter: choice.adapter, asOf: choice.createdAt }]} timeZone={timeZone} />
    </>
  );
}

/** The control and the chosen length. `href` is the bill page's own address. */
export function SummaryLengthsBox({
  version,
  choices,
  asked,
  href,
  timeZone,
}: {
  version: Version;
  choices: LengthChoice[];
  asked?: string | null;
  href: string;
  timeZone?: string;
}) {
  const initial = pickLength(choices, asked);
  const panels = Object.fromEntries(
    choices.map((c) => [c.value, <LengthPanel key={c.value} choice={c} version={version} timeZone={timeZone} textHref={`${href}/text?version=${version.id}`} />]),
  );
  const options = choices.map((c) => ({ value: c.value, label: c.label, href: `${href}?summary=${c.value}#summary` }));
  return <LengthSwitch options={options} initial={initial} panels={panels} />;
}
