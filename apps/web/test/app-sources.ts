// Reads the app's own sources for the checks on controls (K-964, decision 0863; K-1031, decision 0902).
import { readdirSync } from "node:fs";
import { join, relative } from "node:path";

export const WEB = join(__dirname, "..");
/** The no-script stand-ins (decision 0067): the only native selects the site may render. */
const STAND_INS = new Set(["components/MenuSelect.tsx", "components/MultiMenuSelect.tsx"]);
const SKIP = new Set(["node_modules", ".next", ".open-next", "test", "e2e", "public", ".wrangler"]);

/** Every .ts and .tsx file of the app, relative to apps/web, outside the tests. */
export function appSources(dir = WEB): string[] {
  const out: string[] = [];
  for (const e of readdirSync(dir, { withFileTypes: true })) {
    if (e.name.startsWith(".") && e.name !== ".") continue;
    const p = join(dir, e.name);
    if (e.isDirectory()) {
      if (!SKIP.has(e.name)) out.push(...appSources(p));
    } else if (/\.tsx?$/.test(e.name) && !/\.d\.ts$/.test(e.name)) {
      out.push(relative(WEB, p));
    }
  }
  return out;
}

/** Comments out of the way, so a note that names `<select>` is not a control. */
export function code(text: string): string {
  return text.replace(/\/\*[\s\S]*?\*\//g, (m) => m.replace(/[^\n]/g, " ")).replace(/(^|[^:"'`\\])\/\/[^\n]*/g, (m, p: string) => p + " ".repeat(m.length - p.length));
}

/** The [start, end) spans of every <DatePick …>…</DatePick> in a file. */
function datePickSpans(text: string): [number, number][] {
  const spans: [number, number][] = [];
  const open = /<DatePick\b/g;
  for (let m = open.exec(text); m; m = open.exec(text)) {
    const end = text.indexOf("</DatePick>", m.index);
    if (end > 0) spans.push([m.index, end]);
  }
  return spans;
}

/** The stock controls one file's source holds, as "path: what" lines. */
export function stockControls(path: string, source: string): string[] {
  const text = code(source);
  const found: string[] = [];
  const tsx = path.endsWith(".tsx");
  if (tsx && !STAND_INS.has(path) && /<select\b/.test(text)) found.push(`${path}: <select>`);
  if (tsx && /<datalist\b/.test(text)) found.push(`${path}: <datalist>`);
  if (/createElement\(\s*["'`](select|datalist)["'`]/.test(text)) found.push(`${path}: createElement of a select or datalist`);
  if (/\b(window|globalThis|self)\.(alert|confirm|prompt)\s*\(/.test(text)) found.push(`${path}: the browser's alert, confirm or prompt`);
  if (tsx) {
    const spans = datePickSpans(text);
    const date = /type=(?:"date"|'date'|\{\s*["'`]date["'`]\s*\})/g;
    for (let m = date.exec(text); m; m = date.exec(text)) {
      const at = m.index;
      if (!spans.some(([a, b]) => at > a && at < b)) found.push(`${path}: a date field outside DatePick`);
    }
  }
  return found;
}
