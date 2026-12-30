"use client";

// The district map page's table and its list of blank reasons (spec section 7, decision 0082). It
// is a client component so it can take the very district objects the map gets (K-415, decision
// 0473): React sends an object it has already sent as a reference, so each district's members and
// figures reach the browser once, in the map's props, with this table's HTML rendered from them on
// the server. As a server component the table went out a second time in the RSC payload.
import { Fig } from "@/components/Dashboard";
import { PersonName } from "@/components/PersonName";
import { districtBlank, districtFigure, OVERLAYS, SCORES, type DistrictDatum, type DistrictMeasure } from "@/lib/map/modes";

const COLUMNS: { measure: DistrictMeasure; label: string }[] = [
  { measure: "sponsored", label: "Bills sponsored this session" },
  { measure: "acted_7d", label: OVERLAYS.recent.label },
  { measure: "actions_per_week", label: OVERLAYS.pace.label },
  { measure: "enacted", label: "Enacted" },
  { measure: "enactment_rate", label: OVERLAYS.enacted.label },
  { measure: "median_days", label: OVERLAYS.velocity.label },
  { measure: "unity", label: SCORES.unity.label },
  { measure: "missed_rate", label: SCORES.missed_rate.label },
  { measure: "cosponsor_bipartisan", label: SCORES.cosponsor_bipartisan.label },
  { measure: "polsby_popper", label: OVERLAYS.shape.label },
];

/** A district's own name, without the chamber the page heading already names: "Belknap 01"
 * rather than "New Hampshire State House District Belknap 01" on every row (audit 2026-12-06,
 * finding 27). */
export function districtShortName(name: string): string {
  const at = name.toLowerCase().lastIndexOf(" district ");
  return at >= 0 ? name.slice(at + " district ".length).trim() : name;
}

/**
 * The note under a district map when some sitting members have no mapped district (audit
 * 2026-12-06, finding 3). New Hampshire's House has floterial districts that overlap base
 * districts and are not drawn; every other chamber says plainly that the member has no mapped
 * district.
 */
export function UnplacedMembersNote({
  count,
  total,
  floterial,
}: {
  count: number;
  total: number;
  floterial: boolean;
}) {
  if (count <= 0) return null;
  return (
    <p className="note" data-unplaced-members="">
      {floterial
        ? `${count} of ${total} members sit in floterial districts that overlap multiple base districts and are not shown on this map.`
        : `${count} of ${total} members have no mapped district and are not shown on this map.`}
    </p>
  );
}

export function DistrictTable({ name, districts }: { name: string; districts: DistrictDatum[] }) {
  // Each column's reasons for a blank cell, once each, as visible text under the table.
  const blanks = [
    ...new Map(
      COLUMNS.flatMap((c) =>
        districts.flatMap((d) => {
          const why = d.figures[c.measure] ? null : districtBlank(d, c.measure);
          return why ? [[`${c.label}|${why}`, [c.label, why] as const] as const] : [];
        }),
      ),
    ).values(),
  ];
  return (
    <>
      <div className="box scroll-x">
        <table className="t" data-districts="">
          <caption className="sr-only">{`${name}: members and figures by district`}</caption>
          <thead>
            <tr>
              <th scope="col">District</th>
              <th scope="col">Members</th>
              {COLUMNS.map((c) => (
                <th key={c.measure} scope="col" className="num">
                  {c.label}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {districts.map((d) => (
              <tr key={d.id} id={`district-${d.id}`} data-district={d.id}>
                <td data-label="">{districtShortName(d.name)}</td>
                <td>
                  {d.members.length === 0
                    ? "Vacant"
                    : d.members.map(([id, member, party], i) => (
                        <span key={id}>
                          {i > 0 ? ", " : ""}
                          <PersonName id={id} name={member} party={party} prefetch={false} />
                        </span>
                      ))}
                </td>
                {COLUMNS.map((c) => {
                  const f = d.figures[c.measure];
                  return (
                    <td key={c.measure} className="num">
                      {f ? (
                        <Fig f={districtFigure(f, c.measure)} />
                      ) : (
                        // The reason a district alone has no figure is printed under the
                        // table, and stays on hover (K-182 review, decision 0406).
                        <span className="muted" title={districtBlank(d, c.measure) ?? undefined}>
                          —
                        </span>
                      )}
                    </td>
                  );
                })}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {blanks.length > 0 ? (
        <ul className="note" data-blank-reasons="">
          {blanks.map(([label, reason]) => (
            <li key={`${label}-${reason}`}>
              — under {label}: {reason}
            </li>
          ))}
        </ul>
      ) : null}
    </>
  );
}
