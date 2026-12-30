"use client";
// Universal Connections Web & Tree Explorer (K-884, rebuilt on the shared web engine in K-889,
// decision 0790): the same force simulation, camera, drag-to-pin, pan, zoom, and double-click
// navigation as the statutes web and the bill graph, over bills, legislators, committees, and
// statutes. Web (Retina Canvas force layout), Tree (radial hierarchy), and Table (ruled fallback)
// stay, plus the edge-type filters and the two-entity shortest-path finder, whose path is
// highlighted in the web. K-943 (decision 0844) adds organizations, lobbyists or firms, rules, and
// agencies, each in its own shape, with every line's proof linked in the side panel and the table.
// K-958 (decision 0860) adds votes and puts the graph first: the pickers, one row of questions, and
// the view switch sit above it; its key, sources, and single-kind filters sit under it.
import { ACROSS_LEGISLATURES_ZONE } from "@/lib/format";
import { lobbyLineNote } from "@/lib/connections/lobby-rules-copy";
import Link from "next/link";
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState, type KeyboardEvent as ReactKeyboardEvent, type MouseEvent as ReactMouseEvent, type PointerEvent as ReactPointerEvent } from "react";
import { holdAt, releasePager } from "@/lib/pagerHold";
import type {
  ConnectionEdge,
  ConnectionEdgeKind,
  ConnectionNode,
  ConnectionPathStep,
  ConnectionsGraph,
  EntityKind,
  Scope,
} from "@/lib/data/connections";
import { neighbors, type Picked } from "@/lib/connections/search";
import {
  CONNECTION_NODE_CAP,
  GRAPH_CENTER,
  buildConnectionsSim,
  connectionPathEdges,
  filterConnectionsGraph,
  firstView,
  mapPart,
  combineConnectionsGraphs,
  moreNote,
  omittedByKindText,
  radialConnectionsLayout,
  type OmittedByKind,
} from "@/lib/connections/graphView";
import {
  drawConnectionFrame,
  hitTestConnection,
  readConnectionTheme,
  connectionEdgeSwatch,
  connectionNodeShape,
  nodeShapeSvgPath,
  type ConnectionTheme,
} from "@/lib/connections/connectionCanvas";
import { EVERYTHING, answerable, openingQuestion, questionHref, questionKinds } from "@/lib/connections/questions";
import { CONNECTIONS_COPY } from "@/lib/connections/copy";
import type { ViewMode } from "@/lib/connections/view";
import { GlideGroup } from "./GlideGroup";
import { OutLink } from "./OutLink";
import { KIND_LABELS, RecordPicker } from "./RecordPicker";
import {
  compileLinks,
  coolAlpha,
  fitView,
  seedNear,
  simTickCompiled,
  toWorld,
  zoomAt,
  type CompiledLink,
  type SimNode,
  type View,
} from "@/lib/statutes/webSim";
import { GraphControls } from "@/lib/graph/GraphControls";
import { organizeLayout } from "@/lib/graph/organize";
import { SourceLine } from "./SourceLine";
import { SegThumb } from "./SegThumb";
import { sourcePhrase } from "@/lib/sources";
import { useSoftNav } from "@/lib/softNav";

/** A node's kind in words; a rule says whether it is a rulemaking or one code section. */
function nodeKindLabel(node: Pick<ConnectionNode, "kind" | "ruleType">): string {
  if (node.kind === "rule") return node.ruleType === "section" ? "Code section" : "Rulemaking";
  return KIND_LABELS[node.kind];
}

const EDGE_KIND_LABELS: Record<ConnectionEdgeKind, string> = {
  similar: "Similar bills",
  policy_same: "Same policy direction",
  policy_opposing: "Opposing policy direction",
  companion: "Companion bills",
  statute: "Statutes",
  sponsor: "Sponsors",
  cosponsor_overlap: "Co-sponsor overlap",
  committee_member: "Committee membership",
  lobbied: "Lobbied on",
  testified: "Signed in at a hearing",
  lobbyist_for: "Lobbyist or firm for",
  lobbyist_bill: "Named on a lobbying report",
  agency_lobbied: "Federal agency lobbied",
  agency_rule: "Agency rulemaking",
  rule_statute: "Statute a rule rests on",
  rule_bill: "Rule from a bill",
  rule_section: "Code section changed",
  section_statute: "Statute a code section rests on",
  votes_with: "Votes together",
  vote_break: "Broke with party",
  voted: "Own vote",
};

/**
 * The connection-type chips. The first five always show (K-892); a K-943 group shows only when the
 * loaded map holds one of its lines, so a legislator's map keeps its five chips.
 */
const EDGE_GROUPS: { id: string; label: string; kinds: ConnectionEdgeKind[]; swatchKind: ConnectionEdgeKind; optional?: true }[] = [
  { id: "similar", label: "Similar bills", kinds: ["similar", "companion"], swatchKind: "similar" },
  { id: "policy", label: "Policy direction", kinds: ["policy_same", "policy_opposing"], swatchKind: "policy_same" },
  { id: "statute", label: "Statutes", kinds: ["statute"], swatchKind: "statute" },
  { id: "sponsor", label: "Sponsors & overlap", kinds: ["sponsor", "cosponsor_overlap"], swatchKind: "cosponsor_overlap" },
  { id: "committee", label: "Committees", kinds: ["committee_member"], swatchKind: "committee_member" },
  { id: "lobbying", label: "Lobbying", kinds: ["lobbied", "lobbyist_for", "lobbyist_bill", "agency_lobbied"], swatchKind: "lobbied", optional: true },
  { id: "testimony", label: "Testimony", kinds: ["testified"], swatchKind: "testified", optional: true },
  { id: "rules", label: "Rules", kinds: ["agency_rule", "rule_statute", "rule_bill", "rule_section", "section_statute"], swatchKind: "rule_bill", optional: true },
  { id: "votes", label: "Votes", kinds: ["votes_with", "vote_break", "voted"], swatchKind: "votes_with", optional: true },
];

/** The K-943 kinds in the legend, each with its shape (and a code section hollow). */
const ALL_KINDS: ReadonlySet<ConnectionEdgeKind> = new Set(EDGE_GROUPS.flatMap((g) => g.kinds));

/** "2 Rulemakings": how many records of each kind a set holds, for what the view leaves out. */
function countKinds(nodes: readonly ConnectionNode[]): string {
  const counts = new Map<string, number>();
  for (const n of nodes) counts.set(nodeKindLabel(n), (counts.get(nodeKindLabel(n)) ?? 0) + 1);
  const many = (label: string) =>
    label === "Agency" ? "Agencies" : label === "Lobbyist or firm" ? "Lobbyists or firms" : `${label}s`;
  return [...counts].map(([label, n]) => `${n} ${n === 1 ? label : many(label)}`).join(", ");
}

const NEW_KIND_LEGEND: { label: string; kind: EntityKind; ruleType?: "rulemaking" | "section"; color: string; hollow?: true }[] = [
  { label: "Organization", kind: "organization", color: "var(--ink-2)" },
  { label: "Lobbyist or firm", kind: "lobbyist", color: "var(--muted)" },
  { label: "Rulemaking", kind: "rule", ruleType: "rulemaking", color: "var(--s3)" },
  { label: "Code section", kind: "rule", ruleType: "section", color: "var(--s3)", hollow: true },
  { label: "Agency", kind: "agency", color: "var(--ink-2)" },
];

/** One link kind's stroke and dash as the canvas draws it. */
function EdgeSwatch({ kind, className }: { kind: ConnectionEdgeKind; className: string }) {
  const swatch = connectionEdgeSwatch(kind);
  return (
    <svg className={className} width="20" height="8" viewBox="0 0 20 8" aria-hidden="true">
      <line x1="1" y1="4" x2="19" y2="4" strokeWidth="2" strokeLinecap="round" style={{ stroke: swatch.color, strokeDasharray: swatch.dash }} />
    </svg>
  );
}

/**
 * A line's proof: a page here opens in place, a filing elsewhere opens as an outside link. It ends the
 * sentence before it with a full stop, so it stands in the same element as that sentence; `alone` is
 * for a proof with no sentence before it.
 */
function ProofLink({ proof, alone }: { proof: ConnectionEdge["proof"]; alone?: boolean }) {
  if (!proof) return null;
  return (
    <span className="conn-proof">
      {alone ? " " : ". "}Record:{" "}
      {proof.href.startsWith("/") ? (
        <Link href={proof.href} prefetch={false}>{proof.label}</Link>
      ) : (
        <OutLink href={proof.href}>{proof.label}</OutLink>
      )}
    </span>
  );
}

/** Every vote where a member broke with their party, each linked to its roll call (K-1031). */
function VoteList({ votes }: { votes: ConnectionEdge["votes"] }) {
  if (!votes?.length) return null;
  return (
    <ul className="conn-vote-list">
      {votes.map((v) => (
        <li key={v.href}>
          <Link href={v.href} prefetch={false}>{v.label}</Link>
        </li>
      ))}
    </ul>
  );
}

/** The votes behind a "Broke with party" line, one a row: its heading already says what they are. */
function breakVotes(edge: ConnectionEdge): { label: string; href?: string }[] {
  if (edge.votes?.length) return edge.votes;
  const on = edge.detail?.split("; ")[0];
  return [{ label: `${edge.label.replace(/^Broke with party: /, "")}${on ? `, ${on}` : ""}`, href: edge.proof?.href }];
}

const KIND_ORDER: ConnectionEdgeKind[] = [
  "similar",
  "policy_same",
  "policy_opposing",
  "companion",
  "statute",
  "sponsor",
  "cosponsor_overlap",
  "committee_member",
  "lobbied",
  "testified",
  "lobbyist_for",
  "lobbyist_bill",
  "agency_lobbied",
  "agency_rule",
  "rule_statute",
  "rule_bill",
  "rule_section",
  "section_statute",
  "votes_with",
  "vote_break",
  "voted",
];

const SOURCE_ADAPTER = "kestrel-connections";
const TABLE_PAGE_SIZE = 10;
/** How many records the web draws around the center at first, on a wide and on a narrow canvas. */
export const FIRST_VIEW = { wide: 16, narrow: 6 } as const;
const NARROW_CANVAS = 480;
const PHONE = "(max-width: 640px)";

