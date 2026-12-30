"use client";
// A chart in the chat (K-1071, decision 0935). It draws one ChatChart: bars and tables as plain
// markup, a line as one SVG, and a map on the dashboards' own MapLibre map, loaded only when a chat
// holds one. Every chart carries its as-of date, and its figures as text for a screen reader.
import Link from "next/link";
import { useEffect, useMemo, useState, type ComponentProps, type ComponentType, type PointerEvent, type ReactNode } from "react";
import { SkeletonBody } from "@/components/Reveal";
import { useTilesUrl } from "@/components/assistant/AssistantProvider";
import { isBlank, stateOf, type ChartRow, type ChatChart } from "@/lib/assistant/chart";
import { formatCount, formatDate } from "@/lib/format";
import { TOPIC_PLACES } from "@/lib/topicAlertKinds";
import type { StateShape } from "@/components/topics/TopicStatesMap";

type MapProps = ComponentProps<typeof import("@/components/topics/TopicStatesMap").TopicStatesMap>;

/** The map, loaded only when a chat holds one, as AskAiMount loads its panel. */
function LateMap(props: MapProps) {
  const [View, setView] = useState<ComponentType<MapProps> | null>(null);
  useEffect(() => {
    let live = true;
    import("@/components/topics/TopicStatesMap").then(
      (m) => {
        if (live) setView(() => m.TopicStatesMap);
      },
      () => {
        // The map's code did not load (offline, a deploy in between): the placeholder stays, and the
        // chart's numbers are still below it.
      },
    );
    return () => {
      live = false;
    };
  }, []);
  if (View) return <View {...props} />;
  return (
    <SkeletonBody>
      <div className="kmap-frame sk" aria-hidden="true" />
    </SkeletonBody>
  );
}

/** Bars shown before the rest fold away. */
const BARS = 15;
const STEPS = ["s1", "s2", "s3", "s4"] as const;
/** The last is for states whose law gives several of five kinds (K-1208). */
const KINDS = ["k1", "k2", "k3", "k4", "k5", "s4"] as const;

const number = (value: number) => (Number.isInteger(value) ? formatCount(value) : value.toLocaleString("en-US", { maximumFractionDigits: 2 }));
const shown = (row: ChartRow) => row.text ?? (row.value === null ? "" : number(row.value));
const Name = ({ row }: { row: ChartRow }) => (row.href ? <Link href={row.href} prefetch={false}>{row.label}</Link> : <>{row.label}</>);

