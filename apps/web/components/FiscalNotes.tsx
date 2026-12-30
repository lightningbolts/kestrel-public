// The fiscal note panel (design spec section 11, decisions 0112 and 0138): the newest package's
// totals first, then each agency's note folded under its name, and every older package folded under
// a line that names it. A note's own table has cost by biennium and account, FTEs, and local impact,
// with a link to the note in OFM's PDF. A note that did not parse says so with its link. Other
// legislatures' notes (K-224, decision 0301) are one note each, linked to the legislature's own page.
import { OutLink } from "@/components/OutLink";
import { SourceLine } from "@/components/SourceLine";
import { fiscalTable, formatDollars, type FiscalAmounts, type FiscalNote, type FiscalPackage } from "@/lib/data/fiscalNotes";
import { formatDate } from "@/lib/format";

const STATUS: Record<FiscalPackage["status"], string> = { partial: "Partial", final: "Final", revised: "Revised", published: "" };

/** The message for an agency note whose figures could not be read, followed by its PDF link. */
export const NOTE_UNREADABLE = "We could not read this agency's fiscal note into a table; open the PDF to view it.";

/**
 * On the text page, by version: Washington's notes name the version they cost; another state's
 * show only when one does. The bill page shows the panel for every bill (decision 0301).
 */
export function showsFiscal(abbr: string, packages: readonly FiscalPackage[]): boolean {
  return abbr.toLowerCase() === "wa" || packages.length > 0;
}

export function packageHeading(
  p: Pick<FiscalPackage, "status" | "proposed" | "amendment" | "versionLabel"> & { source?: string },
): string {
  if (p.status === "published") {
    const kind = p.source === "us-cbo" ? "CBO cost estimate" : "Fiscal note";
    return p.versionLabel ? `${kind}: ${p.versionLabel}` : kind;
  }
  const status = STATUS[p.status];
  // OFM puts a proposed substitute's draft name in the amendment field too, so proposed wins.
  if (p.proposed) return `${status} fiscal note on proposed substitute`;
  if (p.amendment) return `${status} fiscal note on amendment ${p.amendment}`;
  return `${status} fiscal note on ${p.versionLabel}`;
}

/**
 * FTE staff years with the site's digit grouping ("1,234.5"): a note states them to a decimal or
 * two, so they keep up to two places, never a float's tail ("0.30000000000000004").
 */
export function formatFte(fte: number): string {
  return fte.toLocaleString("en-US", { maximumFractionDigits: 2 });
}

/** Every note's cost in a package, added account by account, for the package's own totals table. */
export function packageAmounts(notes: readonly FiscalNote[]): FiscalAmounts {
  const out: FiscalAmounts = {};
  for (const note of notes) {
    for (const [biennium, accounts] of Object.entries(note.amounts)) {
      const into = (out[biennium] ??= {});
      for (const [account, amount] of Object.entries(accounts)) into[account] = (into[account] ?? 0) + amount;
    }
  }
  return out;
}

