// The fiscal roll-up table (design spec section 11, "Fiscal roll-up"; K-66, decision 0248): cost
// by biennium and fund with totals, then by agency, then the bills that add no figure, with "Not
// parsed" on its own line. Every amount and count links to the notes behind it. Precomputed rows
// only (AGENTS.md rule 25); this component sums nothing.
import Link from "next/link";
import { formatDollars } from "@/lib/data/fiscalNotes";
import { notesHref, rollupTable, type LineKind, type RollupLine, type RollupScope } from "@/lib/data/fiscalRollup";
import { formatCount, plural } from "@/lib/format";

const COUNT_LINES: { kind: Exclude<LineKind, "total" | "fund" | "agency">; label: string }[] = [
  { kind: "not_parsed", label: "Not parsed" },
  { kind: "indeterminate", label: "Cost indeterminate" },
  { kind: "no_impact", label: "No fiscal impact" },
  { kind: "no_note", label: "No fiscal note yet" },
  { kind: "outside", label: "Not covered by OFM (other legislatures)" },
];

function Amount({ slug, scope, line }: { slug: string; scope: RollupScope; line: RollupLine | undefined }) {
  if (!line || line.amount === null) return <span className="note">—</span>;
  return (
    <Link
      className="fig"
      href={notesHref(slug, { kind: scope.kind, id: scope.id, line: line.line, biennium: line.biennium, label: line.label })}
      title={plural(line.notes.length, "note")}
    >
      {formatDollars(line.amount)}
    </Link>
  );
}

function ByLabel({ slug, scope, kind, head }: { slug: string; scope: RollupScope; kind: "fund" | "agency"; head: string }) {
  const table = rollupTable(scope.lines);
  const rows = table.rows(kind);
  if (rows.length === 0) return null;
  return (
    <div className="box scroll-x">
      <table className="t" data-fiscal={kind}>
        <thead>
          <tr>
            <th scope="col">{head}</th>
            {table.bienniums.map((b) => (
              <th key={b} scope="col" className="num">
                {b}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((r) => (
            <tr key={r.label}>
              <td>{r.label}</td>
              {table.bienniums.map((b) => (
                <td key={b} className="num nowrap">
                  <Amount slug={slug} scope={scope} line={r.cells.get(b)} />
                </td>
              ))}
            </tr>
          ))}
          <tr data-fiscal-total="">
            <th scope="row">Total</th>
            {table.bienniums.map((b) => (
              <td key={b} className="num nowrap">
                <strong>
                  <Amount slug={slug} scope={scope} line={table.totals.get(b)} />
                </strong>
              </td>
            ))}
          </tr>
        </tbody>
      </table>
    </div>
  );
}

/** The bills that add no amount, each on its own line, "Not parsed" first. */
export function FiscalCounts({ slug, scope }: { slug: string; scope: RollupScope }) {
  const table = rollupTable(scope.lines);
  const lines = COUNT_LINES.flatMap((c) => {
    const l = table.count(c.kind);
    return l ? [{ ...c, l }] : [];
  });
  if (lines.length === 0) return null;
  return (
    <div className="box scroll-x">
      <table className="t" data-fiscal="counts">
        <thead>
          <tr>
            <th scope="col">Bills with no amount counted</th>
            <th scope="col" className="num">
              Bills
            </th>
            <th scope="col" className="num">
              Notes
            </th>
          </tr>
        </thead>
        <tbody>
          {lines.map(({ kind, label, l }) => (
            <tr key={kind} data-line={kind}>
              <td>{label}</td>
              <td className="num">
                <Link className="fig" href={notesHref(slug, { kind: scope.kind, id: scope.id, line: kind })}>
                  {formatCount(l.bill_ids.length)}
                </Link>
              </td>
              <td className="num">{l.notes.length ? formatCount(l.notes.length) : <span className="note">—</span>}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export function FiscalRollupTables({ slug, scope }: { slug: string; scope: RollupScope }) {
  if (scope.lines.length === 0) return <p className="empty box">No tracked bills here have a fiscal note.</p>;
  const hasAmounts = scope.lines.some((l) => l.line === "total");
  return (
    <div className="stack">
      {hasAmounts ? (
        <>
          <ByLabel slug={slug} scope={scope} kind="fund" head="Fund" />
          <ByLabel slug={slug} scope={scope} kind="agency" head="Agency" />
        </>
      ) : (
        <p className="note">No parsed fiscal note here has a cost estimate.</p>
      )}
      <FiscalCounts slug={slug} scope={scope} />
      <p className="note">
        Each bill counts its newest fiscal note on a bill version. Notes on amendments and proposed substitutes are not
        added. A note that could not be read is counted as not parsed, never as zero.
      </p>
    </div>
  );
}

/** The dashboard's short form: each biennium's total, the bills with no amount, and a link on. */
export function FiscalSummary({ slug, scope, href }: { slug: string; scope: RollupScope; href: string }) {
  const table = rollupTable(scope.lines);
  return (
    <div className="stack">
      {scope.lines.length === 0 ? (
        <p className="empty box">No tracked bills here have a fiscal note.</p>
      ) : (
        <>
          {table.bienniums.length > 0 ? (
            <div className="box scroll-x">
              <table className="t" data-fiscal="summary">
                <thead>
                  <tr>
                    <th scope="col">Biennium</th>
                    <th scope="col" className="num">
                      Total cost
                    </th>
                  </tr>
                </thead>
                <tbody>
                  {table.bienniums.map((b) => (
                    <tr key={b}>
                      <td>{b}</td>
                      <td className="num nowrap">
                        <Amount slug={slug} scope={scope} line={table.totals.get(b)} />
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : null}
          <FiscalCounts slug={slug} scope={scope} />
        </>
      )}
      <p className="note">
        <Link href={href}>Open the full fiscal roll-up</Link>, by fund and agency.
      </p>
    </div>
  );
}
