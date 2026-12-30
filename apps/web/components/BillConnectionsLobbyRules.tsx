"use client";

// The bill page connections panel's lobbying and rules (K-943, decision 0844): the organizations
// whose lobbying reports name the bill most, the organizations that signed in on it, and the
// rulemakings that follow from it, each with the record that proves it. Asked for after the page
// has loaded (GET /api/connections?only=lobbying-rules), so a first visit waits on no extra lookup
// (decisions 0831, 0836). A lobbying line shows a position only as a report states it
// (SOURCE_STATES_POSITIONS); sign-ins say pro or con, and only for the organization's own sign-ins.
//
// K-1029 (decision 0900): each group is a table like the site's other lobbying tables, stacked on a
// phone, with its count in the heading's line and one link to every row: the page's own Lobbying or
// Who signed in section when it has one, so nothing is listed twice, else the explorer. While it
// loads, a skeleton holds the space the page says it will take (`expected`), and a bill with none
// takes no space. The answer is kept in the tab's memory, so Back draws it in the first frame.
import Link from "next/link";
import type { ReactNode } from "react";
import { OutLink } from "@/components/OutLink";
import { SkeletonBody } from "@/components/Reveal";
import { SourceLine } from "@/components/SourceLine";
import { ACROSS_LEGISLATURES_ZONE, formatCount } from "@/lib/format";
import { LOBBY_RULES_COPY as COPY, allIn, lobbiedLine, shownOf } from "@/lib/connections/lobby-rules-copy";
import { displayFiler } from "@/lib/filerName";
import { positionWords, type ReportedPosition } from "@/lib/data/lobbyingLabels";
import { useHeld } from "@/lib/useHeld";
import { useRemembered } from "@/lib/tabMemory";
import type { ConnectionEdge, ConnectionsGraph } from "@/lib/data/connections";

const SHOWN = 5;
/** The panel's key in lib/heldHeights.ts. */
const HELD = "bill-lobby-rules";

type Proof = { label: string; href: string };
type OrgRow = { key: string; name: string; href: string; reports: number | null; latest: string; filer: Proof | null; stated: string | null; tone?: string };
type SignRow = { key: string; name: string; href: string; pro: number; con: number; other: number };
type RuleRow = { key: string; label: string; sublabel: string; href: string; proof: Proof | null };
/** `total`: exact without an unbounded count (a stored count, or every row read), else null. */
type Group<T> = { rows: T[]; total: number | null; placeStates?: boolean };
/** Only what the panel draws, so the tab keeps nothing else (no workspace overlay, K-1029). */
export type LobbyRulesView = {
  lobbied: Group<OrgRow>;
  signed: Group<SignRow>;
  rules: Group<RuleRow>;
  notes: string[];
  noteLinks: Proof[];
  asOf: string;
  sources: { adapter: string; asOf: string | null }[];
};

/** How many rows each group will have, from the page's own read; null where it does not know. */
/** `states` and `positions`: the bill's legislature states positions, and the top rows' own, which
 * the skeleton wraps under its shimmer so it is as tall as the panel (K-1098). */
export type LobbyRulesExpected = { lobbied: number; signed: number; rules: number; states?: boolean; positions?: ReportedPosition[][] | null } | null;

export { displayFiler };