/** A compact "as of … from …" line for the inspector, path, and table panels (design spec §8). */
function PanelSource({ asOf }: { asOf: string }) {
  return <p className="source">{sourcePhrase(SOURCE_ADAPTER, asOf)}.</p>;
}

/**
 * A small side-panel toggle (Expand/Collapse, Pin/Unpin) that renders both labels in one grid cell,
 * so the wider label reserves the width and toggling never moves the row (design spec "Stable layout").
 */
function SideToggle({ on, off, active, onClick }: { on: string; off: string; active: boolean; onClick: () => void }) {
  return (
    <button type="button" className="btn small conn-toggle" onClick={onClick}>
      <span className="conn-toggle-item" data-visible={active ? "" : undefined} aria-hidden={!active}>
        {on}
      </span>
      <span className="conn-toggle-item" data-visible={active ? undefined : ""} aria-hidden={active}>
        {off}
      </span>
    </button>
  );
}

/**
 * The side-panel actions in their one fixed order for every node kind (K-892, decision 0795):
 * Open page, Center here, Expand/Collapse, Pin/Unpin. An action that does not apply is omitted
 * (never disabled-and-shown), and the order never changes.
 */
export function panelActionOrder(opts: {
  isCenter: boolean;
  pinned: boolean;
  expanded: boolean;
  loading: boolean;
}): ("open" | "center" | "expand" | "collapse" | "pin" | "unpin")[] {
  const actions: ("open" | "center" | "expand" | "collapse" | "pin" | "unpin")[] = ["open"];
  if (!opts.isCenter) actions.push("center");
  if (!opts.isCenter && (opts.expanded || !opts.loading)) actions.push(opts.expanded ? "collapse" : "expand");
  actions.push(opts.pinned ? "unpin" : "pin");
  return actions;
}

/** The selected node's side panel: label, kind, link, its edges grouped by kind, and its source. */
function NodeInspector({
  node,
  edges,
  nodeByKey,
  isCenter,
  pinned,
  expanded,
  loading,
  asOf,
  onCenter,
  onExpand,
  onCollapse,
  onPin,
  onUnpin,
}: {
  node: ConnectionNode;
  edges: ConnectionEdge[];
  nodeByKey: Map<string, ConnectionNode>;
  isCenter: boolean;
  pinned: boolean;
  expanded: boolean;
  loading: boolean;
  asOf: string;
  onCenter: () => void;
  onExpand: () => void;
  onCollapse: () => void;
  onPin: () => void;
  onUnpin: () => void;
}) {
  const incident = edges.filter((e) => e.from === node.key || e.to === node.key);
  const grouped = KIND_ORDER.map((kind) => ({ kind, edges: incident.filter((e) => e.kind === kind) })).filter((g) => g.edges.length > 0);
  const actions = panelActionOrder({ isCenter, pinned, expanded, loading });

  return (
    <aside className="conn-inspector">
      <div className="conn-inspector-main">
        <span className="conn-kind">{nodeKindLabel(node)}</span>{" "}
        <Link href={node.href}><strong>{node.label}</strong></Link>
        {node.direction ? <span className="note">, policy direction: {node.direction}</span> : null}
        {node.position ? <span className="note">, workspace: {node.position}</span> : null}
        <p className="note m-0">{node.sublabel}</p>
      </div>
      <div className="conn-inspector-actions">
        {actions.includes("open") ? (
          <Link className="btn small primary" href={node.href}>Open page</Link>
        ) : null}
        {actions.includes("center") ? (
          <button type="button" className="btn small" onClick={onCenter}>
            Center here
          </button>
        ) : null}
        {actions.includes("expand") || actions.includes("collapse") ? (
          <SideToggle on="Collapse" off="Expand" active={actions.includes("collapse")} onClick={() => (actions.includes("collapse") ? onCollapse() : onExpand())} />
        ) : null}
        {actions.includes("pin") || actions.includes("unpin") ? (
          <SideToggle on="Unpin" off="Pin" active={actions.includes("unpin")} onClick={() => (actions.includes("unpin") ? onUnpin() : onPin())} />
        ) : null}
      </div>
      {grouped.length > 0 ? (
        <div className="conn-inspector-edges">
          {grouped.map((group) => (
            <div key={group.kind} className="conn-edge-group">
              <span className="conn-edge-group-label">{EDGE_KIND_LABELS[group.kind]}</span>
              <ul>
                {group.edges.map((edge) => {
                  const otherKey = edge.from === node.key ? edge.to : edge.from;
                  const other = nodeByKey.get(otherKey);
                  return (
                    <li key={`${edge.from}-${edge.to}-${edge.kind}`}>
                      <Link href={other?.href ?? "#"}>{other?.label ?? otherKey}</Link>
                      {edge.kind === "vote_break" ? (
                        breakVotes(edge).map((v) => (
                          <span key={v.href ?? v.label} className="conn-edge-vote">
                            <span className="note">{v.label}</span>
                            {v.href ? <Link href={v.href} prefetch={false} aria-label={`Roll call: ${v.label}`}>Roll call</Link> : null}
                          </span>
                        ))
                      ) : (
                        <span className="note">
                          {edge.label}{edge.detail ? ` (${edge.detail})` : ""}
                          <ProofLink proof={edge.proof} />
                        </span>
                      )}
                    </li>
                  );
                })}
              </ul>
            </div>
          ))}
        </div>
      ) : null}
      <PanelSource asOf={asOf} />
    </aside>
  );
}

type Mode = "web" | "tree";
type Gesture =
  | { kind: "pan"; sx: number; sy: number; view: View }
  | { kind: "node"; id: string; sx: number; sy: number; moved: boolean }
  | { kind: "pinch"; dist: number; mid: { x: number; y: number }; view: View };

/** The graph plus its cap status, so expansion merges and their "+N more" count stay together. */
type GraphState = ConnectionsGraph & { capped: boolean; omitted: number; byKind?: OmittedByKind };

const DRAG_SLOP = 4;
/**
 * The margin a fit leaves around the map: 80 px on a wide canvas, less on a phone, where a fixed
 * 80 px each side left a 290 px canvas 130 px of map at 19% zoom (seen in the K-943 screenshots).
 */
export function fitPad(width: number): number {
  return Math.round(Math.max(24, Math.min(80, width * 0.09)));
}
/** The fit's own margins: a name of two lines sits over the top record and under the bottom one. */
function fitInset(width: number) {
  const x = fitPad(width);
  return { x, top: Math.max(48, x), bottom: Math.max(48, x) };
}
const DOUBLE_CLICK_MS = 350;
const ZOOM_STEP = 1.35;

