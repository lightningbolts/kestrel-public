// K-434: the site's stylesheet resolved for one window width, so a test can ask what a selector's
// declarations are at 375 or 1,280 px. It reads plain rules and @media blocks with min-width,
// max-width, scripting, and prefers-color-scheme; any other condition (print, hover) does not apply.
import { siteCss } from "./k377-css";

export type Env = { width: number; dark?: boolean };

type Rule = { selectors: string[]; decls: Map<string, string> };

function stripComments(css: string): string {
  return css.replace(/\/\*[\s\S]*?\*\//g, "");
}

/** Splits a selector list at its top-level commas, leaving those inside :is() and :not() alone. */
function splitSelectors(prelude: string): string[] {
  const out: string[] = [];
  let depth = 0;
  let start = 0;
  for (let i = 0; i < prelude.length; i++) {
    const ch = prelude[i];
    if (ch === "(") depth++;
    else if (ch === ")") depth--;
    else if (ch === "," && depth === 0) {
      out.push(prelude.slice(start, i).trim());
      start = i + 1;
    }
  }
  out.push(prelude.slice(start).trim());
  return out;
}

function mediaApplies(query: string, env: Env): boolean {
  // A comma is "or"; each part is "and"-joined features.
  return query.split(",").some((part) => {
    const q = part.trim();
    if (/^(only\s+)?print\b/.test(q)) return false;
    const features = [...q.matchAll(/\(([^)]+)\)/g)].map((m) => m[1]!.trim());
    if (features.length === 0) return q === "" || /^(only\s+)?(screen|all)\b/.test(q);
    return features.every((f) => {
      const [name, value] = f.split(":").map((s) => s.trim());
      if (name === "max-width") return env.width <= parseFloat(value!);
      if (name === "min-width") return env.width >= parseFloat(value!);
      if (name === "scripting") return value === "enabled";
      if (name === "prefers-color-scheme") return (value === "dark") === Boolean(env.dark);
      if (name === "prefers-reduced-motion") return false;
      return false;
    });
  });
}

function parseDecls(body: string): Map<string, string> {
  const out = new Map<string, string>();
  for (const d of body.split(";")) {
    const i = d.indexOf(":");
    if (i < 0) continue;
    const name = d.slice(0, i).trim();
    const value = d.slice(i + 1).trim();
    if (name) out.set(name, value);
  }
  return out;
}

/** The rules that apply at `env`, in source order. */
export function rulesAt(env: Env, css: string = siteCss()): Rule[] {
  const src = stripComments(css);
  const rules: Rule[] = [];
  const walk = (text: string, applies: boolean) => {
    let i = 0;
    while (i < text.length) {
      const open = text.indexOf("{", i);
      if (open < 0) break;
      const prelude = text.slice(i, open).trim();
      // Find the matching close brace.
      let depth = 1;
      let j = open + 1;
      while (j < text.length && depth > 0) {
        if (text[j] === "{") depth++;
        else if (text[j] === "}") depth--;
        j++;
      }
      const body = text.slice(open + 1, j - 1);
      if (prelude.startsWith("@media")) {
        walk(body, applies && mediaApplies(prelude.slice(6).trim(), env));
      } else if (prelude.startsWith("@supports")) {
        walk(body, false);
      } else if (prelude.startsWith("@")) {
        // @keyframes, @font-face and the like hold no element rules.
      } else if (applies) {
        rules.push({ selectors: splitSelectors(prelude), decls: parseDecls(body) });
      }
      i = j;
    }
  };
  walk(src, true);
  return rules;
}

/** The last value each property takes in rules whose selector list holds exactly `selector`. */
export function declsFor(selector: string, env: Env, css?: string): Map<string, string> {
  const out = new Map<string, string>();
  for (const r of rulesAt(env, css)) {
    if (!r.selectors.includes(selector)) continue;
    for (const [k, v] of r.decls) out.set(k, v);
  }
  return out;
}

/** A custom property's value at `env`, from rules on :root or html (with or without :has). */
export function tokenAt(name: string, env: Env, css?: string): string | undefined {
  let value: string | undefined;
  for (const r of rulesAt(env, css)) {
    // A rule for a theme forced by the switch (:root[data-theme="dark"]) is not the device's.
    const root = (s: string) => /^(:root|html)(:|$)/.test(s) || /^(:root|html):(not|has)\(/.test(s);
    if (!r.selectors.some(root)) continue;
    const v = r.decls.get(name);
    if (v !== undefined) value = v;
  }
  return value;
}
