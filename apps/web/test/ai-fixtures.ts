// A fetch that answers with a recorded provider fixture (test/fixtures/ai, K-700), in small pieces
// so the stream readers see events split across chunks. Records every call it gets, so a test can
// check what was sent and how often. Never touches the network (AGENTS.md rule 14).
import { readFileSync } from "node:fs";
import { join } from "node:path";

export function fixture(name: string): string {
  return readFileSync(join(__dirname, "fixtures", "ai", name), "utf8");
}

export type Call = { url: string; headers: Record<string, string>; body: Record<string, unknown> };

/** A stream of `text` in chunks of `size` bytes, optionally after `delayMs`. */
export function chunked(text: string, size = 7, delayMs = 0): ReadableStream<Uint8Array> {
  const bytes = new TextEncoder().encode(text);
  let at = 0;
  return new ReadableStream({
    async pull(c) {
      if (at === 0 && delayMs) await new Promise((r) => setTimeout(r, delayMs));
      if (at >= bytes.length) return c.close();
      c.enqueue(bytes.slice(at, at + size));
      at += size;
    },
  });
}

export function fakeFetch(
  answer: { status?: number; file: string; delayMs?: number } | ((call: Call) => { status?: number; file: string; delayMs?: number }),
): typeof fetch & { calls: Call[] } {
  const calls: Call[] = [];
  const f = (async (input: RequestInfo | URL, init?: RequestInit) => {
    const headers: Record<string, string> = {};
    new Headers(init?.headers).forEach((v, k) => (headers[k] = v));
    const call: Call = { url: String(input), headers, body: JSON.parse(String(init?.body ?? "{}")) };
    calls.push(call);
    const a = typeof answer === "function" ? answer(call) : answer;
    const status = a.status ?? 200;
    const type = a.file.endsWith(".sse") ? "text/event-stream" : "application/json";
    return new Response(chunked(fixture(a.file), 7, a.delayMs ?? 0), { status, headers: { "content-type": type } });
  }) as typeof fetch & { calls: Call[] };
  f.calls = calls;
  return f;
}