export function ConnectionsExplorer({
  initialGraph,
  initialPath,
  workspaceSlug = null,
  initialScope = "state",
  initialAsk,
  initialView = "auto",
}: {
  initialGraph: ConnectionsGraph | null;
  initialPath?: { from: Picked; to: Picked; found: boolean; steps: ConnectionPathStep[] } | null;
  /** The resolved workspace slug from the server (?ws= or the current-workspace cookie), kept on every request. */
  workspaceSlug?: string | null;
  /** The cross-jurisdiction scope from the server (?scope=, default "state"). */
  initialScope?: Scope;
  /** The `ask` in the address, or null to open on the strongest answer. Left out, every link shows. */
  initialAsk?: string | null;
  /** The `view` in the address; "auto" until the reader chooses one. */
  initialView?: ViewMode;
}) {
  const nav = useSoftNav();
  const [ready, setReady] = useState(false);
  const [reduceMotion, setReduceMotion] = useState(false);
  const [chosenView, setChosenView] = useState<ViewMode>(initialView);
  const [phone, setPhone] = useState(false);
  const mode = chosenView === "auto" ? (phone ? "table" : "web") : chosenView;
  const [fullscreen, setFullscreen] = useState(false);
  const [scope, setScope] = useState<Scope>(initialScope);
  const [scopeAvailable, setScopeAvailable] = useState<boolean>(initialGraph?.scopeAvailable ?? false);
  const [graph, setGraph] = useState<GraphState | null>(initialGraph ? { ...initialGraph, capped: false, omitted: 0 } : null);
  const [centerPick, setCenterPick] = useState<Picked | null>(
    initialGraph ? { kind: initialGraph.center.kind, id: initialGraph.center.id, label: initialGraph.center.label, context: initialGraph.center.sublabel } : null,
  );
  const [targetPick, setTargetPick] = useState<Picked | null>(initialPath?.to ?? null);
  const [pathResult, setPathResult] = useState<{ found: boolean; steps: ConnectionPathStep[] } | null>(
    initialPath ? { found: initialPath.found, steps: initialPath.steps } : null,
  );
  // The question asked ("" once single filters are changed by hand), and the link kinds it shows.
  const [ask, setAsk] = useState<string>(() =>
    initialGraph && !initialPath && initialAsk !== undefined ? openingQuestion(initialGraph, initialAsk) : EVERYTHING,
  );
  const [shownKinds, setShownKinds] = useState<ReadonlySet<ConnectionEdgeKind>>(
    () => (initialGraph ? questionKinds(initialGraph, ask) : null) ?? ALL_KINDS,
  );
  const [showAll, setShowAll] = useState(false);
  const [narrow, setNarrow] = useState(false);
  const [selectedKey, setSelectedKey] = useState<string | null>(initialGraph?.center.key ?? null);
  const [trail, setTrail] = useState<Picked[]>(() =>
    initialGraph ? [{ kind: initialGraph.center.kind, id: initialGraph.center.id, label: initialGraph.center.label, context: initialGraph.center.sublabel }] : [],
  );
  const [loading, setLoading] = useState(false);
  const [loadingKeys, setLoadingKeys] = useState<ReadonlySet<string>>(new Set());
  const [expandingAll, setExpandingAll] = useState(false);
  const [expandedIds, setExpandedIds] = useState<Set<string>>(() => new Set(initialGraph ? [initialGraph.center.key] : []));
  const [pinned, setPinned] = useState<ReadonlySet<string>>(new Set());
  const [error, setError] = useState<string | null>(null);
  const [errorNote, setErrorNote] = useState<string | null>(null);
  const [tablePage, setTablePage] = useState(0);

  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const measuredCanvasRef = useRef<HTMLCanvasElement | null>(null);
  const zoomReadoutRef = useRef<HTMLSpanElement | null>(null);
  const sizeRef = useRef({ w: 900, h: 560, dpr: 1 });
  const themeRef = useRef<ConnectionTheme>(readConnectionTheme(null));

  const sim = useRef(new Map<string, SimNode>());
  // Where each pinned record is held, by its key: a question or a filter drops simulation nodes and
  // builds them again, and a pinned one comes back to its place.
  const pinnedAt = useRef(new Map<string, { x: number; y: number }>());
  const simList = useRef<SimNode[]>([]);
  const compiledLinks = useRef<CompiledLink[]>([]);
  const targets = useRef(new Map<string, { x: number; y: number }>());
  const alpha = useRef(0);
  const raf = useRef(0);
  const dragging = useRef(false);
  const fitted = useRef(false);
  const fitWhenSettled = useRef<"no" | "always">("no");
  const organizeAfter = useRef(false);
  const lastMode = useRef<Mode>("web");
  const viewRef = useRef<View>({ x: 0, y: 0, k: 1 });
  const viewGoal = useRef<View | null>(null);
  const hoverRef = useRef<string | null>(null);
  const pointers = useRef(new Map<number, { x: number; y: number }>());
  const gesture = useRef<Gesture | null>(null);
  const lastClick = useRef<{ id: string; at: number } | null>(null);
  const pendingClick = useRef<ReturnType<typeof setTimeout> | null>(null);
  const genRef = useRef(0);
  const baseGraphRef = useRef<ConnectionsGraph | null>(initialGraph);

  const modeRef = useRef<Mode>("web");
  modeRef.current = mode === "tree" ? "tree" : "web";
  const graphRef = useRef(graph);
  graphRef.current = graph;
  const selectedRef = useRef(selectedKey);
  selectedRef.current = selectedKey;
  const expandedRef = useRef(expandedIds);
  expandedRef.current = expandedIds;
  const pinnedRef = useRef(pinned);
  pinnedRef.current = pinned;
  const reduceRef = useRef(reduceMotion);
  reduceRef.current = reduceMotion;
  const loadingKeysRef = useRef(loadingKeys);
  loadingKeysRef.current = loadingKeys;
  const wsRef = useRef<string | null>(workspaceSlug ?? null);
  const centerPickRef = useRef(centerPick);
  centerPickRef.current = centerPick;
  const scopeRef = useRef<Scope>(initialScope);
  scopeRef.current = scope;
  // Each expanded node's fetched neighborhood, kept so a single-node Collapse can rebuild the graph
  // from the base without re-fetching (K-892).
  const expandedGraphsRef = useRef(new Map<string, ConnectionsGraph>());

  // Undecided, the canvas stays in the page and the style sheet hides it on a phone, so neither
  // screen flashes the other's view before scripts run.
  const isCanvasMode = chosenView === "auto" || mode === "web" || mode === "tree";
  const askRef = useRef(ask);
  askRef.current = ask;
  const viewChoiceRef = useRef(chosenView);
  viewChoiceRef.current = chosenView;

  useEffect(() => {
    const mq = window.matchMedia?.(PHONE);
    if (!mq) return;
    const sync = () => setPhone(mq.matches);
    sync();
    mq.addEventListener?.("change", sync);
    return () => mq.removeEventListener?.("change", sync);
  }, []);

  /** Hold a record where it is, and remember the place. */
  const holdPin = useCallback((key: string) => {
    const n = sim.current.get(key);
    if (n) {
      n.fx = n.x;
      n.fy = n.y;
      pinnedAt.current.set(key, { x: n.x, y: n.y });
    }
    setPinned((old) => (old.has(key) ? old : new Set(old).add(key)));
  }, []);

  /** Let one record go. */
  const dropPin = useCallback((key: string) => {
    const n = sim.current.get(key);
    if (n) {
      n.fx = null;
      n.fy = null;
    }
    pinnedAt.current.delete(key);
    setPinned((old) => {
      if (!old.has(key)) return old;
      const next = new Set(old);
      next.delete(key);
      return next;
    });
  }, []);

  /** Let every record go. */
  const clearPins = useCallback(() => {
    for (const n of sim.current.values()) {
      n.fx = null;
      n.fy = null;
    }
    pinnedAt.current.clear();
    setPinned((old) => (old.size === 0 ? old : new Set()));
  }, []);

  /** Ask a question of a freshly loaded map, and start its view small again. */
  const openOn = useCallback((g: ConnectionsGraph, next: string) => {
    askRef.current = next;
    setAsk(next);
    setShownKinds(questionKinds(g, next) ?? ALL_KINDS);
    setShowAll(false);
    fitted.current = false;
    sim.current.clear();
  }, []);

  const writeAddress = useCallback((qs: URLSearchParams) => {
    const address = new URLSearchParams(qs);
    if (askRef.current && !address.has("fromKind")) address.set("ask", askRef.current);
    if (viewChoiceRef.current !== "auto") address.set("view", viewChoiceRef.current);
    window.history.replaceState(null, "", `/connections?${address.toString()}`);
  }, []);

  useEffect(() => {
    setReady(true);
    setReduceMotion(window.matchMedia?.("(prefers-reduced-motion: reduce)")?.matches ?? false);
  }, []);

  // If the server resolves a different workspace (a full navigation to ?ws=…), reload the center.
  useEffect(() => {
    const next = workspaceSlug ?? null;
    if (wsRef.current === next) return;
    wsRef.current = next;
    const pick = centerPickRef.current;
    if (pick && ready) void loadEntity(pick, false);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [workspaceSlug, ready]);

  const filteredGraph = useMemo(() => {
    if (!graph) return null;
    return filterConnectionsGraph(graph, shownKinds);
  }, [graph, shownKinds]);

  const mapGraph = useMemo(() => (filteredGraph ? mapPart(filteredGraph) : null), [filteredGraph]);

  // What the canvas draws: the first few records of a busy map, until the reader asks for all of
  // them or expands one. The table always lists every link.
  const viewLimit = narrow ? FIRST_VIEW.narrow : FIRST_VIEW.wide;
  const canTrim = !pathResult && expandedIds.size <= 1 && (mapGraph?.nodes.length ?? 0) - 1 > viewLimit;
  const drawn = useMemo(
    () => (mapGraph && canTrim && !showAll ? firstView(mapGraph, viewLimit) : mapGraph),
    [mapGraph, canTrim, showAll, viewLimit],
  );

  const drawnRef = useRef(drawn);
  drawnRef.current = drawn;

  const pathKeys = useMemo(() => (pathResult?.found ? connectionPathEdges(pathResult.steps) : new Set<string>()), [pathResult]);
  const pathKeysRef = useRef(pathKeys);
  pathKeysRef.current = pathKeys;

  const nodeByKey = useMemo(() => new Map((filteredGraph?.nodes ?? []).map((n) => [n.key, n])), [filteredGraph]);
  const selectedNode = useMemo(() => {
    if (!filteredGraph) return null;
    return filteredGraph.nodes.find((n) => n.key === selectedKey) ?? filteredGraph.center;
  }, [filteredGraph, selectedKey]);
  const centerKey = filteredGraph?.center.key ?? null;

  const loadEntity = useCallback(async (pick: Picked, pushTrail = true) => {
    // A newer center, path, or collapse makes this answer stale: it must not overwrite the map,
    // the picker, or the URL (K-943 review, finding 9).
    const gen = ++genRef.current;
    setLoading(true);
    setError(null);
    setErrorNote(null);
    setPathResult(null);
    try {
      const qs = new URLSearchParams({ kind: pick.kind, id: pick.id, scope: scopeRef.current });
      if (wsRef.current) qs.set("ws", wsRef.current);
      const res = await fetch(`/api/connections?${qs.toString()}`);
      const body = (await res.json()) as { graph?: ConnectionsGraph; error?: string };
      if (genRef.current !== gen) return;
      if (!res.ok || !body.graph) throw new Error(body.error ?? "Could not load connections.");
      setGraph({ ...body.graph, capped: false, omitted: 0 });
      // Another record's map is a new one: nothing on it is pinned yet.
      if (baseGraphRef.current?.center.key !== body.graph.center.key) clearPins();
      // The same record at another scope or in another workspace keeps the question asked.
      openOn(body.graph, openingQuestion(body.graph, baseGraphRef.current?.center.key === body.graph.center.key ? askRef.current : null));
      baseGraphRef.current = body.graph;
      expandedGraphsRef.current = new Map();
      setScopeAvailable(body.graph.scopeAvailable ?? false);
      setCenterPick({ kind: body.graph.center.kind, id: body.graph.center.id, label: body.graph.center.label, context: pick.context ?? body.graph.center.sublabel });
      setSelectedKey(body.graph.center.key);
      setExpandedIds(new Set([body.graph.center.key]));
      setTablePage(0);
      if (pushTrail) {
        setTrail((prev) => {
          const next = { kind: body.graph!.center.kind, id: body.graph!.center.id, label: body.graph!.center.label };
          if (prev.at(-1)?.id === next.id && prev.at(-1)?.kind === next.kind) return prev;
          return [...prev.slice(-4), next];
        });
      }
      writeAddress(qs);
    } catch (e) {
      if (genRef.current === gen) setError(e instanceof Error ? e.message : "Could not load connections.");
    } finally {
      if (genRef.current === gen) setLoading(false);
    }
  }, [openOn, writeAddress, clearPins]);

  const runPath = useCallback(async () => {
    if (!centerPick || !targetPick) return;
    const gen = ++genRef.current;
    setLoading(true);
    setError(null);
    setErrorNote(null);
    try {
      const qs = new URLSearchParams({
        fromKind: centerPick.kind,
        fromId: centerPick.id,
        toKind: targetPick.kind,
        toId: targetPick.id,
        scope: scopeRef.current,
      });
      if (wsRef.current) qs.set("ws", wsRef.current);
      const res = await fetch(`/api/connections?${qs.toString()}`);
      const body = (await res.json()) as {
        graph?: ConnectionsGraph;
        found?: boolean;
        steps?: ConnectionPathStep[];
        error?: string;
      };
      if (genRef.current !== gen) return;
      if (!res.ok || !body.graph) throw new Error(body.error ?? "Could not trace connection.");
      setGraph({ ...body.graph, capped: false, omitted: 0 });
      clearPins();
      openOn(body.graph, EVERYTHING);
      baseGraphRef.current = body.graph;
      expandedGraphsRef.current = new Map();
      setScopeAvailable(body.graph.scopeAvailable ?? false);
      setPathResult({ found: Boolean(body.found), steps: body.steps ?? [] });
      setSelectedKey(body.graph.center.key);
      setExpandedIds(new Set([body.graph.center.key]));
      setTablePage(0);
      writeAddress(qs);
    } catch (e) {
      if (genRef.current === gen) setError(e instanceof Error ? e.message : "Could not trace connection.");
    } finally {
      if (genRef.current === gen) setLoading(false);
    }
  }, [centerPick, targetPick, openOn, writeAddress, clearPins]);

  /** The open record's own address, before the question and view are added. */
  const hereParams = () => {
    const c = baseGraphRef.current!.center;
    const qs = new URLSearchParams({ kind: c.kind, id: c.id, scope: scopeRef.current });
    if (wsRef.current) qs.set("ws", wsRef.current);
    return qs;
  };

  const chooseQuestion = (e: ReactMouseEvent<HTMLAnchorElement>, id: string) => {
    // A new tab or window opens the link's own address.
    if (e.metaKey || e.ctrlKey || e.shiftKey || e.altKey || e.button !== 0 || !baseGraphRef.current) return;
    e.preventDefault();
    openOn(baseGraphRef.current, id);
    setSelectedKey(baseGraphRef.current.center.key);
    writeAddress(hereParams());
  };

  const chooseView = (next: "web" | "tree" | "table") => {
    viewChoiceRef.current = next;
    setChosenView(next);
    const now = new URLSearchParams(window.location.search);
    now.set("view", next);
    window.history.replaceState(null, "", `/connections?${now.toString()}`);
  };

  const toggleKinds = (kinds: readonly ConnectionEdgeKind[], on: boolean) => {
    setShownKinds((prev) => {
      const next = new Set(prev);
      for (const k of kinds) if (on) next.add(k); else next.delete(k);
      return next;
    });
    setAsk("");
  };

  /**
   * The map from the loaded graph and every open expansion, rebuilt from their whole union (K-943
   * review, findings 10 and 11). An expansion whose record left the map (its parent collapsed) is
   * closed too, so nothing it brought hangs loose.
   */
  const rebuildMap = useCallback((): GraphState | null => {
    const base = baseGraphRef.current;
    if (!base) return null;
    let combined = combineConnectionsGraphs(base, [...expandedGraphsRef.current.values()], CONNECTION_NODE_CAP);
    for (let pass = 0; pass < 10; pass++) {
      const present = new Set(combined.nodes.map((n) => n.key));
      const gone = [...expandedGraphsRef.current.keys()].filter((key) => !present.has(key));
      if (gone.length === 0) break;
      for (const key of gone) expandedGraphsRef.current.delete(key);
      combined = combineConnectionsGraphs(base, [...expandedGraphsRef.current.values()], CONNECTION_NODE_CAP);
    }
    setExpandedIds(new Set([base.center.key, ...expandedGraphsRef.current.keys()]));
    return combined;
  }, []);

  const expandNode = useCallback(async (node: ConnectionNode) => {
    setSelectedKey(node.key);
    setErrorNote(null);
    if (expandedRef.current.has(node.key) || loadingKeysRef.current.has(node.key)) return;
    const gen = genRef.current;
    setLoadingKeys((old) => new Set(old).add(node.key));
    try {
      const qs = new URLSearchParams({ kind: node.kind, id: node.id, scope: scopeRef.current });
      if (wsRef.current) qs.set("ws", wsRef.current);
      const res = await fetch(`/api/connections?${qs.toString()}`);
      if (!res.ok) {
        setErrorNote(`Could not load connections for ${node.label}.`);
        return;
      }
      const incoming = (await res.json()) as { graph?: ConnectionsGraph };
      const incomingGraph = incoming.graph;
      if (!incomingGraph) return;
      if (genRef.current !== gen) return; // the graph was replaced or collapsed while this was in flight
      expandedGraphsRef.current.set(node.key, incomingGraph);
      const next = rebuildMap();
      if (next) setGraph(next);
      fitWhenSettled.current = "always";
    } catch {
      setErrorNote(`Could not load connections for ${node.label}.`);
    } finally {
      setLoadingKeys((old) => {
        if (!old.has(node.key)) return old;
        const next = new Set(old);
        next.delete(node.key);
        return next;
      });
    }
  }, [rebuildMap]);

  /** Collapse one expanded node, rebuilding the graph from the base plus the other cached expansions. */
  const collapseNode = useCallback((node: ConnectionNode) => {
    genRef.current += 1;
    setErrorNote(null);
    expandedGraphsRef.current.delete(node.key);
    const rebuilt = rebuildMap();
    if (rebuilt) {
      setGraph(rebuilt);
      setTablePage(0);
    }
    dropPin(node.key);
    fitWhenSettled.current = "always";
  }, [rebuildMap, dropPin]);

  const collapseAll = () => {
    genRef.current += 1;
    setErrorNote(null);
    clearPins();
    const base = baseGraphRef.current;
    if (base) {
      setGraph({ ...base, capped: false, omitted: 0 });
      setExpandedIds(new Set([base.center.key]));
      setSelectedKey(base.center.key);
      setTablePage(0);
    }
    expandedGraphsRef.current = new Map();
    fitWhenSettled.current = "always";
  };

  // Expand every visible node not yet expanded, in batches of 3, bounded by CONNECTION_NODE_CAP,
  // then organize once (K-891). A plain single-node expand does not re-organize.
  const expandAll = async () => {
    const run = ++genRef.current;
    setErrorNote(null);
    const toExpand = (drawnRef.current?.nodes ?? []).filter((n) => !expandedRef.current.has(n.key));
    if (toExpand.length === 0) return;
    setExpandingAll(true);
    try {
      let failed = 0;
      let hitCap = false;
      for (let i = 0; i < toExpand.length; i += 3) {
        if (genRef.current !== run) return;
        const batch = toExpand.slice(i, i + 3);
        const results = await Promise.allSettled(
          batch.map(async (node) => {
            const qs = new URLSearchParams({ kind: node.kind, id: node.id, scope: scopeRef.current });
            if (wsRef.current) qs.set("ws", wsRef.current);
            const res = await fetch(`/api/connections?${qs.toString()}`);
            if (!res.ok) throw new Error(String(res.status));
            return { key: node.key, graph: ((await res.json()) as { graph?: ConnectionsGraph }).graph };
          }),
        );
        if (genRef.current !== run) return;
        const mergedList: ConnectionsGraph[] = [];
        for (const r of results) {
          if (r.status === "fulfilled" && r.value.graph) {
            mergedList.push(r.value.graph);
            expandedGraphsRef.current.set(r.value.key, r.value.graph);
          } else {
            failed += 1;
          }
        }
        if (mergedList.length > 0) {
          const next = rebuildMap();
          if (next) {
            setGraph(next);
            if (next.capped) hitCap = true;
          }
          fitWhenSettled.current = "always";
          organizeAfter.current = true;
        }
        if (hitCap) break;
      }
      if (failed > 0 && genRef.current === run) setErrorNote("Some connections did not load. Click a record to try again.");
    } finally {
      if (genRef.current === run) setExpandingAll(false);
    }
  };

  const unpinNode = (key: string) => {
    dropPin(key);
    if (modeRef.current === "web") alpha.current = Math.max(alpha.current, 0.1);
    kick();
  };

  // Changing scope reloads the center at the new scope (no trail push), keeping the choice in the URL.
  const changeScope = useCallback((next: Scope) => {
    if (next === scopeRef.current) return;
    scopeRef.current = next;
    setScope(next);
    const pick = centerPickRef.current;
    if (pick && ready) void loadEntity(pick, false);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [ready]);

  const paintNow = useCallback(
    (now = performance.now()) => {
      const canvas = canvasRef.current;
      if (!canvas) return;
      const ctx = canvas.getContext("2d");
      if (!ctx) return;
      const { w, h, dpr } = sizeRef.current;
      if (w <= 0 || h <= 0) return;
      const v = viewRef.current;
      const readout = zoomReadoutRef.current;
      if (readout) readout.textContent = `${Math.round(v.k * 100)}%`;
      const g = drawnRef.current;
      if (!g) return;
      drawConnectionFrame(ctx, w, h, dpr, {
        centerKey: g.center.key,
        view: v,
        theme: themeRef.current,
        nodes: g.nodes,
        edges: g.edges,
        sim: sim.current,
        expanded: expandedRef.current,
        pinned: pinnedRef.current,
        loadingKeys: loadingKeysRef.current,
        selectedKey: selectedRef.current,
        hoverKey: hoverRef.current,
        pathKeys: pathKeysRef.current,
        reduceMotion: reduceRef.current,
        now,
      });
    },
    [],
  );

  const stepRef = useRef<() => void>(() => {});
  const lastStep = useRef(0);
  stepRef.current = () => {
    raf.current = 0;
    const now = performance.now();
    const dtMs = lastStep.current ? Math.min(64, now - lastStep.current) : 16.7;
    lastStep.current = now;
    const ticks = Math.max(1, Math.min(6, Math.round(dtMs / 16.7)));
    const list = simList.current;
    let simMoving = false;

    if (modeRef.current === "web") {
      if (alpha.current > 0) {
        for (let i = 0; i < ticks && alpha.current > 0; i++) {
          simTickCompiled(list, compiledLinks.current, alpha.current);
          alpha.current = coolAlpha(alpha.current);
        }
        simMoving = true;
      }
    } else {
      for (let i = 0; i < list.length; i++) {
        const n = list[i]!;
        if (n.fx !== null && n.fy !== null) {
          n.x = n.fx;
          n.y = n.fy;
          continue;
        }
        const t = targets.current.get(n.id);
        if (!t) continue;
        const dx = t.x - n.x;
        const dy = t.y - n.y;
        if (Math.abs(dx) + Math.abs(dy) > 0.5) {
          const ease = 1 - Math.exp(-dtMs * 0.014);
          n.x += dx * ease;
          n.y += dy * ease;
          simMoving = true;
        } else if (dx !== 0 || dy !== 0) {
          n.x = t.x;
          n.y = t.y;
        }
      }
    }

    let camMoving = false;
    const goal = viewGoal.current;
    if (goal) {
      const v = viewRef.current;
      const ease = 1 - Math.exp(-dtMs * 0.018);
      const next = {
        x: v.x + (goal.x - v.x) * ease,
        y: v.y + (goal.y - v.y) * ease,
        k: v.k + (goal.k - v.k) * ease,
      };
      const done = Math.abs(goal.x - next.x) + Math.abs(goal.y - next.y) < 0.4 && Math.abs(goal.k - next.k) < 0.0015;
      viewRef.current = done ? goal : next;
      if (done) viewGoal.current = null;
      else camMoving = true;
    }

    const nearlySettled = modeRef.current === "web" ? alpha.current < 0.08 : !simMoving;
    if (nearlySettled && !dragging.current && !viewGoal.current && fitWhenSettled.current === "always") {
      const { w, h } = sizeRef.current;
      if (w > 0 && h > 0) {
        fitWhenSettled.current = "no";
        viewGoal.current = fitView(list, w, h, fitInset(w), sim.current.get(drawnRef.current?.center.key ?? ""));
        camMoving = true;
      }
    }

    paintNow(now);

    const stillSim = modeRef.current === "web" ? alpha.current > 0 : simMoving;
    const pulseActive = loadingKeysRef.current.size > 0 && !reduceRef.current;
    if (stillSim || camMoving || dragging.current || pulseActive) {
      raf.current = requestAnimationFrame(() => stepRef.current());
    } else {
      lastStep.current = 0;
    }
  };

  const kick = useCallback(() => {
    if (!raf.current) raf.current = requestAnimationFrame(() => stepRef.current());
  }, []);

  useEffect(
    () => () => {
      cancelAnimationFrame(raf.current);
      raf.current = 0;
      if (pendingClick.current) clearTimeout(pendingClick.current);
    },
    [],
  );

  const fitNow = useCallback(
    (animate: boolean) => {
      const { w, h } = sizeRef.current;
      if (w <= 0 || h <= 0) return;
      const goal = fitView(simList.current, w, h, fitInset(w), sim.current.get(drawnRef.current?.center.key ?? ""));
      if (animate && !reduceRef.current) {
        viewGoal.current = goal;
        kick();
      } else {
        viewGoal.current = null;
        viewRef.current = goal;
        paintNow();
      }
    },
    [kick, paintNow],
  );

  const organize = useCallback(() => {
    const list = simList.current;
    if (list.length < 3) return;
    clearPins();

    const g = drawnRef.current;
    if (!g) return;
    const nodeByKey = new Map(g.nodes.map((n) => [n.key, n]));

    if (modeRef.current === "tree") {
      const radial = radialConnectionsLayout(g.center.key, g.nodes, g.edges);
      targets.current = new Map();
      for (const node of g.nodes) {
        const p = radial.get(node.key);
        if (p) targets.current.set(node.key, { x: p.x - GRAPH_CENTER.x, y: GRAPH_CENTER.y - p.y });
      }
      if (reduceRef.current) {
        for (const n of list) {
          const t = targets.current.get(n.id);
          if (t) {
            n.x = t.x;
            n.y = t.y;
          }
        }
      }
      fitNow(true);
      paintNow();
      kick();
      return;
    }

    const positions = organizeLayout(
      list.map((n) => ({
        id: n.id,
        r: n.r,
        group: nodeByKey.get(n.id)?.kind ?? "other",
        label: nodeByKey.get(n.id)?.label ?? n.id,
      })),
      g.edges.map((e) => ({ source: e.from, target: e.to })),
      g.center.key,
    );
    for (const n of list) {
      const p = positions.get(n.id);
      if (p) {
        n.x = p.x;
        n.y = p.y;
        n.vx = 0;
        n.vy = 0;
      }
    }
    alpha.current = 1;
    if (reduceRef.current) {
      const maxTicks = 200;
      for (let i = 0; i < maxTicks && alpha.current > 0; i++) {
        simTickCompiled(list, compiledLinks.current, alpha.current);
        alpha.current = coolAlpha(alpha.current);
      }
      fitNow(false);
    } else {
      fitWhenSettled.current = "always";
    }
    paintNow();
    kick();
  }, [fitNow, paintNow, kick, clearPins]);
  const organizeRef = useRef(organize);
  organizeRef.current = organize;

  // Sync simulation nodes when the filtered graph topology or mode changes.
  useEffect(() => {
    if (!ready || !drawn) return;
    const g = drawn;
    const built = buildConnectionsSim(g, g.center.key);
    const radial = radialConnectionsLayout(g.center.key, g.nodes, g.edges);
    const center = (key: string) => {
      const p = radial.get(key);
      if (!p) return null;
      const at = { x: p.x - GRAPH_CENTER.x, y: GRAPH_CENTER.y - p.y };
      // The first record starts under the center, where its name has room below it. Two records sit
      // to the sides instead: one above would have its own line where its name goes.
      return g.nodes.length === 3 ? { x: at.y, y: at.x } : at;
    };
    const ids = new Set(built.nodes.map((n) => n.id));
    for (const key of [...sim.current.keys()]) if (!ids.has(key)) sim.current.delete(key);

    let seedIndex = 0;
    for (const fresh of built.nodes) {
      const have = sim.current.get(fresh.id);
      if (have) {
        have.r = fresh.r;
        continue;
      }
      const held = pinnedAt.current.get(fresh.id);
      const at = held ?? center(fresh.id) ?? seedNear({ x: 0, y: 0 }, seedIndex, 80);
      sim.current.set(fresh.id, { ...fresh, x: at.x, y: at.y, ...(held ? { fx: held.x, fy: held.y } : {}) });
      seedIndex++;
    }

    targets.current = new Map();
    for (const node of g.nodes) {
      const p = center(node.key);
      if (p) targets.current.set(node.key, p);
    }

    const list = [...sim.current.values()];
    simList.current = list;
    compiledLinks.current = compileLinks(list, built.links);

    const canvasMode: Mode = mode === "tree" ? "tree" : "web";
    const modeChanged = lastMode.current !== canvasMode;
    lastMode.current = canvasMode;
    if (modeChanged) clearPins();

    if (canvasMode === "web") {
      alpha.current = Math.max(alpha.current, fitted.current ? 0.45 : 1);
      if (!fitted.current || reduceMotion) {
        const maxTicks = reduceMotion ? 200 : 120;
        for (let i = 0; i < maxTicks && alpha.current > 0; i++) {
          simTickCompiled(list, compiledLinks.current, alpha.current);
          alpha.current = coolAlpha(alpha.current);
        }
      }
    } else if (!fitted.current || reduceMotion) {
      for (const n of list) {
        const t = pinnedAt.current.get(n.id) ?? targets.current.get(n.id);
        if (t) {
          n.x = t.x;
          n.y = t.y;
        }
      }
    }

    if (!fitted.current) {
      fitted.current = true;
      fitNow(false);
    } else if (modeChanged) {
      fitWhenSettled.current = "always";
    }
    if (organizeAfter.current) {
      organizeAfter.current = false;
      organizeRef.current();
    }
    paintNow();
    kick();
  }, [ready, mode, drawn, reduceMotion, fitNow, kick, paintNow, clearPins]);

  useEffect(() => {
    if (!ready) return;
    paintNow();
    if (loadingKeys.size > 0 && !reduceRef.current) kick();
  }, [ready, selectedKey, pinned, loadingKeys, drawn, pathResult, kick, paintNow]);

  useEffect(() => {
    if (ready && fitted.current) requestAnimationFrame(() => fitNow(false));
    if (!fullscreen) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") setFullscreen(false);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [fullscreen, ready, fitNow]);

  useEffect(() => {
    setTablePage(0);
  }, [filteredGraph]);

  // Bind canvas measurement, theme, and wheel handling to the live canvas element so a Table → Web
  // (or empty → populated) remount reinstalls the listeners against the replacement canvas.
  useEffect(() => {
    const canvas = canvasRef.current;
    if (!ready || !canvas || !isCanvasMode) return;
    // A newly mounted canvas must get its backing store sized even when `sizeRef` still matches the
    // rect (Table → Web remounts a fresh canvas; the ResizeObserver never fires on the stale size).
    if (measuredCanvasRef.current !== canvas) {
      measuredCanvasRef.current = canvas;
      sizeRef.current = { w: 900, h: 560, dpr: 1 };
    }
    const syncTheme = () => {
      themeRef.current = readConnectionTheme(canvas);
      paintNow();
    };
    const measure = () => {
      const rect = canvas.getBoundingClientRect();
      const dpr = Math.min(2, window.devicePixelRatio || 1);
      const w = Math.max(1, Math.round(rect.width));
      const h = Math.max(1, Math.round(rect.height));
      if (sizeRef.current.w !== w || sizeRef.current.h !== h || sizeRef.current.dpr !== dpr) {
        // A canvas shown for the first time, or shown again after a phone hid it, is fitted anew.
        const firstMeasure = ((sizeRef.current.w === 900 && sizeRef.current.h === 560) || sizeRef.current.w <= 1) && !gesture.current;
        if (w > 1) setNarrow(w < NARROW_CANVAS);
        sizeRef.current = { w, h, dpr };
        canvas.width = Math.round(w * dpr);
        canvas.height = Math.round(h * dpr);
        if (firstMeasure && simList.current.length > 0) fitNow(false);
        else paintNow();
      }
    };
    syncTheme();
    measure();
    const ro = new ResizeObserver(measure);
    ro.observe(canvas);
    const mo = new MutationObserver(syncTheme);
    mo.observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme", "class", "style"] });
    const mq = window.matchMedia?.("(prefers-color-scheme: dark)");
    mq?.addEventListener?.("change", syncTheme);
    return () => {
      ro.disconnect();
      mo.disconnect();
      mq?.removeEventListener?.("change", syncTheme);
    };
  }, [ready, isCanvasMode, fitNow, paintNow]);

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!ready || !canvas || !isCanvasMode) return;
    const onWheel = (e: WheelEvent) => {
      e.preventDefault();
      const rect = canvas.getBoundingClientRect();
      const px = e.clientX - rect.left;
      const py = e.clientY - rect.top;
      const pixels = e.deltaY * (e.deltaMode === 1 ? 16 : e.deltaMode === 2 ? 400 : 1);
      const factor = Math.min(1.28, Math.max(0.78, Math.exp(-pixels * (e.ctrlKey ? 0.01 : 0.0022))));
      const stepped = e.deltaMode !== 0 || (!e.ctrlKey && Math.abs(e.deltaY) >= 48);
      if (stepped && !reduceRef.current) {
        const base = viewGoal.current ?? viewRef.current;
        viewGoal.current = zoomAt(base, base.k * factor, px, py);
      } else {
        viewGoal.current = null;
        viewRef.current = zoomAt(viewRef.current, viewRef.current.k * factor, px, py);
      }
      kick();
    };
    canvas.addEventListener("wheel", onWheel, { passive: false });
    return () => canvas.removeEventListener("wheel", onWheel);
  }, [ready, isCanvasMode, kick]);

  const local = (e: { clientX: number; clientY: number }) => {
    const rect = canvasRef.current!.getBoundingClientRect();
    return { x: e.clientX - rect.left, y: e.clientY - rect.top };
  };

  const releaseNode = () => {
    const g = gesture.current;
    if (g?.kind !== "node") return;
    const n = sim.current.get(g.id);
    if (n) {
      if (modeRef.current === "tree") targets.current.set(g.id, { x: n.x, y: n.y });
      holdPin(g.id);
      setSelectedKey(g.id);
      if (modeRef.current === "web") alpha.current = Math.max(alpha.current, 0.06);
    }
    dragging.current = false;
    kick();
  };

  const onPointerDown = (e: ReactPointerEvent<HTMLCanvasElement>) => {
    if (e.pointerType === "mouse" && e.button !== 0) return;
    const p = local(e);
    pointers.current.set(e.pointerId, p);
    e.currentTarget.setPointerCapture(e.pointerId);
    viewGoal.current = null;
    if (pointers.current.size === 2) {
      releaseNode();
      hoverRef.current = null;
      const [a, b] = [...pointers.current.values()] as [{ x: number; y: number }, { x: number; y: number }];
      gesture.current = {
        kind: "pinch",
        dist: Math.max(1, Math.hypot(a.x - b.x, a.y - b.y)),
        mid: { x: (a.x + b.x) / 2, y: (a.y + b.y) / 2 },
        view: viewRef.current,
      };
      return;
    }
    const g = drawnRef.current;
    const id = g ? hitTestConnection(g.nodes, g.center.key, sim.current, viewRef.current, p.x, p.y) : null;
    gesture.current = id
      ? { kind: "node", id, sx: p.x, sy: p.y, moved: false }
      : { kind: "pan", sx: p.x, sy: p.y, view: viewRef.current };
  };

  const onPointerMove = (e: ReactPointerEvent<HTMLCanvasElement>) => {
    const p = local(e);
    const g = gesture.current;
    if (!pointers.current.has(e.pointerId)) {
      if (e.pointerType === "mouse" && !g) {
        const gr = drawnRef.current;
        const hit = gr ? hitTestConnection(gr.nodes, gr.center.key, sim.current, viewRef.current, p.x, p.y) : null;
        if (hit !== hoverRef.current) {
          hoverRef.current = hit;
          if (canvasRef.current) canvasRef.current.style.cursor = hit ? "pointer" : "grab";
          kick();
        }
      }
      return;
    }
    pointers.current.set(e.pointerId, p);
    if (!g) return;
    if (g.kind === "pinch") {
      const [a, b] = [...pointers.current.values()] as [{ x: number; y: number }, { x: number; y: number }];
      if (!a || !b) return;
      const mid = { x: (a.x + b.x) / 2, y: (a.y + b.y) / 2 };
      const zoomed = zoomAt(g.view, (g.view.k * Math.hypot(a.x - b.x, a.y - b.y)) / g.dist, g.mid.x, g.mid.y);
      viewRef.current = { ...zoomed, x: zoomed.x + mid.x - g.mid.x, y: zoomed.y + mid.y - g.mid.y };
      kick();
      return;
    }
    if (g.kind === "pan") {
      viewRef.current = { ...g.view, x: g.view.x + p.x - g.sx, y: g.view.y + p.y - g.sy };
      kick();
      return;
    }
    if (!g.moved && Math.hypot(p.x - g.sx, p.y - g.sy) < DRAG_SLOP) return;
    if (!g.moved) {
      g.moved = true;
      hoverRef.current = null;
    }
    dragging.current = true;
    const n = sim.current.get(g.id);
    if (!n) return;
    const w = toWorld(viewRef.current, p.x, p.y);
    n.fx = w.x;
    n.fy = w.y;
    if (modeRef.current === "web") alpha.current = Math.max(alpha.current, 0.08);
    kick();
  };

  const onPointerLeave = () => {
    if (gesture.current || hoverRef.current === null) return;
    hoverRef.current = null;
    if (canvasRef.current) canvasRef.current.style.cursor = "grab";
    kick();
  };

  const endPointer = (e: ReactPointerEvent<HTMLCanvasElement>, cancelled: boolean) => {
    if (!pointers.current.has(e.pointerId)) return;
    pointers.current.delete(e.pointerId);
    const g = gesture.current;
    if (g?.kind === "node") {
      if (g.moved) {
        releaseNode();
      } else if (!cancelled) {
        const now = Date.now();
        const last = lastClick.current;
        const gr = drawnRef.current;
        const node = gr?.nodes.find((n) => n.key === g.id);
        if (!node) {
          lastClick.current = null;
        } else if (last && last.id === g.id && now - last.at < DOUBLE_CLICK_MS) {
          if (pendingClick.current) clearTimeout(pendingClick.current);
          pendingClick.current = null;
          lastClick.current = null;
          nav(node.href);
        } else {
          if (pendingClick.current) clearTimeout(pendingClick.current);
          lastClick.current = { id: g.id, at: now };
          setSelectedKey(g.id);
          // Defer single-click expansion so a double-click's second press wins and navigates instead.
          if (node.key !== gr?.center.key) {
            pendingClick.current = setTimeout(() => {
              pendingClick.current = null;
              void expandNode(node);
            }, DOUBLE_CLICK_MS);
          }
        }
      }
    }
    if (pointers.current.size === 0) {
      gesture.current = null;
    } else if (g?.kind === "pinch") {
      const [rest] = [...pointers.current.values()] as [{ x: number; y: number }];
      gesture.current = { kind: "pan", sx: rest.x, sy: rest.y, view: viewRef.current };
    }
  };

  const zoomBy = (factor: number) => {
    const { w, h } = sizeRef.current;
    if (w <= 0 || h <= 0) return;
    const base = viewGoal.current ?? viewRef.current;
    const goal = zoomAt(base, base.k * factor, w / 2, h / 2);
    if (reduceRef.current) {
      viewGoal.current = null;
      viewRef.current = goal;
      paintNow();
    } else {
      viewGoal.current = goal;
      kick();
    }
  };

  const onCanvasKey = (e: ReactKeyboardEvent<HTMLCanvasElement>) => {
    const pan = (dx: number, dy: number) => {
      viewGoal.current = null;
      viewRef.current = { ...viewRef.current, x: viewRef.current.x + dx, y: viewRef.current.y + dy };
      paintNow();
    };
    if (e.key === "+" || e.key === "=") zoomBy(ZOOM_STEP);
    else if (e.key === "-" || e.key === "_") zoomBy(1 / ZOOM_STEP);
    else if (e.key === "0") fitNow(true);
    else if (e.key === "o" || e.key === "O") organize();
    else if (e.key === "ArrowLeft") pan(60, 0);
    else if (e.key === "ArrowRight") pan(-60, 0);
    else if (e.key === "ArrowUp") pan(0, 60);
    else if (e.key === "ArrowDown") pan(0, -60);
    else return;
    e.preventDefault();
  };

  // The table's rows, grouped by kind of link, each row told from the center outward.
  const tableRows = useMemo(() => {
    if (!filteredGraph) return [];
    const center = filteredGraph.center.key;
    return EDGE_GROUPS.flatMap((g) =>
      filteredGraph.edges
        .filter((e) => g.kinds.includes(e.kind))
        .map((e) => ({ group: g, edge: e, from: e.to === center ? e.to : e.from, to: e.to === center ? e.from : e.to })),
    );
  }, [filteredGraph]);
  const pageCount = Math.max(1, Math.ceil(tableRows.length / TABLE_PAGE_SIZE));
  const page = Math.min(tablePage, pageCount - 1);
  const pageRows = tableRows.slice(page * TABLE_PAGE_SIZE, (page + 1) * TABLE_PAGE_SIZE);
  // The page buttons stay under the pointer while the table above them changes height (K-1012).
  const tablePager = useRef<HTMLDivElement>(null);
  const pagerTop = useRef<number | null>(null);
  const turning = useRef(false);
  const turnTable = (to: number) => {
    const top = tablePager.current?.getBoundingClientRect().top ?? null;
    // Scrolling lands on whole pixels: a row still where the last turn put it keeps the first
    // turn's place, so the fractions never add up over many clicks.
    if (top === null || pagerTop.current === null || Math.abs(top - pagerTop.current) > 1) pagerTop.current = top;
    turning.current = true;
    setTablePage(Math.min(pageCount - 1, Math.max(0, to)));
  };
  useLayoutEffect(() => {
    if (turning.current && tablePager.current && pagerTop.current !== null) holdAt(tablePager.current, pagerTop.current);
    turning.current = false;
  }, [page]);
  useLayoutEffect(() => releasePager, []);
  const canExpandMore = Boolean(
    graph && !graph.capped && drawn && drawn.nodes.some((n) => !expandedIds.has(n.key)),
  );

  // The count of edges of each filter group in the loaded graph (before filtering), for the chips.
  const groupCounts = useMemo(() => {
    const counts = new Map<string, number>();
    if (!graph) return counts;
    for (const g of EDGE_GROUPS) {
      let n = 0;
      for (const e of graph.edges) if (g.kinds.includes(e.kind)) n += 1;
      counts.set(g.id, n);
    }
    return counts;
  }, [graph]);

  // Which questions the loaded map answers: from the record's own links, so expanding another record
  // never adds or removes a button.
  const base = baseGraphRef.current;
  const questions = useMemo(() => (base ? answerable(base) : []), [base]);

  // What the view leaves out, by group, so a question never hides a record silently.
  const leftOut = useMemo(() => {
    if (!graph) return "";
    const shown = new Set(filteredGraph?.nodes.map((n) => n.key));
    const byKey = new Map(graph.nodes.map((n) => [n.key, n]));
    // A group shown in part names the kind of link left out: "Broke with party", not "Votes".
    const parts = EDGE_GROUPS.flatMap((g) =>
      g.kinds.some((k) => shownKinds.has(k)) ? g.kinds.map((k) => ({ label: EDGE_KIND_LABELS[k], kinds: [k] })) : [g],
    );
    return parts.flatMap((g) => {
      const keys = new Set<string>();
      for (const e of graph.edges) {
        if (!g.kinds.includes(e.kind) || shownKinds.has(e.kind)) continue;
        for (const key of [e.from, e.to]) if (!shown.has(key)) keys.add(key);
      }
      const nodes = [...keys].flatMap((key) => byKey.get(key) ?? []);
      return nodes.length ? [`${g.label} (${countKinds(nodes)})`] : [];
    }).join(", ");
  }, [graph, filteredGraph, shownKinds]);
  // The groups of links now drawn, named with the filter's own words.
  const inView = EDGE_GROUPS.filter((g) => filteredGraph?.edges.some((e) => g.kinds.includes(e.kind))).map((g) => g.label).join(", ");

  // The counts a loader left out, for the links in view.
  const moreShown = (graph?.more ?? []).filter((m) => shownKinds.has(m.edge));

  // The plain-word empty state drawn over the canvas when there is nothing to show (its height is kept).
  const emptyMessage =
    !filteredGraph || filteredGraph.edges.length > 0
      ? null
      : graph!.edges.length === 0
        ? graph!.notes?.length
          ? graph!.notes[0]!
          : scope === "all" && !scopeAvailable
            ? "No other-state connections stored for this record."
            : "No connections stored for this record yet."
        : "No connections match the selected filters.";

  const drawnKinds = new Set(drawn?.edges.map((e) => e.kind));
  const has = (...kinds: ConnectionEdgeKind[]) => kinds.some((k) => drawnKinds.has(k));
  const drawnNodes = drawn?.nodes ?? [];

  return (
    <div className="conn-explorer" data-view={chosenView}>
      <div className="conn-controls">
        <RecordPicker
          id="conn-from"
          label="Start from any record"
          placeholder="Bill, legislator, or agency"
          value={centerPick}
          other={targetPick}
          onPick={(p) => {
            setCenterPick(p);
            if (p && !targetPick) void loadEntity(p);
          }}
        />
        <RecordPicker
          id="conn-to"
          label="Connect to (optional)"
          placeholder="A second record, any kind"
          suggestions={graph && centerPick ? neighbors(graph, centerPick) : []}
          value={targetPick}
          other={centerPick}
          onPick={(p) => setTargetPick(p)}
        />
        <div className="conn-actions">
          {centerPick && targetPick ? (
            <button type="button" className="btn primary" disabled={loading} onClick={() => void runPath()}>
              Trace connection
            </button>
          ) : null}
          {targetPick ? (
            <button
              type="button"
              className="btn"
              onClick={() => {
                setTargetPick(null);
                setPathResult(null);
                if (centerPick) void loadEntity(centerPick, false);
              }}
            >
              Clear second
            </button>
          ) : null}
        </div>
      </div>

      {error ? <p className="error" role="alert">{error}</p> : null}

      {graph && filteredGraph ? (
        <>
          <div className="conn-ask-row">
            {pathResult ? (
              <section className="conn-path" aria-label="Connection path">
                {pathResult.found ? (
                  <ol className="conn-path-steps">
                    {pathResult.steps.map((step, i) => {
                      // What links two stops goes under the stop it leads from, so each record
                      // starts its own numbered line.
                      const next = pathResult.steps[i + 1];
                      const links = [...(next?.via ? [next.via] : []), ...(next?.also ?? [])];
                      return (
                        <li key={`${step.node.key}-${i}`}>
                          <Link href={step.node.href}>{step.node.label}</Link>
                          <span className="note"> {step.node.sublabel}</span>
                          {links.map((via) => (
                            <div key={via.kind} className="conn-path-link">
                              <span className="conn-via">{via.label}</span>
                              {/* A full stop stays in the element of the sentence it ends (K-1110). */}
                              {via.detail ? (
                                <span className="note">
                                  {via.detail}
                                  <ProofLink proof={via.proof} />
                                </span>
                              ) : (
                                <ProofLink proof={via.proof} alone />
                              )}
                              <VoteList votes={via.votes} />
                            </div>
                          ))}
                        </li>
                      );
                    })}
                  </ol>
                ) : (
                  <p className="note">No direct or 2-hop connection was found between these two records; both neighborhoods are shown below.</p>
                )}
                <PanelSource asOf={graph.asOf} />
              </section>
            ) : (
              <GlideGroup as="nav" items=".conn-ask" className="conn-asks" aria-label={`Questions about ${graph.center.label}`}>
                {questions.length > 0
                  ? [...questions, { id: EVERYTHING, label: "Everything" }].map((q) => (
                      <Link
                        key={q.id}
                        className="conn-ask"
                        href={questionHref(graph.center, q.id, scope, wsRef.current, chosenView)}
                        prefetch={false}
                        scroll={false}
                        aria-current={ask === q.id ? "true" : undefined}
                        onClick={(e) => chooseQuestion(e, q.id)}
                      >
                        {q.label}
                      </Link>
                    ))
                  : null}
              </GlideGroup>
            )}
            <div className="seg conn-view" role="group" aria-label="View mode">
              <SegThumb />
              {(["web", "tree", "table"] as const).map((v) => (
                <button key={v} type="button" aria-pressed={mode === v} onClick={() => chooseView(v)}>
                  {v === "web" ? "Web" : v === "tree" ? "Tree" : "Table"}
                </button>
              ))}
            </div>
          </div>

          {isCanvasMode ? (
            <div className="conn-stage-row">
              <div className={`law-web-stage conn-stage${fullscreen ? " fullscreen" : ""}`}>
                <canvas
                  ref={canvasRef}
                  className="law-web-svg conn-canvas"
                  role="application"
                  aria-label="Connections graph. Plus and minus zoom, arrows move, 0 fits. The table lists the same links."
                  tabIndex={0}
                  onKeyDown={onCanvasKey}
                  onPointerDown={onPointerDown}
                  onPointerMove={onPointerMove}
                  onPointerLeave={onPointerLeave}
                  onPointerUp={(e) => endPointer(e, false)}
                  onPointerCancel={(e) => endPointer(e, true)}
                  onLostPointerCapture={(e) => endPointer(e, true)}
                />
                {emptyMessage ? (
                  <p className="conn-empty" role="status">{emptyMessage}</p>
                ) : null}
                <div className="conn-stage-bar" role="group" aria-label="Graph tools">
                  <button
                    type="button"
                    className="btn small"
                    disabled={!canExpandMore || expandingAll}
                    onClick={() => void expandAll()}
                  >
                    {expandingAll ? "Expanding…" : "Expand all"}
                  </button>
                  <button
                    type="button"
                    className="btn small"
                    disabled={expandedIds.size <= 1 && pinned.size === 0}
                    onClick={collapseAll}
                  >
                    Collapse all
                  </button>
                  {canTrim ? (
                    <button
                      type="button"
                      className="btn link small"
                      onClick={() => {
                        fitted.current = false;
                        sim.current.clear();
                        setShowAll((v) => !v);
                      }}
                    >
                      {showAll ? "Show fewer" : `Show all ${mapGraph!.nodes.length - 1} records`}
                    </button>
                  ) : null}
                  <GraphControls
                    zoomReadoutRef={zoomReadoutRef}
                    onZoomOut={() => zoomBy(1 / ZOOM_STEP)}
                    onZoomIn={() => zoomBy(ZOOM_STEP)}
                    onFit={() => fitNow(true)}
                    onOrganize={organize}
                    onToggleFullscreen={() => setFullscreen((f) => !f)}
                    fullscreen={fullscreen}
                    canOrganize={drawnNodes.length >= 3}
                  />
                </div>
              </div>

              {selectedNode ? (
                <NodeInspector
                  node={selectedNode}
                  // The bill's own list is the map's; a member's lists every link, drawn or not.
                  edges={selectedNode.key === centerKey ? mapGraph!.edges : filteredGraph.edges}
                  nodeByKey={nodeByKey}
                  isCenter={selectedNode.key === centerKey}
                  pinned={pinned.has(selectedNode.key)}
                  expanded={expandedIds.has(selectedNode.key)}
                  loading={loadingKeys.has(selectedNode.key)}
                  asOf={graph.asOf}
                  onCenter={() => void loadEntity({ kind: selectedNode.kind, id: selectedNode.id, label: selectedNode.label })}
                  onExpand={() => void expandNode(selectedNode)}
                  onCollapse={() => collapseNode(selectedNode)}
                  onPin={() => holdPin(selectedNode.key)}
                  onUnpin={() => unpinNode(selectedNode.key)}
                />
              ) : null}
            </div>
          ) : null}

          <div className="conn-under">
            {isCanvasMode ? (
              <p className="conn-legend">
                {drawnNodes.some((n) => n.kind === "bill") ? (
                  <span className="conn-legend-item">
                    <span className="conn-legend-dot" style={{ background: "var(--s2)" }} />Bill
                  </span>
                ) : null}
                {drawnNodes.some((n) => n.kind === "person") ? (
                  <span className="conn-legend-item">
                    <span className="conn-legend-dot" style={{ background: "var(--dem)" }} />
                    <span className="conn-legend-dot" style={{ background: "var(--rep)" }} />
                    <span className="conn-legend-dot" style={{ background: "var(--ind)" }} />
                    Legislator <span className="conn-legend-note">(blue Democrat, red Republican, gray other)</span>
                  </span>
                ) : null}
                {drawnNodes.some((n) => n.kind === "committee") ? (
                  <span className="conn-legend-item">
                    <span className="conn-legend-dot" style={{ background: "var(--muted)" }} />Committee
                  </span>
                ) : null}
                {drawnNodes.some((n) => n.kind === "statute") ? (
                  <span className="conn-legend-item">
                    <span className="conn-legend-dot" style={{ background: "var(--s3)" }} />Statute
                  </span>
                ) : null}
                {NEW_KIND_LEGEND.filter((k) => drawnNodes.some((n) => n.kind === k.kind && (!k.ruleType || (n.ruleType ?? "rulemaking") === k.ruleType))).map((k) => {
                  const shape = connectionNodeShape({ kind: k.kind });
                  return (
                    <span key={k.label} className="conn-legend-item">
                      <svg className="conn-legend-shape" data-shape={shape} width="12" height="12" viewBox="0 0 12 12" aria-hidden="true">
                        <path
                          d={nodeShapeSvgPath(shape)}
                          style={k.hollow ? { fill: "none", stroke: k.color, strokeWidth: 1.6 } : { fill: k.color }}
                        />
                      </svg>
                      {k.label}
                    </span>
                  );
                })}
                {KIND_ORDER.filter((k) => drawnKinds.has(k)).map((k) => (
                  <span key={k} className="conn-legend-item" data-line={k}>
                    <EdgeSwatch kind={k} className="conn-legend-line" />
                    {EDGE_KIND_LABELS[k]}
                  </span>
                ))}
                {has("similar", "policy_same", "policy_opposing", "cosponsor_overlap") ? (
                  <span className="conn-legend-note">Number on a line: similarity or bills in common.</span>
                ) : null}
                {has("votes_with") ? (
                  <span className="conn-legend-note">
                    Percent on a line: contested votes where both voted Aye or both voted Nay. Voting alike does not say they agree.
                  </span>
                ) : null}
                {has("lobbied", "testified") ? (
                  <span className="conn-legend-note">
                    On a lobbying line, the number is filings{drawn?.edges.some((e) => e.filingNoun) ? ", or declarations in Iowa" : ""}. A sign-in line is navy when the organization signed in pro, amber when con.{" "}
                    {lobbyLineNote(drawn?.edges ?? [])}
                  </span>
                ) : null}
              </p>
            ) : null}
            {graph.rollCalls?.length || graph.voteNotes?.length ? (
              <div className="note conn-votes-note">
                {graph.voteNotes?.length ? <p>{graph.voteNotes.join(" ")}</p> : null}
                <VoteList votes={graph.rollCalls} />
                {graph.otherVotes ? (
                  <p>
                    {CONNECTIONS_COPY.leftOut(graph.otherVotes.text)}{" "}
                    <Link href={graph.otherVotes.href} prefetch={false}>{CONNECTIONS_COPY.everyVote}</Link>
                  </p>
                ) : null}
              </div>
            ) : null}
            {graph.notes?.length ? (
              <p className="note conn-notes" role="status">
                {graph.notes.join(" ")}
                {graph.noteLinks?.map((l) => (
                  <span key={l.href}>
                    {" "}
                    <Link href={l.href} prefetch={false}>{l.label}</Link>.
                  </span>
                ))}
              </p>
            ) : null}
            <SourceLine
              sources={[{ adapter: SOURCE_ADAPTER, asOf: graph.asOf }, ...(graph.sources ?? [])]}
              timeZone={ACROSS_LEGISLATURES_ZONE}
            />
            <div className="conn-toolbar-row">
              <details className="conn-filter-links">
                <summary>Filter links</summary>
                <GlideGroup items=".conn-chip" className="conn-filters" role="group" aria-label="Connection types">
                  {EDGE_GROUPS.filter((g) => !g.optional || (groupCounts.get(g.id) ?? 0) > 0).map((g) => {
                    const count = groupCounts.get(g.id) ?? 0;
                    const on = g.kinds.filter((k) => shownKinds.has(k));
                    const present = g.kinds.filter((k) => graph.edges.some((e) => e.kind === k));
                    const active = on.length > 0;
                    const part = active && present.some((k) => !shownKinds.has(k));
                    return (
                      <button
                        key={g.id}
                        type="button"
                        className={active ? "conn-chip on" : "conn-chip"}
                        hidden={count === 0}
                        aria-pressed={part ? "mixed" : active}
                        onClick={() => toggleKinds(g.kinds, !active)}
                      >
                        <EdgeSwatch kind={g.swatchKind} className="conn-chip-swatch" />
                        <span className="conn-chip-label">{g.label}</span>
                        <span className="conn-chip-count">{count}</span>
                        <span className="conn-chip-check" aria-hidden="true">{part ? "–" : "✓"}</span>
                      </button>
                    );
                  })}
                </GlideGroup>
              </details>
              {scopeAvailable ? (
                <div className="seg" role="group" aria-label="Scope">
                  <SegThumb />
                  <button type="button" aria-pressed={scope === "state"} onClick={() => changeScope("state")}>
                    This state
                  </button>
                  <button type="button" aria-pressed={scope === "all"} onClick={() => changeScope("all")}>
                    All states
                  </button>
                </div>
              ) : null}
            </div>
            {trail.length > 1 ? (
              <nav className="conn-trail" aria-label="Exploration trail">
                {trail.map((t, idx) => (
                  <button key={`${t.kind}:${t.id}:${idx}`} type="button" className="btn link small" onClick={() => void loadEntity(t, false)}>
                    {t.label}
                  </button>
                ))}
              </nav>
            ) : null}
            <p className="note law-web-help" role="status">
              {isCanvasMode ? (
                <span className="conn-canvas-help">
                  Drag a record to place it, drag the background to pan, scroll to zoom, click to expand, double-click to open.
                </span>
              ) : null}
              {loadingKeys.size > 0 ? " Loading connections…" : ""}
              {graph.capped
                ? ` +${graph.omitted} more records not shown (showing ${CONNECTION_NODE_CAP}${graph.byKind ? `: ${omittedByKindText(graph.byKind)} left out` : ""}).`
                : ""}
              {moreShown.length ? ` ${moreNote(moreShown, graph.center.key)}` : ""}
              {leftOut ? ` ${inView ? `In this view: ${inView}. ` : ""}Not in this view: ${leftOut}.` : ""}
              {errorNote ? ` ${errorNote}` : ""}
            </p>
          </div>

          <div className="conn-table">
            <div className="conn-table-head">
              <span className="conn-table-count">
                {tableRows.length === 0
                  ? emptyMessage
                  : `${tableRows.length} connection${tableRows.length === 1 ? "" : "s"}`}
              </span>
              <PanelSource asOf={graph.asOf} />
            </div>
            <div className="scroll-x conn-table-wrap">
              <table className="t stack">
                <thead>
                  <tr>
                    <th>From</th>
                    <th>Connected record</th>
                    <th>Type</th>
                    <th>Relationship &amp; metrics</th>
                    <th>Actions</th>
                  </tr>
                </thead>
                <tbody>
                  {pageRows.length === 0 ? (
                    <tr><td colSpan={5} className="muted">{emptyMessage}</td></tr>
                  ) : (
                    pageRows.flatMap(({ group, edge: e, from, to }, i) => {
                      const source = nodeByKey.get(from);
                      const target = nodeByKey.get(to);
                      if (!target) return [];
                      const heading =
                        i === 0 || pageRows[i - 1]!.group !== group ? (
                          <tr key={`group-${group.id}`} className="conn-group-row">
                            <th colSpan={5} scope="rowgroup">{group.label}</th>
                          </tr>
                        ) : null;
                      return [
                        heading,
                        <tr key={`${e.from}-${e.to}-${e.kind}`}>
                          <td className={from === centerKey ? "conn-from-center" : undefined}>
                            {source ? <Link href={source.href} prefetch={false}>{source.label}</Link> : from}
                          </td>
                          <td data-label="Connected record">
                            <Link href={target.href} prefetch={false}>{target.label}</Link>
                            <div className="note">{target.sublabel}</div>
                          </td>
                          <td data-label="Type">{nodeKindLabel(target)}</td>
                          <td data-label="Relationship & metrics">
                            {e.label}
                            <ProofLink proof={e.proof} />
                            {e.detail ? <div className="note">{e.detail}</div> : null}
                            <VoteList votes={e.votes} />
                          </td>
                          <td data-label="">
                            <button
                              type="button"
                              className="btn link small"
                              onClick={() => void loadEntity({ kind: target.kind, id: target.id, label: target.label })}
                            >
                              Explore
                            </button>
                          </td>
                        </tr>,
                      ];
                    })
                  )}
                </tbody>
              </table>
            </div>
            {pageCount > 1 ? (
              <div className="conn-pager" ref={tablePager}>
                <button type="button" className="btn small" disabled={page === 0} onClick={() => turnTable(page - 1)}>
                  Previous
                </button>
                <span className="note">Page {page + 1} of {pageCount}</span>
                <button
                  type="button"
                  className="btn small"
                  disabled={page >= pageCount - 1}
                  onClick={() => turnTable(page + 1)}
                >
                  Next
                </button>
              </div>
            ) : null}
          </div>
        </>
      ) : (
        <p className="note">
          Pick any bill, legislator, committee, statute, organization, lobbyist, rule, or agency above to map its similarities,
          policy direction, co-sponsorship overlap, statutory links, votes, lobbying, sign-ins, and rules — or pick two records to trace
          how they connect.
        </p>
      )}
    </div>
  );
}
