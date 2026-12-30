"use client";
// The amendment editor on the organization page (decision 0857): the same functions that write a
// workspace draft's language and redline (lib/amend), on one section of SB 6228. Nothing is saved.
import { useDeferredValue, useEffect, useMemo, useRef, useState } from "react";
import { diff } from "@/lib/amend/diff";
import { amendmentLines, type BaseSection, type PrintedLine } from "@/lib/amend/language";

const PRESETS = [
  { name: "Lower the rate", from: "0.25 percent", to: "0.1 percent" },
  { name: "Widen the radius", from: "25-mile radius from", to: "40-mile radius from" },
  { name: "Strike the island clause", from: " is the only pharmacy on an island,", to: "" },
];

export function AmendDemo({ section, lines, edited }: { section: BaseSection; lines: PrintedLine[]; edited: string }) {
  const [text, setText] = useState(edited);
  const shown = useDeferredValue(text);
  const redline = useRef<HTMLDivElement>(null);
  const language = useMemo(() => amendmentLines([section], lines, { [section.id]: shown }).map((l) => l.text), [section, lines, shown]);
  const segments = useMemo(() => diff(section.body, shown), [section, shown]);
  const changed = segments.some(([op]) => op !== "=");

  // Keep the first change in the redline's own view.
  useEffect(() => {
    const box = redline.current;
    const mark = box?.querySelector<HTMLElement>("ins, del");
    if (box && mark) box.scrollTop = mark.offsetTop - box.offsetTop - 70;
  }, [segments]);

  return (
    <div className="amend">
      <div>
        <label htmlFor="amend-t">Edit any words in this section</label>
        <textarea id="amend-t" spellCheck={false} rows={13} value={text} onChange={(e) => setText(e.target.value)} />
        <div className="amend-b">
          {PRESETS.map((p) => {
            const off = !text.includes(p.from);
            return (
              <button key={p.name} type="button" className="btn" aria-disabled={off} onClick={() => !off && setText(text.replace(p.from, p.to))}>
                {p.name}
              </button>
            );
          })}
          <button type="button" className="btn link" onClick={() => setText(section.body)}>
            Start over
          </button>
        </div>
      </div>
      <div>
        <h3 id="amend-o">Amendment language</h3>
        <ol className={language.length > 2 ? "amend-out many" : "amend-out"} aria-live="polite" aria-labelledby="amend-o">
          {changed && language.length ? language.map((l) => <li key={l}>{l}</li>) : <li>No edits yet.</li>}
        </ol>
        <h3 id="amend-r">Redline</h3>
        <div ref={redline} className="amend-red diffview" role="group" aria-labelledby="amend-r" tabIndex={0}>
          {segments.map(([op, words], i) => (op === "+" ? <ins key={i}>{words}</ins> : op === "-" ? <del key={i}>{words}</del> : <span key={i}>{words}</span>))}
        </div>
      </div>
    </div>
  );
}
