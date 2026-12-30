// K-742: the run_code sandbox. The model's function runs in QuickJS compiled to WebAssembly on
// the reader's machine, inside a Web Worker (worker.ts), so nothing it does touches the page or
// the network. It sees one frozen global, `handles`, and a captured `console.log`, and it must
// `return` a JSON-serializable value (AGENTS.md rule 24: this is not a web request).
import type { QuickJSWASMModule } from "quickjs-emscripten-core";
import { newQuickJSWASMModuleFromVariant } from "quickjs-emscripten-core";
import RELEASE_SYNC from "@jitl/quickjs-wasmfile-release-sync";

export type RunCodeError = "time_limit" | "memory_limit" | "result_too_large" | "code_error";

export type RunCodeResult =
  | { ok: true; value: unknown; logs: string[]; ms: number }
  | { ok: false; error: RunCodeError; message: string };

export interface RunCodeOptions {
  /** A function body. It must `return` a JSON-serializable value. */
  code: string;
  /** Each handle id mapped to its rows, as the query layer produced them. */
  inputs: Record<string, unknown[]>;
  /** Wall-clock budget for the code, in milliseconds. */
  timeMs?: number;
  /** QuickJS heap limit, in bytes. */
  memoryBytes?: number;
}

const DEFAULT_TIME_MS = 2000;
const DEFAULT_MEMORY_BYTES = 64 * 1024 * 1024;
const MAX_STACK_BYTES = 1024 * 1024;
const MAX_RESULT_BYTES = 256 * 1024;
const MAX_LOG_LINES = 50;
/** Characters one log line keeps. */
const MAX_LOG_CHARS = 2_000;
/** Bytes all log lines may send to the page together. */
const MAX_LOG_BYTES = 16 * 1024;
/** Inputs are held twice in the 64 MB heap, as JSON text and as the parsed copy. */
const MAX_INPUT_BYTES = 16 * 1024 * 1024;

/**
 * Dynamic import in a fresh QuickJS runtime has no module loader: the call returns a promise that
 * can never settle. Refuse it up front with a clear error instead of returning an inert promise as
 * the model's result. (`require` and `importScripts` are simply undefined.)
 */
