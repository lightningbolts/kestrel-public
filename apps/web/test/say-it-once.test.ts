// Guard for the say-it-once and container rules (design spec sections 4 and 10, decision 0052).
// It scans every .tsx file under app and components for filler phrases, for a box that holds only
// a note, and for a box written inside another box in the same file. The nesting check reads the
// Prettier layout: an element's closing tag sits at the indent of its opening tag.
import { readdirSync, readFileSync, statSync } from "node:fs";
import { join, relative } from "node:path";
import { describe, expect, it } from "vitest";

const ROOT = join(__dirname, "..");

function walk(dir: string): string[] {
  return readdirSync(dir).flatMap((name) => {
    const full = join(dir, name);
    return statSync(full).isDirectory() ? walk(full) : [full];
  });
}

const files = ["app", "components"]
  .flatMap((d) => walk(join(ROOT, d)))
  .filter((f) => f.endsWith(".tsx"))
  .map((f) => ({ rel: relative(ROOT, f), text: readFileSync(f, "utf8") }));

const FILLER = [
  /\bhere you can/i,
  /below is a list/i,
  /this (section|page|panel) (shows|lists|displays)/i,
  /use this page to/i,
  /welcome to/i,
  /simply /i,
  /easily /i,
];

/** The class list of a string-literal className on an opening tag, or null. */
function classesOf(line: string): string[] | null {
  const m = /className="([^"]*)"/.exec(line);
  return m ? (m[1] ?? "").split(/\s+/) : null;
}

/** Each opening tag with the class "box", and the line range up to its closing tag. */
function nestedBoxes(text: string): string[] {
  const lines = text.split("\n");
  const found: string[] = [];
  lines.forEach((line, i) => {
    const open = /^(\s*)<([A-Za-z][\w.]*)\b/.exec(line);
    if (!open || !classesOf(line)?.includes("box")) return;
    const [, indent = "", tag = ""] = open;
    // A tag that closes on its own line, or is self-closing, holds no other box.
    if (new RegExp(`</${tag}>|/>\\s*$`).test(line)) return;
    for (let j = i + 1; j < lines.length; j++) {
      const inner = lines[j] ?? "";
      if (inner.startsWith(`${indent}</${tag}>`)) break;
      if (classesOf(inner)?.includes("box")) found.push(`line ${j + 1} inside line ${i + 1}`);
    }
  });
  return found;
}

describe("say it once", () => {
  it("finds the files", () => {
    expect(files.length).toBeGreaterThan(50);
  });

  it.each(files.map((f) => [f.rel, f.text]))("%s has no filler phrases", (_rel, text) => {
    // Comments describe code to developers; only copy a reader can see is checked.
    const copy = text
      .split("\n")
      .filter((l) => !/^\s*(\/\/|\/\*|\*)/.test(l))
      .join("\n");
    const hits = FILLER.filter((re) => re.test(copy)).map(String);
    expect(hits).toEqual([]);
  });

  it.each(files.map((f) => [f.rel, f.text]))("%s boxes no note on its own", (_rel, text) => {
    const hits = text.split("\n").filter((l) => {
      const c = classesOf(l);
      return c?.includes("box") && c.includes("note");
    });
    expect(hits).toEqual([]);
  });

  it.each(files.map((f) => [f.rel, f.text]))("%s puts no box inside a box", (_rel, text) => {
    expect(nestedBoxes(text)).toEqual([]);
  });

  it("catches a nested box", () => {
    const sample = ['      <div className="box pad">', '        <div className="box">x</div>', "      </div>"].join("\n");
    expect(nestedBoxes(sample)).toEqual(["line 2 inside line 1"]);
  });

  it("passes sibling boxes", () => {
    const sample = ['      <div className="box pad">', "        x", "      </div>", '      <div className="box">y</div>'].join("\n");
    expect(nestedBoxes(sample)).toEqual([]);
  });
});
