// Bill connections panel (K-576, decision 0612): shows companions, earlier-session bills,
// replacements, and text-similar bills as either an interactive radial graph or a grouped list.
// Renders nothing when the bill has no links. With scripts off, the List renders.
import { overlapLabel } from "@/lib/overlap";
import Link from "next/link";
import type { BillGraphData, BillGraphEdge, BillGraphNode } from "@/lib/data/billGraph";
import type { BillGraphOverlay } from "@/lib/data/billGraphOverlay";
import {
  BILL_LINKS_LABELS,
  BILL_LINKS_VIEWS,
  billLinksHref,
  billLinksMineHref,
  type BillLinksView,
} from "@/lib/bills/graphView";
import { Segmented } from "./Segmented";
import { SourceLine } from "./SourceLine";
import { BillGraph } from "./BillGraph";
import { BillConnectionsLobbyRules, type LobbyRulesExpected } from "./BillConnectionsLobbyRules";

type ConnectionItem = {
  node: BillGraphNode;
  edge: BillGraphEdge;
};

function itemsForCenter(graph: BillGraphData): ConnectionItem[] {
  const byId = new Map(graph.nodes.map((n) => [n.id, n]));
  const out: ConnectionItem[] = [];
  for (const edge of graph.edges) {
    if (edge.from !== graph.centerId && edge.to !== graph.centerId) continue;
    const otherId = edge.from === graph.centerId ? edge.to : edge.from;
    const node = byId.get(otherId);
    if (node) out.push({ node, edge });
  }
  return out;
}

function ConnectionGroup({
  title,
  items,
  showState,
  centerTitle,
}: {
  title: string;
  items: ConnectionItem[];
  showState: boolean;
  centerTitle: string;
}) {
  if (items.length === 0) return null;
  return (
    <div className="bill-conn-group">
      <h3>{title}</h3>
      <ul className="bill-conn-list">
        {items.map(({ node, edge }, idx) => (
          <li key={`${node.id}-${edge.kind}-${idx}`}>
            <Link className="bill-no" href={node.path}>
              {showState ? `${node.abbr.toUpperCase()} ` : ""}
              {node.identifier}
            </Link>
            <span className="note">
              , {node.sessionName}
              {edge.similarity != null ? `, ${overlapLabel(edge.similarity, centerTitle, node.title)}` : ""}
              {edge.policyMatch ? `, ${edge.policyMatch.label}` : ""}
            </span>
            <span className="block">{node.title}</span>
          </li>
        ))}
      </ul>
    </div>
  );
}

/** The List view (and no-script fallback): plain headings with identifier, session, title, and percent. */
export function BillConnectionsList({ graph }: { graph: BillGraphData }) {
  const items = itemsForCenter(graph);
  const prior = items.filter((i) => i.edge.kind === "prior_session");
  const companions = items.filter((i) => i.edge.kind === "companion");
  const replaces = items.filter((i) => i.edge.kind === "replaces");
  const policy = items.filter((i) => i.edge.kind === "policy");
  const similarState = items.filter((i) => i.edge.kind === "similar_state");
  const similarOther = items.filter((i) => i.edge.kind === "similar_other_state");
  const centerTitle = graph.nodes.find((n) => n.id === graph.centerId)?.title ?? "";

  return (
    <div className="bill-conn-groups" data-bill-connections-list>
      <ConnectionGroup title="Same bill in earlier sessions" items={prior} showState={false} centerTitle={centerTitle} />
      <ConnectionGroup title="Companion bills" items={companions} showState={false} centerTitle={centerTitle} />
      <ConnectionGroup title="Replaces or replaced by" items={replaces} showState={false} centerTitle={centerTitle} />
      <ConnectionGroup title="Similar bills in this state" items={similarState} showState={false} centerTitle={centerTitle} />
      <ConnectionGroup title="Similar bills in other states" items={similarOther} showState centerTitle={centerTitle} />
      <ConnectionGroup title="Same subject" items={policy} showState centerTitle={centerTitle} />
    </div>
  );
}

export function BillConnections({
  graph,
  billPath,
  view,
  mine,
  workspace,
  overlay,
  billSource,
  fallbackRead,
  timeZone,
  expected = null,
  lobbyingOnPage = false,
  signedOnPage = false,
}: {
  graph: BillGraphData | null;
  billPath: string;
  view: BillLinksView;
  mine: boolean;
  workspace: { slug: string; name: string } | null;
  overlay: BillGraphOverlay | null;
  billSource: { adapter: string | null; asOf: Date | null };
  fallbackRead?: { adapter: string; asOf: Date | null } | null;
  timeZone?: string;
  /** For the lobbying and rules panel (K-1029): what it will hold, and the page's own sections. */
  expected?: LobbyRulesExpected;
  lobbyingOnPage?: boolean;
  signedOnPage?: boolean;
}) {
  if (!graph) return null;
  // Only what the page set, so a bill page that says nothing keeps the panel's defaults.
  const panel = {
    ...(expected ? { expected } : {}),
    ...(lobbyingOnPage ? { lobbyingOnPage } : {}),
    ...(signedOnPage ? { signedOnPage } : {}),
  };
  // No related bills: the section appears only if lobbying, sign-ins, or rules name the bill (K-943).
  if (graph.edges.length === 0) return <BillConnectionsLobbyRules billId={graph.centerId} standalone {...panel} />;

  const sources: { adapter: string | null; asOf: Date | null }[] = [];
  if (graph.hasRelations) sources.push(billSource);
  if (graph.hasRelated && graph.relatedAt) {
    sources.push({ adapter: "related-bills", asOf: new Date(graph.relatedAt) });
  }

  for (const { policyMatch } of graph.edges) {
    if (policyMatch) sources.push({ adapter: "policy-direction", asOf: new Date(policyMatch.asOf) });
  }

  if (graph.policyAt) sources.push({ adapter: "policy-matches", asOf: new Date(graph.policyAt) });

  const listEl = <BillConnectionsList graph={graph} />;

  return (
    <section className="section" id="connections" aria-labelledby="connections-h">
      <div className="section-head">
        <h2 id="connections-h">Connections</h2>
        <SourceLine sources={sources} fallback={fallbackRead} timeZone={timeZone} />
      </div>

      <div className="bill-conn-controls">
        <Segmented
          label="Connections view"
          current={view}
          options={BILL_LINKS_VIEWS.map((value) => ({
            value,
            label: BILL_LINKS_LABELS[value],
            href: billLinksHref(billPath, value, mine),
          }))}
        />
        {workspace ? (
          <Link
            href={billLinksMineHref(billPath, view, mine)}
            className={mine ? "law-mine on" : "law-mine"}
            role="button"
            aria-pressed={mine}
            data-hold-nav=""
          >
            <span className="law-mine-label">{mine ? "Showing my positions" : "My positions"}</span>
            <span className="law-mine-ws">{workspace.name}</span>
          </Link>
        ) : null}
        <Link className="btn small" href={`/connections?kind=bill&id=${graph.centerId}`}>
          Explore full web
        </Link>
      </div>

      {/* No box: the section's heading and rule already frame it (K-603, full-pass F11). */}
      <div className="bill-conn-body">
        {view === "list" ? (
          listEl
        ) : (
          <BillGraph
            initial={graph}
            overlay={mine ? overlay : null}
            listHref={billLinksHref(billPath, "list", mine)}
            fallback={listEl}
          />
        )}
      </div>
      {/* Top lobbying organizations, sign-ins, and rules, asked for after the page loads (K-943). */}
      <BillConnectionsLobbyRules billId={graph.centerId} {...panel} />
    </section>
  );
}