/** The newest package's totals: every agency's cost for each biennium and account, with a Total row. */
function PackageTotals({ notes }: { notes: readonly FiscalNote[] }) {
  const table = fiscalTable(packageAmounts(notes));
  if (table.accounts.length === 0) return null;
  return (
    <div className="scroll-x fn-totals">
      <table className="t">
        <caption className="sr-only">Total cost of this package</caption>
        <thead>
          <tr>
            <th scope="col">Account</th>
            {table.bienniums.map((b) => (
              <th scope="col" className="num nowrap" key={b}>
                {b}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {table.accounts.map((a) => (
            <tr key={a}>
              <td>{a}</td>
              {table.bienniums.map((b) => (
                <td className="num nowrap" key={b}>
                  {formatDollars(table.cell(a, b))}
                </td>
              ))}
            </tr>
          ))}
          {table.accounts.length > 1 ? (
            <tr>
              <th scope="row">Total</th>
              {table.bienniums.map((b) => (
                <td className="num nowrap" key={b}>
                  <strong>{formatDollars(table.total(b))}</strong>
                </td>
              ))}
            </tr>
          ) : null}
        </tbody>
      </table>
    </div>
  );
}

function NoteBody({ note, ofm }: { note: FiscalNote; ofm: boolean }) {
  const open = ofm ? "Open note in PDF" : "View official note";
  if (!note.parsed) {
    return (
      <p className="m-0">
        {ofm ? NOTE_UNREADABLE : "Figures unavailable: this note could not be read reliably."}{" "}
        <OutLink href={note.sourceUrl}>{open}</OutLink>
      </p>
    );
  }
  const table = fiscalTable(note.amounts);
  const lines: string[] = [];
  if (note.impact === "none") lines.push("No fiscal impact");
  if (note.impact === "indeterminate") lines.push("Indeterminate, agency cannot estimate cost");
  if (note.fte !== null && table.bienniums[0]) lines.push(`FTE staff years (${table.bienniums[0]}): ${formatFte(note.fte)}`);
  if (note.localImpact === true) lines.push("Local government impact indicated");
  if (note.localImpact === false) lines.push("No local government impact");
  const negative = table.bienniums.some((b) => table.accounts.some((a) => table.cell(a, b) < 0));
  return (
    <>
      {table.accounts.length > 0 ? (
        <div className="scroll-x">
          <table className="t">
            <thead>
              <tr>
                <th scope="col">Account</th>
                {table.bienniums.map((b) => (
                  <th scope="col" className="num nowrap" key={b}>
                    {b}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {table.accounts.map((a) => (
                <tr key={a}>
                  <td>{a}</td>
                  {table.bienniums.map((b) => (
                    <td className="num nowrap" key={b}>
                      {formatDollars(table.cell(a, b))}
                    </td>
                  ))}
                </tr>
              ))}
              {table.accounts.length > 1 ? (
                <tr>
                  <th scope="row">Total</th>
                  {table.bienniums.map((b) => (
                    <td className="num nowrap" key={b}>
                      <strong>{formatDollars(table.total(b))}</strong>
                    </td>
                  ))}
                </tr>
              ) : null}
            </tbody>
          </table>
        </div>
      ) : null}
      {negative ? <p className="note m-0">A minus sign indicates savings.</p> : null}
      {!ofm && table.accounts.length > 0 ? <p className="note m-0">Table shows cost only; see the official note for revenue.</p> : null}
      {lines.map((l) => (
        <p className="m-0" key={l}>
          {l}
        </p>
      ))}
      <p className="m-0">
        <OutLink href={note.sourceUrl}>{open}</OutLink>
      </p>
    </>
  );
}

/** A package's date line, with the OFM package link after a comma. */
function PackageMeta({ p, ofm }: { p: FiscalPackage; ofm: boolean }) {
  return (
    <p className="fn-meta note m-0">
      <span>{p.publishedOn ? `Published ${formatDate(p.publishedOn)}` : `First seen ${formatDate(p.firstSeen)}`}</span>
      {ofm ? (
        <>
          {", "}
          <OutLink href={p.sourceUrl}>Open OFM package PDF</OutLink>
        </>
      ) : null}
    </p>
  );
}

/** The package's agencies, each folded under its own name; the newest package also shows its totals. */
function PackageBody({ p, ofm, totals }: { p: FiscalPackage; ofm: boolean; totals: boolean }) {
  return (
    <>
      {p.notes.length === 0 && p.parseStatus === "link_only" ? (
        <p className="m-0">
          <OutLink href={p.sourceUrl}>View official note</OutLink>
        </p>
      ) : p.notes.length === 0 ? (
        <p className="m-0">
          {p.parseStatus === "pending"
            ? "Queued: figures not extracted yet."
            : "Not parsed: this package could not be read reliably."}{" "}
          <OutLink href={p.sourceUrl}>{ofm ? "Open OFM package PDF" : "View official note"}</OutLink>
        </p>
      ) : (
        <>
          {totals ? <PackageTotals notes={p.notes} /> : null}
          <div className="fn-agencies">
            {p.notes.map((n) => (
              <details key={n.id} className="fn-agency">
                <summary className="fn-agency-name">{n.agency}</summary>
                <div className="fn-note">
                  <NoteBody note={n} ofm={ofm} />
                </div>
              </details>
            ))}
          </div>
        </>
      )}
    </>
  );
}

function PackageBox({ p, timeZone, newest }: { p: FiscalPackage; timeZone: string; newest: boolean }) {
  const ofm = p.source === "wa-ofm";
  const heading = packageHeading(p);
  // Never repeat the section's own "Fiscal note" <h2> inside the card.
  const showHeading = heading !== "Fiscal note";
  if (newest) {
    return (
      <div className="fn-pkg" id={`fiscal-${p.packageId}`}>
        <div className="fn-body box-stack">
          {showHeading ? <h3 className="fn-title m-0">{heading}</h3> : null}
          <PackageMeta p={p} ofm={ofm} />
          <PackageBody p={p} ofm={ofm} totals />
        </div>
        <SourceLine sources={[{ adapter: p.adapter, asOf: p.asOf }]} timeZone={timeZone} />
      </div>
    );
  }
  return (
    <details className="fn-pkg" id={`fiscal-${p.packageId}`}>
      <summary className="fn-pkg-summary">
        <span className="fn-title">{heading}</span>
        <span className="fn-meta note">
          {p.publishedOn ? `Published ${formatDate(p.publishedOn)}` : `First seen ${formatDate(p.firstSeen)}`}
        </span>
      </summary>
      <div className="fn-body box-stack">
        <PackageMeta p={p} ofm={ofm} />
        <PackageBody p={p} ofm={ofm} totals={false} />
      </div>
      <SourceLine sources={[{ adapter: p.adapter, asOf: p.asOf }]} timeZone={timeZone} />
    </details>
  );
}

/**
 * The packages, newest first: the newest package's totals open, every agency and every older
 * package folded. `empty` is the line for no packages; `fallback` is the source an empty panel cites.
 */
export function FiscalNotes({
  packages,
  timeZone,
  empty,
  fallback,
}: {
  packages: FiscalPackage[];
  timeZone: string;
  empty: string;
  fallback: { adapter: string | null; asOf: Date | string | null } | null;
}) {
  if (packages.length === 0) {
    return (
      <>
        <p className="empty box">{empty}</p>
        <SourceLine sources={[]} fallback={fallback} timeZone={timeZone} />
      </>
    );
  }
  return (
    <div className="stack">
      {packages.map((p, i) => (
        <PackageBox key={p.packageId} p={p} timeZone={timeZone} newest={i === 0} />
      ))}
    </div>
  );
}
