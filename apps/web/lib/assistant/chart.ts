// Charts the assistant draws in the chat (K-1071, decision 0935). The model names a result handle and
// its columns, or copies rows out of a small result; Kestrel builds the chart from the rows the tool
// returned (chartBuild.ts), so a figure the model made up cannot be drawn. A chart is plain data: a
// kind, a title, and rows. It never holds code or HTML, and `chartOf` reads it again the same way
// from the wire and from a saved chat.
import { TOPIC_PLACES } from "@/lib/topicAlertKinds";
import { BLANK } from "@/lib/topics/blank";
import { isPlainObject } from "./handles";

export const CHART_KINDS = ["bar", "line", "map", "table"] as const;
export type ChartKind = (typeof CHART_KINDS)[number];

export type ChartRow = {
  label: string;
  /** The figure, or null when the value is a word. */
  value: number | null;
  /** The value as words: an answer on a map, a cell in a table. */
  text?: string;
  series?: string;
  /** A Kestrel page a tool returned. */
  href?: string;
};

export type ChatChart = {
  id: string;
  kind: ChartKind;
  title: string;
  /** What the figures count: "bills", "dollars". */
  unit: string;
  rows: ChartRow[];
  /** A map of answers: its answers from least to most. */
  order?: string[];
  /** The answers in `order` are different kinds, none more than another (K-1183). */
  kinds?: true;
  /** The day the records were read, as yyyy-mm-dd. */
  asOf: string;
  /** The tool returned more rows than it could hold, so the chart covers only the first of them. */
  partial?: boolean;
  /** What the reader must know about the source: that an AI model read the laws. */
  note?: string;
};

export const MAX_CHARTS = 6;
export const MAX_ROWS: Record<ChartKind, number> = { bar: 40, line: 400, map: 60, table: 100 };
export const MAX_SERIES = 4;
/** The map's shades: a pale one for the least and four steps up. */
export const MAX_ANSWERS = 6;
/** The value of a state nobody checked. It is drawn apart from the scale, never as its lowest step. */
export const NOT_READ = "Not read";
const BLANKS = new Set<string>([NOT_READ, ...Object.values(BLANK)]);
/** Whether a value says a state has no answer, for whatever reason: never a step or a kind of answer (K-1185). */
export const isBlank = (text: string | undefined): boolean => text !== undefined && BLANKS.has(text);

/** A value as one short line. */
export const words = (value: unknown, max = 160): string =>
  typeof value === "string" ? value.replace(/\s+/g, " ").trim().slice(0, max) : typeof value === "number" || typeof value === "boolean" ? String(value) : "";

const ABBR_BY_NAME = new Map(Object.entries(TOPIC_PLACES).map(([abbr, name]) => [name.toLowerCase(), abbr]));
/** The state a label names, by its name or its two letters. Congress is not on a map of the states. */
export function stateOf(label: string): string | null {
  const key = label.trim().toLowerCase();
  const abbr = Object.hasOwn(TOPIC_PLACES, key) ? key : ABBR_BY_NAME.get(key);
  return abbr && abbr !== "us" ? abbr : null;
}

/** A chart from the wire or a saved chat, or null. Unknown shapes are dropped, never drawn. */
export function chartOf(value: unknown): ChatChart | null {
  if (!isPlainObject(value) || !Array.isArray(value.rows)) return null;
  const kind = CHART_KINDS.find((k) => k === value.kind);
  const [id, title, asOf] = [words(value.id), words(value.title), words(value.asOf, 10)];
  if (!kind || !id || !title || !/^\d{4}-\d{2}-\d{2}$/.test(asOf)) return null;
  const rows: ChartRow[] = [];
  for (const row of value.rows.slice(0, MAX_ROWS.line)) {
    if (!isPlainObject(row) || typeof row.label !== "string") return null;
    const n = typeof row.value === "number" && Number.isFinite(row.value) ? row.value : null;
    const href = typeof row.href === "string" && /^\/(?![/\\])/.test(row.href) ? row.href : undefined;
    rows.push({
      label: words(row.label), value: n,
      ...(typeof row.text === "string" ? { text: words(row.text) } : {}),
      ...(typeof row.series === "string" ? { series: words(row.series, 60) } : {}),
      ...(href ? { href } : {}),
    });
  }
  if (rows.length === 0 || ((kind === "bar" || kind === "line") && rows.some((row) => row.value === null))) return null;
  const order = Array.isArray(value.order) ? value.order.map((v) => words(v)).filter(Boolean).slice(0, MAX_ANSWERS) : undefined;
  return { id, kind, title, unit: words(value.unit, 40), rows, asOf, ...(order?.length ? { order } : {}), ...(order?.length && value.kinds === true ? { kinds: true as const } : {}), ...(value.partial === true ? { partial: true } : {}), ...(words(value.note, 300) ? { note: words(value.note, 300) } : {}) };
}

export function chartsOf(value: unknown): ChatChart[] {
  return Array.isArray(value) ? value.slice(0, MAX_CHARTS).map(chartOf).filter((c): c is ChatChart => c !== null) : [];
}

/** The chart as a Markdown table, for a downloaded chat. */
export function chartMarkdown(chart: ChatChart): string {
  const cell = (text: string) => text.replace(/\|/g, "\\|");
  const series = chart.rows.some((row) => row.series);
  const head = ["", ...(series ? ["Series"] : []), chart.unit || "Value"];
  const line = (cells: string[]) => `| ${cells.map(cell).join(" | ")} |`;
  return [
    `**${chart.title}** (Kestrel, ${chart.asOf})`, "",
    line(head), `|${head.map(() => " --- |").join("")}`,
    ...chart.rows.map((row) => line([row.label, ...(series ? [row.series ?? ""] : []), row.text ?? String(row.value ?? "")])),
  ].join("\n");
}