/** The view of the graph the panel draws: the top five of each group and each group's exact total. */
export function lobbyRulesView(graph: ConnectionsGraph): LobbyRulesView {
  const byKey = new Map(graph.nodes.map((n) => [n.key, n]));
  // The end of the edge that is not the bill itself.
  const other = (e: ConnectionEdge) => byKey.get(e.to === graph.center?.key ? e.from : e.to) ?? byKey.get(e.from);
  // A group the read capped was counted with no bound (a window count), unless its total is the
  // stored count: then it shows no number (K-1029). A group that fit in the read is exact.
  const total = (edge: ConnectionEdge["kind"], drawn: number): number | null => {
    const m = graph.more?.find((x) => x.edge === edge);
    return !m ? drawn : m.stored ? Math.max(m.total, drawn) : null;
  };
  const of = (kind: ConnectionEdge["kind"]) => graph.edges.filter((e) => e.kind === kind && other(e));
  const proof = (e: ConnectionEdge): Proof | null => (e.proof ? { label: e.proof.label, href: e.proof.href } : null);
  const lobbied = of("lobbied");
  const signed = of("testified");
  const rules = of("rule_bill");
  return {
    lobbied: {
      total: total("lobbied", lobbied.length),
      ...(lobbied.some((e) => e.placeStates) ? { placeStates: true } : {}),
      rows: lobbied.slice(0, SHOWN).map((e) => {
        const n = other(e)!;
        return {
          key: n.key,
          name: n.label,
          href: n.href,
          reports: e.filingCount ?? null,
          latest: e.latest ?? "",
          filer: e.proof ? { label: displayFiler(e.filer ?? e.proof.label), href: e.proof.href } : null,
          stated: e.statedAll ?? e.stated ?? null,
          // Navy or amber only for one stated position: support or oppose (K-1110).
          tone: e.stated && e.position === "pro" ? "pos-support" : e.stated && e.position === "con" ? "pos-oppose" : undefined,
        };
      }),
    },
    signed: {
      total: total("testified", signed.length),
      rows: signed.slice(0, SHOWN).map((e) => {
        const n = other(e)!;
        return { key: n.key, name: n.label, href: n.href, pro: e.counts?.pro ?? 0, con: e.counts?.con ?? 0, other: e.counts?.other ?? 0 };
      }),
    },
    rules: {
      total: total("rule_bill", rules.length),
      rows: rules.slice(0, SHOWN).map((e) => {
        const n = other(e)!;
        return { key: n.key, label: n.label, sublabel: n.sublabel, href: n.href, proof: proof(e) };
      }),
    },
    notes: graph.notes ?? [],
    noteLinks: graph.noteLinks ?? [],
    asOf: graph.asOf,
    sources: graph.sources ?? [],
  };
}

function RecordLink({ proof }: { proof: Proof }) {
  return proof.href.startsWith("/") ? (
    <Link href={proof.href} prefetch={false}>
      {proof.label}
    </Link>
  ) : (
    <OutLink href={proof.href}>{proof.label}</OutLink>
  );
}

/**
 * One line of a cell: long names end in an ellipsis (the whole name in its title), so every row is
 * one line tall at every width and the skeleton can hold the panel's exact height (K-1029).
 */
function One({ title, children }: { title?: string; children: ReactNode }) {
  return (
    <span className="blr-one" title={title}>
      {children}
    </span>
  );
}

/** A name that links, or in the skeleton the same line with nothing to follow. */
function Named({ href, name, ghost }: { href: string; name: string; ghost?: boolean }) {
  return (
    <One title={ghost ? undefined : name}>
      {ghost ? "\u00a0" : (
        <Link href={href} prefetch={false}>
          {name}
        </Link>
      )}
    </One>
  );
}

function GroupHead({ id, title, shown, total, all }: { id: string; title: string; shown: number; total: number | null; all: { href: string; label: string } | null }) {
  return (
    <div className="blr-head">
      <h3 id={id}>{title}</h3>
      {total === null ? null : <span className="note blr-count">{shownOf(shown, total)}</span>}
      {all && (total === null || total > shown) ? (
        all.href === "" ? (
          // The skeleton's: the same words, nothing to follow.
          <span className="blr-all">{all.label}</span>
        ) : all.href.startsWith("#") ? (
          <a className="blr-all" href={all.href}>
            {all.label}
          </a>
        ) : (
          <Link className="blr-all" href={all.href} prefetch={false}>
            {all.label}
          </Link>
        )
      ) : null}
    </div>
  );
}

/**
 * The organization's own position, from its people's counts: navy or amber only when every one of
 * them took that side; Both when some supported and some opposed; Mixed when one side and the rest
 * took no position; Other when none took a side.
 */
