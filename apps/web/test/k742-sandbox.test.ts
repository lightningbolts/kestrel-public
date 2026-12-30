// K-742 (part 2): the run_code sandbox. The assistant's code runs in QuickJS on the reader's
// machine, with only a frozen `handles` global and a captured `console.log`. These tests call
// runCode directly (node environment); the Web Worker wrapper and the chat drawer are separate.
import { existsSync, readdirSync, readFileSync } from "node:fs";
import { dirname, extname, join, relative, resolve } from "node:path";
import { afterEach, beforeAll, describe, expect, it } from "vitest";
import { runCode } from "@/lib/assistant/sandbox/runCode";

const WEB_ROOT = join(__dirname, "..");

beforeAll(async () => {
  // Load the WebAssembly module once, so the later time-limit test measures QuickJS, not the load.
  const warm = await runCode({ code: "return 1;", inputs: {} });
  expect(warm.ok).toBe(true);
}, 30_000);

describe("runCode joins, ranks, and computes rates", () => {
  it("joins two handles on a key", async () => {
    const result = await runCode({
      code: `
        const city = new Map(handles.cities.map((row) => [row.id, row.city]));
        return handles.people.map((row) => ({
          id: row.id,
          name: row.name,
          city: city.get(row.id) ?? null,
        }));
      `,
      inputs: {
        people: [
          { id: 1, name: "Ann" },
          { id: 2, name: "Ben" },
          { id: 3, name: "Cara" },
        ],
        cities: [
          { id: 1, city: "Olympia" },
          { id: 3, city: "Spokane" },
        ],
      },
    });
    expect(result).toMatchObject({ ok: true, value: [
      { id: 1, name: "Ann", city: "Olympia" },
      { id: 2, name: "Ben", city: null },
      { id: 3, name: "Cara", city: "Spokane" },
    ] });
  });

  it("ranks rows without mutating the input", async () => {
    const rows = [
      { id: "a", votes: 4 },
      { id: "b", votes: 9 },
      { id: "c", votes: 1 },
    ];
    const result = await runCode({
      code: "return handles.rows.slice().sort((x, y) => y.votes - x.votes).map((row) => row.id);",
      inputs: { rows },
    });
    expect(result).toEqual({ ok: true, value: ["b", "a", "c"], logs: [], ms: expect.any(Number) });
    expect(rows.map((row) => row.id)).toEqual(["a", "b", "c"]);
  });

  it("computes a rate", async () => {
    const result = await runCode({
      code: `
        const yes = handles.votes.filter((v) => v.position === "aye").length;
        const total = handles.votes.length;
        return { yes, total, rate: total === 0 ? 0 : Math.round((yes / total) * 1000) / 1000 };
      `,
      inputs: {
        votes: [{ position: "aye" }, { position: "nay" }, { position: "aye" }, { position: "aye" }],
      },
    });
    expect(result).toMatchObject({ ok: true, value: { yes: 3, total: 4, rate: 0.75 } });
  });
});

describe("runCode exposes no host globals", () => {
  it("has no fetch, XMLHttpRequest, WebSocket, importScripts, process, or require", async () => {
    const result = await runCode({
      code: `return {
        fetch: typeof fetch,
        XMLHttpRequest: typeof XMLHttpRequest,
        WebSocket: typeof WebSocket,
        importScripts: typeof importScripts,
        process: typeof globalThis.process,
        require: typeof require,
        module: typeof module,
        setTimeout: typeof setTimeout,
        setInterval: typeof setInterval,
        setImmediate: typeof setImmediate,
        clearTimeout: typeof clearTimeout,
      };`,
      inputs: {},
    });
    expect(result).toMatchObject({
      ok: true,
      value: {
        fetch: "undefined",
        XMLHttpRequest: "undefined",
        WebSocket: "undefined",
        importScripts: "undefined",
        process: "undefined",
        require: "undefined",
        module: "undefined",
        setTimeout: "undefined",
        setInterval: "undefined",
        setImmediate: "undefined",
        clearTimeout: "undefined",
      },
    });
  });

  it("cannot load a module with import()", async () => {
    const result = await runCode({ code: `return import("node:fs");`, inputs: {} });
    expect(result).toMatchObject({ ok: false, error: "code_error" });
    if (!result.ok) expect(result.message).toMatch(/import/);
  });
});

