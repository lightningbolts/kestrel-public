// A bill answer written from the whole text (K-1028, decision 0899): sent whole when it fits the
// model's window, else read in parts with notes on each and written from the notes. A provider that
// says the input is too long gets one fallback to parts half the size of what it refused; a second
// refusal fails the run. Parts run PART_CONCURRENCY at a time, stop starting when the reader
// cancels, and report "part N of M" as they start. The texts are slices of the one string read
// from the database; nothing here reads the database, hashes, or copies a text more than once.
import { renderPrompt, TEXT_PLACEHOLDER, COMPARE_PLACEHOLDER, type Preset, type RenderedPrompt } from "../presets";
import { ProviderError, type StreamEnd } from "../providers";
import { joinNotes, noteBudget, notesSystem, notesUser, PART_CONCURRENCY, splitText, type ReadPlan } from "../reading";

/** Bump when the way a bill is read changes; stored as params.read on every answer (decision 0899). */
export const READ_VERSION = 2;

export type CallArgs = { system: string; user: string; maxTokens: number };

/** What a writer may do: one streamed answer call, one collected notes call, report progress. */
export type WriteContext = {
  stream: (a: CallArgs) => AsyncGenerator<string, StreamEnd, void>;
  call: (a: CallArgs) => Promise<{ text: string; end: StreamEnd }>;
  progress: (part: number, parts: number) => void;
  /** Every part is read and the answer is being written from the notes. */
  writing: (parts: number) => void;
  signal: AbortSignal;
};

export type WriteEnd = StreamEnd & { params?: Record<string, unknown>; promptTemplate?: string };

export type Writer = (ctx: WriteContext) => AsyncGenerator<string, WriteEnd, void>;

export type BillDoc = { role: "current" | "earlier"; versionLabel: string; text: string };

export type BillRead = {
  preset: Preset;
  billLabel: string;
  current: BillDoc;
  earlier: BillDoc | null;
  facts: string | null;
  plan: ReadPlan;
  /** The tokens the final call has for its input once the answer's room is set aside. */
  freeTokens: number;
  params: { temperature: number; max_tokens: number };
};

const tooLong = (e: unknown) => e instanceof ProviderError && e.tooLong;

/** The final prompt, over the texts or over notes in their place. */
function finalPrompt(r: BillRead, text: string, earlier: string | null, notes: boolean): RenderedPrompt {
  return renderPrompt(r.preset, {
    billLabel: r.billLabel,
    versionLabel: r.current.versionLabel,
    text,
    compare: r.earlier && earlier !== null ? { versionLabel: r.earlier.versionLabel, text: earlier } : null,
    facts: r.facts,
    notes,
  });
}

/** What is stored as the prompt: the final prompt with placeholders and, for parts, the notes prompt. */
export function billTemplate(r: BillRead, parts: boolean): string {
  const final = finalPrompt(r, "", r.earlier ? "" : null, parts).template;
  if (!parts) return final;
  const user = notesUser({ billLabel: r.billLabel, versionLabel: r.current.versionLabel, role: "current", part: 1, parts: 1, text: TEXT_PLACEHOLDER, noteTokens: 0 })
    .replace(/part 1 of 1/g, "part {{N}} of {{M}}")
    .replace(/in at most \d+ words/, "in at most {{WORDS}} words");
  return `${final.replace(TEXT_PLACEHOLDER, "{{NOTES}}").replace(COMPARE_PLACEHOLDER, "{{EARLIER_NOTES}}")}\n\n---\n\nEach part was read first with:\n\n${notesSystem(r.preset)}\n\n---\n\n${user}`;
}

type Node = { doc: 0 | 1; text: string; note?: string; children?: Node[] };

function sum(a: number | null, b: number | null): number | null {
  return a === null && b === null ? null : (a ?? 0) + (b ?? 0);
}