function Table({ chart }: { chart: ChatChart }) {
  const series = chart.rows.some((row) => row.series);
  const figures = chart.rows.every((row) => row.value !== null);
  return (
    <div className="chat-chart-table scroll-x" tabIndex={0} role="region" aria-label={`${chart.title}, as a table`}>
      <table className="t">
        <thead>
          <tr>
            <th scope="col">Name</th>
            {series ? <th scope="col">Series</th> : null}
            <th scope="col" className={figures ? "num" : undefined}>{chart.unit ? chart.unit[0]!.toUpperCase() + chart.unit.slice(1) : "Value"}</th>
          </tr>
        </thead>
        <tbody>
          {chart.rows.map((row, i) => (
            <tr key={i}>
              <td><Name row={row} /></td>
              {series ? <td>{row.series}</td> : null}
              <td className={figures ? "num" : undefined}>{shown(row)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

const Numbers = ({ chart }: { chart: ChatChart }) => (
  <details>
    <summary>Show the figures</summary>
    <Table chart={chart} />
  </details>
);

function Bars({ chart }: { chart: ChatChart }) {
  const max = Math.max(...chart.rows.map((row) => row.value ?? 0), 0);
  const list = (rows: ChartRow[]) => (
    <ul className="chat-bars">
      {rows.map((row, i) => (
        <li key={i}>
          <span className="chat-bars-name"><Name row={row} /></span>
          <span className="chat-bars-track" aria-hidden="true">{row.value ? <i style={{ width: `${(row.value / max) * 100}%` }} /> : null}</span>
          <span className="chat-bars-value">{shown(row)}</span>
        </li>
      ))}
    </ul>
  );
  const rest = chart.rows.slice(BARS);
  return (
    <>
      {list(chart.rows.slice(0, BARS))}
      {rest.length ? <details><summary>{`Show ${rest.length} more`}</summary>{list(rest)}</details> : null}
    </>
  );
}

/** A line's color and dash. Party colors belong to parties only (design spec). */
const LINES = [
  { stroke: "var(--map-s4)" },
  { stroke: "var(--map-s3)", strokeDasharray: "8 5" },
  { stroke: "var(--ink-2)", strokeDasharray: "2 5" },
  { stroke: "var(--map-line)", strokeDasharray: "12 4 2 4" },
];
function lineStyle(name: string, index: number) {
  if (/^(d|dem|democrats?|democratic)$/i.test(name)) return { stroke: "var(--dem)" };
  if (/^(r|rep|republicans?)$/i.test(name)) return { stroke: "var(--rep)" };
  return LINES[index % LINES.length]!;
}

/** The axis's top: the next 1, 2, 2.5, or 5 times a power of ten that holds every value. */
function topOf(max: number): number {
  if (max <= 0) return 1;
  const power = 10 ** Math.floor(Math.log10(max));
  return [1, 2, 2.5, 5, 10].map((n) => n * power).find((n) => n >= max)!;
}

const W = 600;
const H = 200;

function Line({ chart }: { chart: ChatChart }) {
  const [at, setAt] = useState<number | null>(null);
  const { labels, lines, top, bottom } = useMemo(() => {
    const xs = [...new Set(chart.rows.map((row) => row.label))];
    const names = [...new Set(chart.rows.map((row) => row.series ?? ""))];
    const values = chart.rows.map((row) => row.value!);
    return {
      labels: xs,
      lines: names.map((name) => ({ name, by: new Map(chart.rows.filter((row) => (row.series ?? "") === name).map((row) => [row.label, row.value!])) })),
      top: topOf(Math.max(...values, 0)),
      bottom: Math.min(...values) < 0 ? -topOf(-Math.min(...values)) : 0,
    };
  }, [chart]);
  const x = (i: number) => (i / (labels.length - 1)) * W;
  const y = (value: number) => H - ((value - bottom) / (top - bottom)) * H;
  const move = (e: PointerEvent<HTMLDivElement>) => {
    const box = e.currentTarget.getBoundingClientRect();
    setAt(Math.min(labels.length - 1, Math.max(0, Math.round(((e.clientX - box.left) / box.width) * (labels.length - 1)))));
  };
  // A series with a missing label breaks there: the gap is not a zero and is not drawn over.
  const path = (by: Map<string, number>) => {
    let pen = false;
    return labels.map((label, i) => {
      const value = by.get(label);
      if (value === undefined) { pen = false; return ""; }
      const mark = `${pen ? "L" : "M"}${x(i).toFixed(1)} ${y(value).toFixed(1)}`;
      const alone = !pen && by.get(labels[i + 1] ?? "") === undefined;
      pen = true;
      return alone ? `${mark}h0.01` : mark;
    }).join("");
  };
  const label = at === null ? null : labels[at]!;
  return (
    <>
      {lines.length > 1 ? (
        <ul className="chat-line-keys">
          {lines.map((line, i) => (
            <li key={line.name}>
              <svg width="28" height="8" aria-hidden="true"><path className="chat-line-path" d="M2 4H26" {...lineStyle(line.name, i)} /></svg>
              {line.name}
            </li>
          ))}
        </ul>
      ) : null}
      <div className="chat-line" aria-hidden="true">
        <div className="chat-line-y"><span>{number(top)}</span><span>{number((top + bottom) / 2)}</span><span>{number(bottom)}</span></div>
        <div className="chat-line-plot" onPointerMove={move} onPointerDown={move} onPointerLeave={() => setAt(null)}>
          <svg viewBox={`0 0 ${W} ${H}`} preserveAspectRatio="none">
            {[0, H / 2, H].map((v) => <path key={v} className="grid" d={`M0 ${v}H${W}`} vectorEffect="non-scaling-stroke" />)}
            {at === null ? null : <path className="at" d={`M${x(at)} 0V${H}`} vectorEffect="non-scaling-stroke" />}
            {lines.map((line, i) => <path key={line.name} className="chat-line-path" d={path(line.by)} vectorEffect="non-scaling-stroke" {...lineStyle(line.name, i)} />)}
          </svg>
        </div>
        <div className="chat-line-x"><span>{labels[0]}</span><span>{labels.at(-1)}</span></div>
      </div>
      <p className="chat-line-now" aria-hidden="true">
        {label === null ? "Point at the line to read a value." : `${label}: ${lines.map((l) => `${l.name ? `${l.name} ` : ""}${l.by.has(label) ? number(l.by.get(label)!) : "no figure"}`).join(", ")}${chart.unit ? ` ${chart.unit}` : ""}`}
      </p>
      <Numbers chart={chart} />
    </>
  );
}

/** At most four steps with about as many states in each, and zero apart from them. */
function steps(values: number[]): { lo: number; hi: number }[] {
  const some = values.filter((v) => v !== 0).toSorted((a, b) => a - b);
  const n = Math.min(STEPS.length, new Set(some).size);
  const out: { lo: number; hi: number }[] = [];
  let i = 0;
  for (let step = 0; step < n && i < some.length; step += 1) {
    let end = step === n - 1 ? some.length - 1 : Math.max(i, Math.ceil(((step + 1) * some.length) / n) - 1);
    while (end + 1 < some.length && some[end + 1] === some[end]) end += 1;
    out.push({ lo: some[i]!, hi: some[end]! });
    i = end + 1;
  }
  return out;
}

function StatesMap({ chart }: { chart: ChatChart }) {
  const tilesUrl = useTilesUrl();
  const { shapes, keys } = useMemo(() => {
    const by = new Map(chart.rows.map((row) => [stateOf(row.label), row]));
    const bins = chart.order ? [] : steps(chart.rows.map((row) => row.value ?? 0));
    const order = chart.order ?? [];
    // Answers fill the scale from the top, so the most is always the darkest.
    const answer = (value: string) => chart.kinds ? KINDS[order.indexOf(value)] ?? "none" : STEPS[order.indexOf(value) - (order.length - STEPS.length)] ?? "none";
    const shade = (row: ChartRow) => chart.order ? answer(shown(row)) : row.value === 0 ? "none" : STEPS[bins.findIndex((b) => row.value! <= b.hi) + STEPS.length - bins.length] ?? "none";
    const all: StateShape[] = Object.entries(TOPIC_PLACES).filter(([abbr]) => abbr !== "us" && (abbr !== "pr" || by.has("pr"))).map(([abbr, name]) => {
      const row = by.get(abbr);
      const unknown = !row || isBlank(row.text);
      return { abbr, name, value: row ? `${shown(row)}${row.value !== null && chart.unit ? ` ${chart.unit}` : ""}` : "Not in this result", shade: unknown ? "none" : shade(row), unknown, ...(row?.href ? { href: row.href } : {}) };
    });
    const swatch = (s: string) => (s === "none" ? "tile-empty" : `map-${s}`);
    const legend = chart.order
      ? (chart.kinds ? order : order.toReversed()).map((value) => ({ key: value, label: value as ReactNode, swatch: swatch(answer(value)) }))
      : [
          ...bins.map((b, i) => ({ key: String(i), label: (b.lo === b.hi ? number(b.lo) : `${number(b.lo)} to ${number(b.hi)}`) as ReactNode, swatch: swatch(STEPS[i + STEPS.length - bins.length]!) })).toReversed(),
          ...(chart.rows.some((row) => row.value === 0) ? [{ key: "zero", label: "0" as ReactNode, swatch: "tile-empty" }] : []),
        ];
    const missing = all.some((s) => s.unknown);
    const why = [...new Set(chart.rows.flatMap((row) => (isBlank(row.text) ? [row.text!] : [])))];
    return { shapes: all, keys: missing ? [...legend, { key: "none", label: why.length > 1 ? "No answer" : why[0] ?? "Not in this result", swatch: "topic-unread", noData: true }] : legend };
  }, [chart]);
  return (
    <>
      <LateMap tilesUrl={tilesUrl} states={shapes} title={chart.unit ? chart.unit[0]!.toUpperCase() + chart.unit.slice(1) : "Answer"} label={`${chart.title}, as a map`} keys={keys} keysBelow fallback={<Table chart={chart} />} />
      <Numbers chart={chart} />
    </>
  );
}

export function ChatChartView({ chart }: { chart: ChatChart }) {
  return (
    <figure className="chat-chart" data-chart={chart.kind}>
      <figcaption>{chart.title}</figcaption>
      {chart.kind === "bar" ? <Bars chart={chart} /> : chart.kind === "line" ? <Line chart={chart} /> : chart.kind === "map" ? <StatesMap chart={chart} /> : <Table chart={chart} />}
      <p className="source">
        {`Source: Kestrel records read ${formatDate(chart.asOf)}.${chart.note ? ` ${chart.note}` : ""}${chart.partial ? " The result was too long to hold, so this covers only its first rows." : ""}`}
      </p>
    </figure>
  );
}