describe("runCode limits time and memory", () => {
  it("stops an infinite loop at the time limit", async () => {
    const started = Date.now();
    const result = await runCode({ code: "while (true) {}", inputs: {}, timeMs: 300 });
    const elapsed = Date.now() - started;
    expect(result).toMatchObject({ ok: false, error: "time_limit" });
    expect(elapsed).toBeLessThan(300 + 1000);
  }, 10_000);

  it("stops a memory bomb at the memory limit", async () => {
    const result = await runCode({
      code: `const rows = []; while (true) rows.push({ pad: "x".repeat(1024) });`,
      inputs: {},
      memoryBytes: 8 * 1024 * 1024,
      // OOM should win; give the wall clock room so this test proves the memory limit, not the timer.
      timeMs: 10_000,
    });
    expect(result).toMatchObject({ ok: false, error: "memory_limit" });
  }, 10_000);

  it("refuses a result over 256 KB", async () => {
    const result = await runCode({ code: `return "x".repeat(300 * 1024);`, inputs: {} });
    expect(result).toMatchObject({ ok: false, error: "result_too_large" });
  });

  it("accepts a result just under 256 KB", async () => {
    const result = await runCode({ code: `return "x".repeat(250 * 1024);`, inputs: {} });
    expect(result.ok).toBe(true);
    if (result.ok) expect((result.value as string).length).toBe(250 * 1024);
  });
});

describe("runCode keeps handles private", () => {
  it("freezes handles so a write cannot reach the caller", async () => {
    const rows = [{ id: 1, name: "Ann" }];
    const result = await runCode({
      code: `
        let pushed = false;
        try { handles.rows.push({ id: 2, name: "Ben" }); } catch { pushed = true; }
        let nested = false;
        try { handles.rows[0].name = "Mallory"; } catch { nested = true; }
        return { pushed, nested, name: handles.rows[0].name };
      `,
      inputs: { rows },
    });
    expect(result).toMatchObject({ ok: true, value: { pushed: true, nested: true, name: "Ann" } });
    expect(rows).toEqual([{ id: 1, name: "Ann" }]);
  });
});

describe("runCode reports errors and logs", () => {
  it("returns code_error for a syntax error", async () => {
    const result = await runCode({ code: "const x = ;", inputs: {} });
    expect(result).toMatchObject({ ok: false, error: "code_error" });
    if (!result.ok) expect(result.message).toMatch(/SyntaxError/);
  });

  it("returns code_error when the code throws", async () => {
    const result = await runCode({ code: `throw new Error("nope");`, inputs: {} });
    expect(result).toMatchObject({ ok: false, error: "code_error" });
    if (!result.ok) expect(result.message).toMatch(/nope/);
  });

  it("cuts each log line to 2,000 characters and all lines to 16 KB", async () => {
    const result = await runCode({
      code: `
        console.log("x".repeat(5000));
        for (let i = 0; i < 20; i += 1) console.log("y".repeat(2000));
        return "done";
      `,
      inputs: {},
    });
    expect(result.ok).toBe(true);
    if (!result.ok) return;
    expect(result.logs[0]).toHaveLength(2000);
    const bytes = result.logs.reduce((total, line) => total + Buffer.byteLength(line, "utf8"), 0);
    expect(bytes).toBeLessThanOrEqual(16 * 1024);
    expect(result.logs.length).toBeLessThan(50);
  });

  it("refuses inputs over 16 MB before parsing them into the heap", async () => {
    const result = await runCode({ code: "return 1;", inputs: { big: ["x".repeat(16 * 1024 * 1024)] } });
    expect(result).toMatchObject({ ok: false, error: "memory_limit" });
    if (!result.ok) expect(result.message).toMatch(/larger than/);
  }, 20_000);

  it("captures logs and caps them at 50 lines", async () => {
    const result = await runCode({
      code: `for (let i = 0; i < 60; i += 1) console.log("line", i); return "done";`,
      inputs: {},
    });
    expect(result.ok).toBe(true);
    if (!result.ok) return;
    expect(result.logs).toHaveLength(50);
    expect(result.logs[0]).toBe("line 0");
    expect(result.logs[49]).toBe("line 49");
  });

  it("does not carry logs from one call to the next", async () => {
    const first = await runCode({ code: `console.log("first"); return 1;`, inputs: {} });
    const second = await runCode({ code: `return 2;`, inputs: {} });
    expect(first).toMatchObject({ ok: true, logs: ["first"] });
    expect(second).toMatchObject({ ok: true, logs: [] });
  });
});

describe("runCode disposes every runtime", () => {
  it("does not grow memory without bound over 100 calls", async () => {
    const code = `const rows = []; for (let i = 0; i < 2000; i += 1) rows.push({ i, pad: "x".repeat(24) }); return rows.length;`;
    for (let i = 0; i < 5; i += 1) await runCode({ code, inputs: {} });
    globalThis.gc?.();
    const before = process.memoryUsage().rss;
    for (let i = 0; i < 100; i += 1) {
      const result = await runCode({ code, inputs: {} });
      expect(result).toMatchObject({ ok: true, value: 2000 });
    }
    globalThis.gc?.();
    const grown = process.memoryUsage().rss - before;
    expect(grown).toBeLessThan(64 * 1024 * 1024);
  }, 60_000);
});