/** The writer for one bill answer. */
export function billWriter(r: BillRead): Writer {
  return async function* write(ctx) {
    const docs = r.earlier ? [r.earlier, r.current] : [r.current];
    let plan = r.plan;
    let fallback: number | null = null;
    if (plan.mode === "whole") {
      const prompt = finalPrompt(r, r.current.text, r.earlier?.text ?? null, false);
      let sent = false;
      try {
        const s = ctx.stream({ system: prompt.system, user: prompt.user, maxTokens: r.params.max_tokens });
        let step = await s.next();
        while (!step.done) {
          sent = true;
          yield step.value;
          step = await s.next();
        }
        return { ...step.value, params: { ...r.params, read: READ_VERSION, parts: 1 } };
      } catch (error) {
        if (sent || !tooLong(error)) throw error;
      }
      fallback = Math.max(1, Math.floor(Math.max(...docs.map((d) => d.text.length)) / 2));
      plan = { mode: "parts", partChars: fallback, noteTokens: 0 };
    }

    // Parts: a tree, so a part refused as too long can be split in place and keep its order.
    const roots: Node[] = [];
    for (const [i, d] of docs.entries()) for (const text of splitText(d.text, plan.partChars)) roots.push({ doc: i as 0 | 1, text });
    const leaves = (nodes: readonly Node[]): Node[] => nodes.flatMap((n) => (n.children ? leaves(n.children) : [n]));
    const pending: Node[] = [...roots];
    let started = 0;
    let inputTokens: number | null = null;
    let outputTokens: number | null = null;
    let failed: unknown = null;
    const system = notesSystem(r.preset);

    const lane = async () => {
      while (pending.length > 0 && failed === null) {
        if (ctx.signal.aborted) throw new ProviderError("aborted");
        const node = pending.shift()!;
        const all = leaves(roots);
        const total = all.length;
        const docLeaves = all.filter((n) => n.doc === node.doc);
        started += 1;
        ctx.progress(Math.min(started, total), total);
        try {
          const got = await ctx.call({
            system,
            user: notesUser({
              billLabel: r.billLabel,
              versionLabel: docs[node.doc]!.versionLabel,
              role: docs[node.doc]!.role,
              part: docLeaves.indexOf(node) + 1,
              parts: docLeaves.length,
              text: node.text,
              noteTokens: noteBudget(r.freeTokens, total),
            }),
            maxTokens: noteBudget(r.freeTokens, total),
          });
          // An empty note would drop its part without a word: the answer would not be from the whole text.
          if (!got.text.trim()) throw new ProviderError("provider_error");
          node.note = got.text;
          inputTokens = sum(inputTokens, got.end.inputTokens);
          outputTokens = sum(outputTokens, got.end.outputTokens);
        } catch (error) {
          // One fallback: a refused part is split at half its size, once for the whole run.
          if (!tooLong(error) || (fallback !== null && node.text.length <= fallback) || node.text.length < 2) {
            failed ??= error;
            throw error;
          }
          fallback ??= Math.max(1, Math.floor(node.text.length / 2));
          node.children = splitText(node.text, fallback).map((text) => ({ doc: node.doc, text }));
          pending.unshift(...node.children);
          started -= 1;
        }
      }
    };
    const lanes = await Promise.allSettled(Array.from({ length: PART_CONCURRENCY }, lane));
    if (failed !== null) throw failed;
    const bad = lanes.find((l) => l.status === "rejected") as PromiseRejectedResult | undefined;
    if (bad) throw bad.reason;
    if (ctx.signal.aborted) throw new ProviderError("aborted");

    const all = leaves(roots);
    ctx.writing(all.length);
    const notesOf = (doc: 0 | 1) => joinNotes(all.filter((n) => n.doc === doc).map((n) => n.note ?? ""));
    const prompt = r.earlier ? finalPrompt(r, notesOf(1), notesOf(0), true) : finalPrompt(r, notesOf(0), null, true);
    const s = ctx.stream({ system: prompt.system, user: prompt.user, maxTokens: r.params.max_tokens });
    let step = await s.next();
    while (!step.done) {
      yield step.value;
      step = await s.next();
    }
    const end = step.value;
    return {
      ...end,
      inputTokens: sum(inputTokens, end.inputTokens),
      outputTokens: sum(outputTokens, end.outputTokens),
      params: { ...r.params, read: READ_VERSION, parts: all.length },
      promptTemplate: billTemplate(r, true),
    };
  };
}
