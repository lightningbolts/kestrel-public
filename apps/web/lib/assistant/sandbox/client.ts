// K-742: the page-side wrapper. It lazily starts the sandbox worker and adds a hard outer
// timeout, so a QuickJS runtime that somehow ignores its interrupt handler (or a broken WebAssembly
// load) cannot leave a request hanging: the timeout terminates the worker instead. One request runs
// at a time, and the outer clock starts when the worker says it started the call, never while a
// request waits for the module load or for the request ahead of it.
import type { RunCodeResult } from "./runCode";
import type { SandboxRequest, SandboxResponse, SandboxSignal } from "./worker";

export interface RunInWorkerOptions {
  code: string;
  inputs: Record<string, unknown[]>;
  timeMs?: number;
  memoryBytes?: number;
}

const DEFAULT_TIME_MS = 2000;
const OUTER_GRACE_MS = 1500;

interface Pending {
  resolve: (result: RunCodeResult) => void;
  timer: ReturnType<typeof setTimeout> | null;
}

let worker: Worker | null = null;
let nextId = 1;
let activeId: number | null = null;
const queue: number[] = [];
const requests = new Map<number, SandboxRequest>();
const pending = new Map<number, Pending>();

function settle(id: number, result: RunCodeResult): void {
  const entry = pending.get(id);
  if (!entry) return;
  pending.delete(id);
  requests.delete(id);
  if (entry.timer) clearTimeout(entry.timer);
  entry.resolve(result);
  if (activeId === id) {
    activeId = null;
    dispatchNext();
  }
}

function failAll(message: string): void {
  for (const [id, entry] of pending) {
    if (entry.timer) clearTimeout(entry.timer);
    entry.resolve({ ok: false, error: "time_limit", message });
    pending.delete(id);
    requests.delete(id);
  }
  queue.length = 0;
  activeId = null;
}

function dispatchNext(): void {
  if (activeId !== null || !worker) return;
  const id = queue.shift();
  if (id === undefined) return;
  const request = requests.get(id);
  if (!request) {
    dispatchNext();
    return;
  }
  activeId = id;
  worker.postMessage(request);
}

function terminate(message: string): void {
  const dead = worker;
  worker = null;
  if (dead) dead.terminate();
  failAll(message);
}

function getWorker(): Worker {
  if (worker) return worker;
  const created = new Worker(new URL("./worker.ts", import.meta.url), { type: "module" });
  created.addEventListener("message", (event: MessageEvent<SandboxSignal>) => {
    const data = event.data;
    if ("ready" in data) return;
    if ("started" in data) {
      const entry = pending.get(data.id);
      if (!entry || entry.timer) return;
      const request = requests.get(data.id);
      const timeMs = request?.timeMs ?? DEFAULT_TIME_MS;
      entry.timer = setTimeout(() => {
        // QuickJS did not come back. Kill the worker so the host page stays responsive, and fail
        // every request that shared it: they cannot be answered now.
        // COPY: Neon
        terminate(`stopped after ${timeMs + OUTER_GRACE_MS} ms`);
      }, timeMs + OUTER_GRACE_MS);
      return;
    }
    const { id, ...result } = data as SandboxResponse;
    settle(id, result);
  });
  created.addEventListener("error", (event: ErrorEvent) => onFailure(event.message));
  created.addEventListener("messageerror", () => onFailure("a sandbox message could not be read"));
  worker = created;
  return created;
}

function onFailure(message: string): void {
  const created = worker;
  if (created) {
    if (worker === created) worker = null;
    created.terminate();
  }
  // COPY: Neon
  failAll(`sandbox worker failed: ${message || "unknown error"}`);
}

/** Runs `code` in the sandbox worker. Never rejects: failures are RunCodeResult failures. */
export function runInWorker(options: RunInWorkerOptions): Promise<RunCodeResult> {
  const timeMs = options.timeMs ?? DEFAULT_TIME_MS;
  const id = nextId++;
  const request: SandboxRequest = {
    id,
    code: options.code,
    inputs: options.inputs,
    timeMs,
    memoryBytes: options.memoryBytes,
  };

  return new Promise<RunCodeResult>((resolve) => {
    pending.set(id, { resolve, timer: null });
    requests.set(id, request);
    queue.push(id);
    getWorker();
    dispatchNext();
  });
}
