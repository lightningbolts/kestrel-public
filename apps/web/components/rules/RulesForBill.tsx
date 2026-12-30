"use client";
// The Rules section on a public bill page (K-941, decision 0842). The page reads nothing for rules
// on its first visit: this component fetches the bill's rulemakings after the page mounts, so the
// bill page keeps its three lookups (decision 0836). It shows only when a rulemaking is found.
import Link from "next/link";
import { formatDate } from "@/lib/format";
import { SkeletonBody } from "@/components/Reveal";
import { useHeld } from "@/lib/useHeld";
import { useRemembered } from "@/lib/tabMemory";
import { kindInfo, kindShowsCode, naturalAgencyName } from "@/lib/data/rulesKinds";

type Row = {
  id: string;
  documentNumber: string;
  kind: string;
  agencyId: string | null;
  agencyName: string | null;
  title: string | null;
  summary: string | null;
  action: string | null;
  filedOn: string | null;
  publishedOn: string | null;
  commentsCloseOn: string | null;
  commentsOperative: boolean;
  effectiveOn: string | null;
  jurisdictionAbbr: string;
  rulemakingKey: string | null;
};

type Payload = { rows: Row[]; total?: number; source: string; timeZone: string };

function RowKind({ kind, abbr, action }: { kind: string; abbr: string; action: string | null }) {
  const info = kindInfo(kind, abbr, action);
  const showCode = kindShowsCode(kind, abbr, action);
  return (
    <span className="rules-kind">
      {showCode ? (
        <>
          <b>{info.code}</b> <span className="rules-kind-name">{info.label}</span>
        </>
      ) : (
        <b>{info.label}</b>
      )}
    </span>
  );
}

/**
 * `expected`: how many rulemakings the bill page read say follow from the bill (up to 7). Where it
 * says some, the section's place is held by a skeleton while it loads, so a Back that reloads the
 * page can hold its old height; where it says none, or does not say, nothing is drawn (K-1029).
 */
export function RulesForBill({ billId, className = "section", expected = 0 }: { billId: string; className?: string; expected?: number }) {
  // Kept in the tab's memory, so Back draws the section in its first frame (K-1029, decision 0900).
  const url = `/rules/api/bill/${billId}`;
  const { value, failed: lost, loading } = useRemembered<Payload>(url, (signal) =>
    fetch(url, { signal }).then((r) => (r.ok ? (r.json() as Promise<Payload>) : Promise.reject(new Error("rules read failed")))),
  );
  const data = value ?? null;
  const failed = lost && !data;
  // A Back that reloads the page holds the section's old height until it is drawn (K-1029).
  const held = useHeld("bill-rules", !loading || data !== null);
  // Most bills have no linked rulemaking, so nothing shows while the read runs or when it finds none:
  // a heading that came and went would move the page.
  if (failed) {
    return (
      <section className={className} id="rules" aria-labelledby="rules-h" data-rules-bill={billId} data-rules-state="failed" data-held="bill-rules" ref={held}>
        <div className="section-head">
          <h2 id="rules-h">Rules</h2>
        </div>
        <p className="empty">
          Rulemakings could not be loaded. <Link href="/rules" prefetch={false}>See agency rules</Link>.
        </p>
      </section>
    );
  }
  if (!data && loading && expected > 0) {
    return (
      <section className={className} id="rules" aria-labelledby="rules-h" data-rules-bill={billId} data-rules-state="loading" data-held="bill-rules" ref={held}>
        <div className="section-head">
          <h2 id="rules-h">Rules</h2>
        </div>
        <SkeletonBody className="rules-sk">
          {Array.from({ length: Math.min(expected, 5) }, (_, i) => (
            <span key={i} className="sk sk-text sk-line" style={{ ["--w" as string]: `${70 - (i % 3) * 12}%` }} />
          ))}
        </SkeletonBody>
      </section>
    );
  }
  if (!data || data.rows.length === 0) return null;
  return (
    <section className={className} id="rules" aria-labelledby="rules-h" data-rules-bill={billId} data-rules-state="loaded" data-held="bill-rules" ref={held}>
      <div className="section-head">
        <h2 id="rules-h">Rules</h2>
        {data.source ? <p className="source">{data.source}.</p> : null}
      </div>
      <ul className="plain-list rules-bill-list">
        {data.rows.map((r) => (
          <li key={r.id}>
            <div>
              <Link href={`/rules/filings/${r.id}`} prefetch={false}>
                <b>{r.documentNumber}</b>
              </Link>{" "}
              <RowKind kind={r.kind} abbr={r.jurisdictionAbbr} action={r.action} />
              {r.rulemakingKey ? <span className="note"> Rulemaking {r.rulemakingKey}</span> : null}
            </div>
            <div>
              <Link href={`/rules/filings/${r.id}`} prefetch={false}>
                {r.title ?? "Rule filing"}
              </Link>
            </div>
            <div className="note">
              {r.agencyId && r.agencyName ? (
                <>
                  <Link href={`/rules/agencies/${r.agencyId}`} prefetch={false}>{naturalAgencyName(r.agencyName)}</Link>,{" "}
                </>
              ) : null}
              {r.filedOn ? `filed ${formatDate(r.filedOn)}` : "filed date not stated"}
              {r.commentsOperative && r.commentsCloseOn ? `, comments close ${formatDate(r.commentsCloseOn)}` : ""}
              {r.effectiveOn ? `, effective ${formatDate(r.effectiveOn)}` : ""}
            </div>
          </li>
        ))}
      </ul>
      {typeof data.total === "number" && data.total > data.rows.length ? (
        <p className="note rules-cut">
          Showing the first {data.rows.length} of {data.total} filings.{" "}
          <Link
            href={`/rules?state=${encodeURIComponent(data.rows[0]?.jurisdictionAbbr ?? "")}&bill=${encodeURIComponent(billId)}#new-filings`}
            prefetch={false}
          >
            Show all {data.total}
          </Link>
        </p>
      ) : null}
    </section>
  );
}
