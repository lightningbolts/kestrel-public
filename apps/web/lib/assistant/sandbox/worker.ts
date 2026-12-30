// K-742: the Web Worker entry. It loads the QuickJS module as soon as it starts, receives one
// request at a time from client.ts, and posts `started` before the call so the outer timeout does
// not count the module load or a wait behind another request. Keeping QuickJS here means a runaway
// function blocks only this worker, which the client can terminate.
import { preloadQuickJS, runCode, type RunCodeOptions, type RunCodeResult } from "./runCode";

export interface SandboxRequest {
  id: number;
  code: string;
  inputs: Record<string, unknown[]>;
  timeMs?: number;
  memoryBytes?: number;
}

export type SandboxResponse = { id: number } & RunCodeResult;
/** The worker's own signals: the module is loading, and this call is starting. */
export type SandboxSignal = { ready: true } | { id: number; started: true } | SandboxResponse;

const scope = self as unknown as {
  onmessage: ((event: MessageEvent<SandboxRequest>) => void) | null;
  postMessage: (message: SandboxSignal) => void;
  close: () => void;
};

void preloadQuickJS()
  .catch(() => undefined)
  .finally(() => scope.postMessage({ ready: true }));

scope.onmessage = async (event: MessageEvent<SandboxRequest>) => {
  const { id, code, inputs, timeMs, memoryBytes } = event.data;
  const options: RunCodeOptions = { code, inputs, timeMs, memoryBytes };
  scope.postMessage({ id, started: true });
  let result: RunCodeResult;
  let broken = false;
  try {
    result = await runCode(options);
  } catch (error) {
    // COPY: Neon
    result = { ok: false, error: "code_error", message: `sandbox failed: ${String(error)}` };
    broken = true;
  }
  scope.postMessage({ id, ...result });
  if (broken) scope.close();
};