export function signedPosition(r: Pick<SignRow, "pro" | "con" | "other">): { label: string; className?: string } {
  if (r.pro && r.con) return { label: "Both" };
  if (r.pro) return r.other ? { label: "Mixed" } : { label: "Support", className: "pos-support" };
  if (r.con) return r.other ? { label: "Mixed" } : { label: "Oppose", className: "pos-oppose" };
  return { label: "Other" };
}

export function Lobbied({ group, all, ghost }: { group: Group<OrgRow>; all: { href: string; label: string }; ghost?: boolean }) {
  const stated = group.rows.some((r) => r.stated);
  return (
    <div className="blr-group" data-blr="lobbied">
      <GroupHead id="blr-lobbied" title={COPY.lobbiedTitle} shown={group.rows.length} total={group.total} all={all} />
      <div className="scroll-x">
        <table className="t blr-table stack" aria-labelledby="blr-lobbied">
          <thead>
            <tr>
              <th scope="col">Organization</th>
              {stated ? <th scope="col" className="blr-pos">Position</th> : null}
              <th scope="col" className="num blr-num">Reports</th>
              <th scope="col" className="blr-latest">Latest</th>
              <th scope="col" className="blr-filer">Filed by</th>
            </tr>
          </thead>
          <tbody>
            {group.rows.map((r) => (
              <tr key={r.key}>
                <td>
                  <Named href={r.href} name={r.name} ghost={ghost} />
                </td>
                {stated ? (
                  <td data-label="Position">
                    <One title={r.stated ?? undefined}>
                      {/* As the Lobbying section below writes it: a capital, and bold whichever position it is. */}
                      {r.stated ? <b className={r.tone}>{r.stated[0]!.toUpperCase() + r.stated.slice(1)}</b> : "Not stated"}
                    </One>
                  </td>
                ) : null}
                <td data-label="Reports" className="num">
                  <One>{r.reports === null ? "\u00a0" : formatCount(r.reports)}</One>
                </td>
                <td data-label="Latest">
                  <One>{r.latest || "\u00a0"}</One>
                </td>
                <td data-label="Filed by">
                  <One title={r.filer?.label}>{r.filer && !ghost ? <RecordLink proof={r.filer} /> : "\u00a0"}</One>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <p className="note blr-line">{lobbiedLine(stated, group.placeStates === true)}</p>
    </div>
  );
}

function Signed({ group, all, ghost }: { group: Group<SignRow>; all: { href: string; label: string }; ghost?: boolean }) {
  return (
    <div className="blr-group" data-blr="signed">
      <GroupHead id="blr-signed" title={COPY.signedTitle} shown={group.rows.length} total={group.total} all={all} />
      <div className="scroll-x">
        <table className="t blr-table stack" aria-labelledby="blr-signed">
          <thead>
            <tr>
              <th scope="col">Organization</th>
              <th scope="col" className="blr-pos">Position</th>
              <th scope="col" className="num blr-num">Support</th>
              <th scope="col" className="num blr-num">Oppose</th>
              <th scope="col" className="num blr-num">Other</th>
            </tr>
          </thead>
          <tbody>
            {group.rows.map((r) => {
              const p = signedPosition(r);
              return (
                <tr key={r.key}>
                  <td>
                    <Named href={r.href} name={r.name} ghost={ghost} />
                  </td>
                  <td data-label="Position">
                    <One>
                      <span className={p.className}>{p.label}</span>
                    </One>
                  </td>
                  <td data-label="Support" className="num">
                    <One>{formatCount(r.pro)}</One>
                  </td>
                  <td data-label="Oppose" className="num">
                    <One>{formatCount(r.con)}</One>
                  </td>
                  <td data-label="Other" className="num">
                    <One>{formatCount(r.other)}</One>
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
      <p className="note blr-line">{COPY.signedPeople}</p>
    </div>
  );
}

function Rules({ group, all, ghost }: { group: Group<RuleRow>; all: { href: string; label: string }; ghost?: boolean }) {
  return (
    <div className="blr-group" data-blr="rules">
      <GroupHead id="blr-rules" title={COPY.rulesTitle} shown={group.rows.length} total={group.total} all={all} />
      <ul className="blr-list">
        {group.rows.map((r) => (
          <li key={r.key}>
            <One title={ghost ? undefined : `${r.label} ${r.sublabel}`}>
              {ghost ? "\u00a0" : (
                <Link href={r.href} prefetch={false}>
                  {r.label}
                </Link>
              )}
              <span className="note"> {r.sublabel}</span>
            </One>
            {r.proof ? (
              <span className="note blr-record blr-one">
                Record: {ghost ? "\u00a0" : <RecordLink proof={r.proof} />}
              </span>
            ) : null}
          </li>
        ))}
      </ul>
    </div>
  );
}

/** Placeholder rows for the skeleton: one line each, like the real ones. */
const ghostRows = <T,>(n: number, row: (i: number) => T): T[] => Array.from({ length: Math.min(n, SHOWN) }, (_, i) => row(i));
/** A stand-in time for the skeleton's as-of line, which is drawn but not seen; fixed, so it hydrates. */
const GHOST_AS_OF = "2026-12-23T18:57:00.000Z";

/**
 * Held space while the panel loads: the panel itself, drawn from the counts the page read, with
 * placeholder rows and its words hidden under the shimmer. Every row is one line and every line the
 * panel draws is here, so the rows replace it at its own height (K-1029). Sign-in and rule counts
 * stop at 7: enough to know whether "5 of 6" or only the link shows, as the panel's read (six) does.
 */
function Skeleton({ expected, lobbyingOnPage, signedOnPage }: { expected: NonNullable<LobbyRulesExpected>; lobbyingOnPage: boolean; signedOnPage: boolean }) {
  const exact = (n: number) => (n <= 6 ? n : null);
  return (
    <SkeletonBody className="blr-sk">
      {expected.lobbied > 0 ? (
        <Lobbied
          ghost
          group={{
            total: expected.lobbied,
            placeStates: expected.states,
            rows: ghostRows(expected.lobbied, (i) => ({ key: `g${i}`, name: "", href: "", reports: null, latest: "", filer: null, stated: positionWords(expected.positions?.[i] ?? []) || null })),
          }}
          all={{ href: "", label: allIn(expected.lobbied, lobbyingOnPage ? "lobbying" : "explorer") }}
        />
      ) : null}
      {expected.signed > 0 ? (
        <Signed
          ghost
          group={{ total: exact(expected.signed), rows: ghostRows(expected.signed, (i) => ({ key: `g${i}`, name: "", href: "", pro: 0, con: 0, other: 0 })) }}
          all={{ href: "", label: allIn(exact(expected.signed), signedOnPage ? "signed" : "explorer") }}
        />
      ) : null}
      {expected.rules > 0 ? (
        <Rules
          ghost
          group={{
            total: exact(expected.rules),
            rows: ghostRows(expected.rules, (i) => ({ key: `g${i}`, label: "", sublabel: "", href: "", proof: { label: "", href: "" } })),
          }}
          all={{ href: "", label: allIn(exact(expected.rules), "rules") }}
        />
      ) : null}
      <p className="note blr-line">{COPY.explorer}</p>
      <SourceLine sources={[{ adapter: "kestrel-connections", asOf: GHOST_AS_OF }]} timeZone={ACROSS_LEGISLATURES_ZONE} />
    </SkeletonBody>
  );
}

/**
 * `standalone`: the bill has no related bills, so this draws the Connections section itself, and
 * only once it has rows (or, while loading, when `expected` says rows will come).
 * `lobbyingOnPage` and `signedOnPage`: the bill page has its own Lobbying or Who signed in section,
 * which the group's link opens instead of the explorer.
 */
export function BillConnectionsLobbyRules({
  billId,
  standalone = false,
  expected = null,
  lobbyingOnPage = false,
  signedOnPage = false,
}: {
  billId: string;
  standalone?: boolean;
  expected?: LobbyRulesExpected;
  lobbyingOnPage?: boolean;
  signedOnPage?: boolean;
}) {
  const url = `/api/connections?kind=bill&id=${encodeURIComponent(billId)}&only=lobbying-rules`;
  const { value: view, loading, failed } = useRemembered<LobbyRulesView | null>(url, (signal) =>
    fetch(url, { signal })
      .then((r) => (r.ok ? (r.json() as Promise<{ graph?: ConnectionsGraph }>) : Promise.reject(new Error(String(r.status)))))
      .then((body) => (body.graph ? lobbyRulesView(body.graph) : null)),
  );
  const explorer = `/connections?kind=bill&id=${billId}`;
  const waiting = !view && loading && expected && expected.lobbied + expected.signed + expected.rules > 0;
  // A Back that reloads the page holds the panel's old height until it is drawn (lib/heldHeights.ts).
  const held = useHeld(HELD, view !== undefined || failed || !loading);
  const shown = view && view.lobbied.rows.length + view.signed.rows.length + view.rules.rows.length > 0 ? view : null;
  let inner: ReactNode = null;
  if (waiting) {
    inner = <Skeleton expected={expected} lobbyingOnPage={lobbyingOnPage} signedOnPage={signedOnPage} />;
  } else if (shown) {
    inner = (
      <>
        {shown.lobbied.rows.length ? (
          <Lobbied
            group={shown.lobbied}
            all={{ href: lobbyingOnPage ? "#lobbying" : explorer, label: allIn(shown.lobbied.total, lobbyingOnPage ? "lobbying" : "explorer") }}
          />
        ) : null}
        {shown.signed.rows.length ? (
          <Signed
            group={shown.signed}
            all={{ href: signedOnPage ? "#who-signed-in" : explorer, label: allIn(shown.signed.total, signedOnPage ? "signed" : "explorer") }}
          />
        ) : null}
        {/* The explorer draws six rulemakings at most; the page's Rules section lists every one. */}
        {shown.rules.rows.length ? <Rules group={shown.rules} all={{ href: "#rules", label: allIn(shown.rules.total, "rules") }} /> : null}
        {shown.notes.map((n) => (
          <p key={n} className="note blr-line" data-bill-lobby-limit>
            {n}
          </p>
        ))}
        {shown.noteLinks.length ? (
          <p className="note blr-line">
            {shown.noteLinks.map((l, i) => (
              <span key={l.href}>
                {i ? " " : null}
                <Link href={l.href} prefetch={false}>
                  {l.label}
                </Link>
                .
              </span>
            ))}
          </p>
        ) : null}
        <p className="note blr-line">
          <Link href={explorer} prefetch={false}>
            {COPY.explorer}
          </Link>
        </p>
        <SourceLine sources={[{ adapter: "kestrel-connections", asOf: shown.asOf }, ...shown.sources]} timeZone={ACROSS_LEGISLATURES_ZONE} />
      </>
    );
  }
  // One box for the skeleton and the rows, so the rows take the skeleton's place in the same parent
  // and the shared reveal cross-fades them (lib/reveal.ts).
  const body = inner ? (
    <div className="blr" data-bill-lobby-rules={shown ? "" : undefined} ref={held} data-held={HELD}>
      {inner}
    </div>
  ) : null;
  // Nothing to show takes no space: an empty place, there only to be held on a reloaded Back.
  // Nothing to show adds no box: a bill the page's counts say has rows draws the skeleton above, which
  // is what a Back that reloads the page holds.
  if (!body) return null;
  if (!standalone) return body;
  return (
    <section className="section" id="connections" aria-labelledby="connections-h">
      <div className="section-head">
        <h2 id="connections-h">Connections</h2>
      </div>
      {body}
    </section>
  );
}
