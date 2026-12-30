// Stores each value of the inlined client reference manifests once (K-970, decision 0867). Run after
// `opennextjs-cloudflare build`, with the other build steps.
//
// Workers cannot read files, so OpenNext writes every page's client reference manifest into
// handler.mjs as object literals. Each one lists the client modules of the whole app under their
// full paths: 129 pages held 20,511 entries, of which 743 were distinct. Gzip looks back only
// 32 KB, so it cannot remove the repeats. This replaces the literals with one table of distinct
// values, and builds a page's manifest from it the first time Next asks for that page.
//
// Every rebuilt value is compared with the original here. A mismatch, or a shape this does not
// know (after a Next or OpenNext upgrade), fails the build.
import { readFileSync, writeFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { runInNewContext } from "node:vm";

const FN = "function evalManifest(";
const READER_END = "return __kmBuilt[i]=o}";
const VAR = "v[0-9a-f]{3,}";

/** The table: strings, numbers and booleans as they are; `[0, ...]` an array; `[1, keys, ...]` an object. */
export function encode(values) {
  const nodes = [];
  const seen = new Map();
  const add = (node) => {
    const key = JSON.stringify(node);
    if (!seen.has(key)) seen.set(key, nodes.push(node) - 1);
    return seen.get(key);
  };
  const walk = (value) => {
    if (typeof value === "string" || typeof value === "boolean" || value === null) return add(value);
    if (typeof value === "number" && Number.isFinite(value)) return add(value);
    if (Array.isArray(value)) return add([0, ...value.map(walk)]);
    if (typeof value === "object" && value !== null) {
      return add([1, add([0, ...Object.keys(value).map(add)]), ...Object.values(value).map(walk)]);
    }
    throw new Error(`a manifest holds a ${typeof value}, which the table cannot store`);
  };
  return { nodes, roots: values.map(walk) };
}

/** The code that reads the table. The table is parsed, and each value built, on first use. */
function reader(nodes) {
  return (
    `var __kmNodes,__kmBuilt=[];function __kmGet(i){` +
    `__kmNodes||(__kmNodes=JSON.parse(${JSON.stringify(JSON.stringify(nodes))}));` +
    `if(i in __kmBuilt)return __kmBuilt[i];` +
    `let n=__kmNodes[i],o=n;` +
    `if(Array.isArray(n)){if(n[0]===0)o=n.slice(1).map(__kmGet);` +
    `else{o={};let k=__kmGet(n[1]);for(let j=0;j<k.length;j++)o[k[j]]=__kmGet(n[j+2])}}` +
    READER_END
  );
}

/** The handler's source with the manifest literals replaced by the table. */
export function dedupeManifests(source) {
  const end = source.indexOf(FN);
  if (end < 0 || source.indexOf(FN, end + 1) >= 0) {
    throw new Error("evalManifest not found once in handler.mjs; update scripts/dedupe-manifests.mjs");
  }
  if (source.slice(0, end).endsWith(READER_END)) return source; // already done: running twice is safe
  // OpenNext declares the shared values in one `var` statement right before evalManifest.
  const before = source.slice(0, end);
  const start = [...before.matchAll(new RegExp(`(?<=[;}])\\s*var ${VAR}\\s*=`, "g"))].at(-1)?.index;
  if (start === undefined) throw new Error("no manifest values before evalManifest in handler.mjs");
  const statement = source.slice(start, end);

  const refs = new RegExp(`\\b(clientModules|entryCSSFiles|ssrModuleMapping|rscModuleMapping|edgeRscModuleMapping)(\\s*:\\s*)(${VAR})\\b`, "g");
  const context = {};
  runInNewContext(statement, context);
  const names = Object.keys(context);
  const declared = new Set(names);

  const length = functionLength(source.slice(end));
  const body = source.slice(end, end + length);
  const rest = source.slice(end + length);
  const used = [...new Set([...body.matchAll(refs)].map((m) => m[3]).filter((n) => declared.has(n)))];
  if (used.length === 0) throw new Error("evalManifest uses no declared value; update scripts/dedupe-manifests.mjs");
  const { nodes, roots } = encode(used.map((n) => context[n]));
  const at = new Map(used.map((n, i) => [n, roots[i]]));
  const rewritten = body.replace(refs, (all, key, colon, name) => (at.has(name) ? `${key}${colon}__kmGet(${at.get(name)})` : all));

  // A value used anywhere else, in this function or the rest of the script, would now be undeclared.
  for (const part of [source.slice(0, start), rewritten, rest]) {
    for (const [name] of part.matchAll(new RegExp(`(?<![\\w$."'-])${VAR}(?![\\w$"'-])`, "g"))) {
      if (declared.has(name)) throw new Error(`manifest value ${name} is used in a way scripts/dedupe-manifests.mjs does not know`);
    }
  }
  const code = reader(nodes);
  const get = runInNewContext(`${code};__kmGet`, {});
  for (const name of used) {
    if (JSON.stringify(get(at.get(name))) !== JSON.stringify(context[name])) throw new Error(`manifest value ${name} does not rebuild to the original`);
  }
  return `${source.slice(0, start)}${code}${rewritten}${rest}`;
}

/** Where the function at the start of `code` ends, reading past strings. */
function functionLength(code) {
  let depth = 0;
  let quote = "";
  for (let i = 0; i < code.length; i++) {
    const ch = code[i];
    if (quote) {
      if (ch === "\\") i++;
      else if (ch === quote) quote = "";
    } else if (ch === '"' || ch === "'" || ch === "`") quote = ch;
    else if (ch === "{") depth++;
    else if (ch === "}" && --depth === 0) return i + 1;
  }
  throw new Error("evalManifest does not end");
}

if (process.argv[1] === fileURLToPath(import.meta.url)) {
  const file = process.argv[2] ?? ".open-next/server-functions/default/apps/web/handler.mjs";
  const source = readFileSync(file, "utf8");
  const out = dedupeManifests(source);
  writeFileSync(file, out);
  console.log(`manifests stored once: ${file} ${source.length} to ${out.length} characters`);
}