describe("the sandbox stays out of every route and component", () => {
  const EXTENSIONS = [".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs"];

  function sourceFiles(dir: string, found: string[] = []): string[] {
    if (!existsSync(dir)) return found;
    for (const entry of readdirSync(dir, { withFileTypes: true })) {
      const path = join(dir, entry.name);
      if (entry.isDirectory()) {
        if (entry.name === "node_modules" || entry.name === ".next") continue;
        sourceFiles(path, found);
        continue;
      }
      if (EXTENSIONS.includes(extname(entry.name))) found.push(path);
    }
    return found;
  }

  function resolveImport(fromFile: string, specifier: string): string | null {
    let base: string;
    if (specifier.startsWith(".")) base = resolve(dirname(fromFile), specifier);
    else if (specifier.startsWith("@/")) base = join(WEB_ROOT, specifier.slice(2));
    else return null;
    for (const candidate of [base, ...EXTENSIONS.map((ext) => `${base}${ext}`)]) {
      if (candidate.includes(".") && EXTENSIONS.includes(extname(candidate)) && existsSync(candidate)) return candidate;
    }
    for (const ext of EXTENSIONS) {
      const index = join(base, `index${ext}`);
      if (existsSync(index)) return index;
    }
    return null;
  }

  function sandboxOffenders(roots: string[]): string[] {
    const offenders = new Set<string>();
    const seen = new Set<string>();
    const visit = (file: string) => {
      if (seen.has(file)) return;
      seen.add(file);
      if (file.includes(`${join("lib", "assistant", "sandbox")}`)) {
        offenders.add(relative(WEB_ROOT, file));
        return;
      }
      const source = readFileSync(file, "utf8");
      const pattern = /(?:import|export)\s+(?:[^"'();]*?\s+from\s+)?["']([^"']+)["']|require\(\s*["']([^"']+)["']\s*\)/g;
      for (const match of source.matchAll(pattern)) {
        const specifier = match[1] ?? match[2];
        if (!specifier) continue;
        const target = resolveImport(file, specifier);
        if (target) visit(target);
      }
    };
    for (const root of roots) for (const file of sourceFiles(root)) visit(file);
    return [...offenders];
  }

  it("is not reachable through imports from app/ or components/, including lib/", () => {
    expect(sandboxOffenders([join(WEB_ROOT, "app"), join(WEB_ROOT, "components")])).toEqual([]);
  });

  it("puts no quickjs code in any route's first-load chunks", () => {
    const manifestPath = join(WEB_ROOT, ".next", "app-build-manifest.json");
    if (!existsSync(manifestPath)) return;
    const manifest = JSON.parse(readFileSync(manifestPath, "utf8")) as {
      pages?: Record<string, string[]>;
    };
    const offenders: string[] = [];
    for (const [route, chunks] of Object.entries(manifest.pages ?? {})) {
      for (const chunk of chunks) {
        const path = join(WEB_ROOT, ".next", chunk);
        if (existsSync(path) && /quickjs/i.test(readFileSync(path, "utf8"))) offenders.push(route);
      }
    }
    expect(offenders).toEqual([]);
  });
});

describe("the client terminates a worker that never answers", () => {
  type Listener = (event: { data?: unknown; message?: string }) => void;
  class FakeWorker {
    static instances: FakeWorker[] = [];
    readonly listeners = new Map<string, Listener[]>();
    terminated = false;
    constructor() {
      FakeWorker.instances.push(this);
    }
    addEventListener(type: string, listener: Listener) {
      const list = this.listeners.get(type) ?? [];
      list.push(listener);
      this.listeners.set(type, list);
    }
    emit(type: string, event: { data?: unknown; message?: string } = {}) {
      for (const listener of this.listeners.get(type) ?? []) listener(event);
    }
    postMessage(message: { id?: number }) {
      if (typeof message.id === "number") {
        queueMicrotask(() => this.emit("message", { data: { id: message.id, started: true } }));
      }
    }
    terminate() {
      this.terminated = true;
    }
  }

  const original = (globalThis as { Worker?: unknown }).Worker;

  afterEach(() => {
    (globalThis as { Worker?: unknown }).Worker = original;
    FakeWorker.instances = [];
  });

  it("returns time_limit and terminates the worker", async () => {
    (globalThis as { Worker?: unknown }).Worker = FakeWorker;
    const { runInWorker } = await import("@/lib/assistant/sandbox/client");
    const result = await runInWorker({ code: "return 1;", inputs: {}, timeMs: 20 });
    expect(result).toMatchObject({ ok: false, error: "time_limit" });
    expect(result.ok).toBe(false);
    if (!result.ok) expect(result.message).toMatch(/stopped after/);
    expect(FakeWorker.instances[0]!.terminated).toBe(true);
  }, 10_000);

  it("treats a messageerror like a worker error", async () => {
    (globalThis as { Worker?: unknown }).Worker = FakeWorker;
    const { runInWorker } = await import("@/lib/assistant/sandbox/client");
    const pending = runInWorker({ code: "return 1;", inputs: {}, timeMs: 5_000 });
    const created = FakeWorker.instances[0]!;
    created.emit("messageerror", {});
    const result = await pending;
    expect(result).toMatchObject({ ok: false, error: "time_limit" });
    if (!result.ok) expect(result.message).toMatch(/could not be read/);
    expect(created.terminated).toBe(true);
  });
});