const DYNAMIC_IMPORT = /(?:^|[^.\w$])import\s*\(|\bimport\s*\.\s*meta\b/;

/**
 * The program evaluated inside QuickJS. `__value` is whatever the model's function returned;
 * it is serialized inside the VM (where the memory limit also applies) and parsed outside.
 */
const WRAPPED_PROGRAM = (code: string) => `(function () {
  "use strict";
  const __value = (function () {
${code}
  })();
  const __json = JSON.stringify(__value === undefined ? null : __value);
  if (__json === undefined) {
    throw new TypeError("the returned value is not JSON-serializable");
  }
  return __json;
})()`;

/**
 * Installs the only globals the sandbox offers: the parsed, deep-frozen handles and a captured
 * console.log. No timers, fetch, process, or module loader exist in a fresh QuickJS runtime, and
 * nothing here adds them.
 */
const SETUP_PROGRAM = `(function () {
  "use strict";
  const deepFreeze = (value) => {
    if (value && typeof value === "object" && !Object.isFrozen(value)) {
      for (const key of Object.keys(value)) deepFreeze(value[key]);
      Object.freeze(value);
    }
    return value;
  };

  const format = (value) => {
    if (typeof value === "string") return value;
    try {
      const json = JSON.stringify(value);
      return json === undefined ? String(value) : json;
    } catch {
      return String(value);
    }
  };

  const sink = globalThis.__kestrelLog;
  const log = (...args) => sink(args.map(format).join(" "));

  globalThis.handles = deepFreeze(JSON.parse(globalThis.__kestrelHandles));
  delete globalThis.__kestrelHandles;

  Object.defineProperty(globalThis, "console", {
    value: Object.freeze({ log }),
    writable: false,
    configurable: false,
    enumerable: false,
  });

  delete globalThis.__kestrelLog;
})()`;

let modulePromise: Promise<QuickJSWASMModule> | null = null;

/**
 * One WebAssembly module per worker (or per test process), reused across calls. Each call still
 * gets a fresh runtime and context, so no state crosses calls. In the browser the variant's
 * `.wasm` is fetched from this origin, never from a CDN.
 */
function quickJSModule(): Promise<QuickJSWASMModule> {
  modulePromise ??= newQuickJSWASMModuleFromVariant(RELEASE_SYNC);
  return modulePromise;
}

/** Starts the WebAssembly load when the worker starts, so no call pays for a cold module. */
export function preloadQuickJS(): Promise<void> {
  return quickJSModule().then(() => undefined);
}

const encoder = new TextEncoder();

function messageOf(dump: unknown): string {
  if (dump && typeof dump === "object") {
    const { name, message } = dump as { name?: unknown; message?: unknown };
    if (typeof message === "string") return typeof name === "string" ? `${name}: ${message}` : message;
  }
  return String(dump);
}

function isMemoryError(message: string): boolean {
  return /out of memory|memory limit|oom/i.test(message);
}

export async function runCode(options: RunCodeOptions): Promise<RunCodeResult> {
  const timeMs = options.timeMs ?? DEFAULT_TIME_MS;
  const memoryBytes = options.memoryBytes ?? DEFAULT_MEMORY_BYTES;

  if (DYNAMIC_IMPORT.test(options.code)) {
    // COPY: Neon
    return { ok: false, error: "code_error", message: "import() is not available in the sandbox" };
  }

  let inputsJson: string;
  try {
    inputsJson = JSON.stringify(options.inputs);
  } catch {
    // COPY: Neon
    return { ok: false, error: "code_error", message: "inputs are not JSON-serializable" };
  }
  if (typeof inputsJson !== "string") {
    // COPY: Neon
    return { ok: false, error: "code_error", message: "inputs are not JSON-serializable" };
  }
  if (encoder.encode(inputsJson).byteLength > MAX_INPUT_BYTES) {
    // COPY: Neon
    return {
      ok: false,
      error: "memory_limit",
      // COPY: Neon
      message: `inputs are larger than ${MAX_INPUT_BYTES} bytes`,
    };
  }

  let quickJS: QuickJSWASMModule;
  try {
    quickJS = await quickJSModule();
  } catch (error) {
    // COPY: Neon
    return { ok: false, error: "code_error", message: `sandbox unavailable: ${String(error)}` };
  }

  const logs: string[] = [];
  let logBytes = 0;
  const deadline = Date.now() + timeMs;
  const started = Date.now();
  let timedOut = false;

  const runtime = quickJS.newRuntime();
  let context: ReturnType<typeof runtime.newContext> | null = null;
  try {
    runtime.setMemoryLimit(memoryBytes);
    runtime.setMaxStackSize(Math.min(MAX_STACK_BYTES, memoryBytes));
    runtime.setInterruptHandler(() => {
      if (Date.now() > deadline) {
        timedOut = true;
        return true;
      }
      return false;
    });

    context = runtime.newContext();
    const ctx = context;

    const handles = ctx.newString(inputsJson);
    ctx.setProp(ctx.global, "__kestrelHandles", handles);
    handles.dispose();

    const sink = ctx.newFunction("log", (line) => {
      if (logs.length >= MAX_LOG_LINES) return;
      const text = ctx.getString(line);
      const cut = text.length > MAX_LOG_CHARS ? text.slice(0, MAX_LOG_CHARS) : text;
      const bytes = encoder.encode(cut).byteLength;
      if (logBytes + bytes > MAX_LOG_BYTES) return;
      logs.push(cut);
      logBytes += bytes;
    });
    ctx.setProp(ctx.global, "__kestrelLog", sink);
    sink.dispose();

    const setup = ctx.evalCode(SETUP_PROGRAM, "setup.js");
    if (setup.error) {
      let dump: unknown;
      try {
        dump = ctx.dump(setup.error);
      } finally {
        setup.error.dispose();
      }
      const message = messageOf(dump);
      if (isMemoryError(message)) {
        // COPY: Neon
        return { ok: false, error: "memory_limit", message: `stopped at ${memoryBytes} bytes` };
      }
      return { ok: false, error: "code_error", message };
    }
    setup.value.dispose();

    const evaluated = ctx.evalCode(WRAPPED_PROGRAM(options.code), "run_code.js");
    if (evaluated.error) {
      let dump: unknown;
      try {
        dump = ctx.dump(evaluated.error);
      } finally {
        evaluated.error.dispose();
      }
      const message = messageOf(dump);
      // COPY: Neon
      if (timedOut) return { ok: false, error: "time_limit", message: `stopped after ${timeMs} ms` };
      if (isMemoryError(message)) {
        // COPY: Neon
        return { ok: false, error: "memory_limit", message: `stopped at ${memoryBytes} bytes` };
      }
      return { ok: false, error: "code_error", message };
    }

    const json = ctx.getString(evaluated.value);
    evaluated.value.dispose();

    const bytes = encoder.encode(json).byteLength;
    if (bytes > MAX_RESULT_BYTES) {
      return {
        ok: false,
        error: "result_too_large",
        // COPY: Neon
        message: `result is ${bytes} bytes; the limit is ${MAX_RESULT_BYTES}`,
      };
    }

    let value: unknown;
    try {
      value = JSON.parse(json);
    } catch {
      // COPY: Neon
      return { ok: false, error: "code_error", message: "the result could not be parsed as JSON" };
    }

    return { ok: true, value, logs, ms: Date.now() - started };
  } catch (error) {
    // A thrown error can leave the shared module's runtime bookkeeping broken (QuickJS's
    // gc_obj_list assertion). Drop it so the next call loads a fresh module.
    modulePromise = null;
    throw error;
  } finally {
    try {
      context?.dispose();
      runtime.dispose();
    } catch (error) {
      modulePromise = null;
      throw error;
    }
  }
}
