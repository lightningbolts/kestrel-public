// Headless Chrome driven over the DevTools protocol with Node's own WebSocket, so layout tests read
// computed styles and boxes from a real browser without a new dependency (K-433, decision 0491).
// The CI runners and the archbox have Google Chrome installed; CHROME_PATH names another binary.
import { execSync, spawn, type ChildProcess } from "node:child_process";
import { existsSync, mkdtempSync, readdirSync, readFileSync, rmSync, statSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { runDir } from "./tmp-setup";

const CANDIDATES = [
  process.env.CHROME_PATH,
  "/opt/google/chrome/chrome",
  "/usr/bin/google-chrome-stable",
  "/usr/bin/google-chrome",
  "/usr/bin/chromium",
  "/usr/bin/chromium-browser",
  "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
];

export function chromePath(): string {
  const found = CANDIDATES.find((p): p is string => !!p && existsSync(p));
  if (!found) throw new Error("No Chrome found for the browser layout tests: install Google Chrome or set CHROME_PATH");
  return found;
}

const wait = (ms: number) => new Promise((r) => setTimeout(r, ms));

// K-946: profiles left in /tmp by earlier runs fill the tmpfs when workers die or Chrome's
// children outlive its main process. launch() sweeps this user's own old, unused ones first.
const STALE_PROFILE_MS = 2 * 60 * 60 * 1000;

function processCommands(): string {
  try {
    if (process.platform === "linux") {
      const out: string[] = [];
      for (const pid of readdirSync("/proc")) {
        if (!/^\d+$/.test(pid)) continue;
        try {
          out.push(readFileSync(`/proc/${pid}/cmdline`, "utf8").replace(/\0/g, " "));
        } catch {
          // The process ended while it was read.
        }
      }
      return out.join("\n");
    }
  } catch {
    // /proc is not readable; fall back to ps.
  }
  try {
    return execSync("ps -axo command", { encoding: "utf8", timeout: 5000 });
  } catch {
    return "";
  }
}

function sweepProfiles(): void {
  let entries: string[];
  try {
    entries = readdirSync(tmpdir());
  } catch {
    return;
  }
  const now = Date.now();
  const uid = typeof process.getuid === "function" ? process.getuid() : null;
  let commands: string | null = null;
  for (const name of entries) {
    if (!name.startsWith("kestrel-chrome-")) continue;
    const path = join(tmpdir(), name);
    try {
      const st = statSync(path);
      if (!st.isDirectory()) continue;
      if (uid !== null && st.uid !== uid) continue;
      if (now - st.mtimeMs <= STALE_PROFILE_MS) continue;
      commands ??= processCommands();
      if (commands.includes(path) || commands.includes(name)) continue;
      rmSync(path, { recursive: true, force: true, maxRetries: 3 });
    } catch {
      // Another launch or the system removed it first, or it is not ours to remove.
    }
  }
}

function sleepSync(ms: number): void {
  Atomics.wait(new Int32Array(new SharedArrayBuffer(4)), 0, 0, ms);
}

function waitSync(check: () => boolean, ms: number): boolean {
  const deadline = Date.now() + ms;
  for (;;) {
    if (check()) return true;
    const left = deadline - Date.now();
    if (left <= 0) return false;
    sleepSync(Math.min(25, left));
  }
}

type Pending = { resolve: (v: unknown) => void; reject: (e: Error) => void };

export type Browser = {
  send<T = Record<string, unknown>>(method: string, params?: Record<string, unknown>): Promise<T>;
  /** Evaluates an expression in the page and returns its JSON value. */
  evaluate<T>(expression: string): Promise<T>;
  /** Opens a page at a phone or desktop width and waits for it to load. */
  open(url: string, opts?: { width?: number; theme?: "light" | "dark"; reduceMotion?: boolean }): Promise<void>;
  /** Waits until an expression in the page is truthy. */
  until(expression: string, ms?: number): Promise<void>;
  key(key: string, opts?: { shift?: boolean }): Promise<void>;
  tap(x: number, y: number): Promise<void>;
  /** Subscribes to a CDP event (e.g. Fetch.requestPaused); returns an unsubscribe function. */
  on(method: string, handler: (params: Record<string, unknown>) => void): () => void;
  /** Captures the page as a PNG and returns its base64 data. */
  screenshot(): Promise<string>;
  /** Opens another window in this Chrome, driven on its own connection; `isolated` gives it its own
   *  cookies, as a separate browser profile would (K-1046). */
  newPage(opts?: { isolated?: boolean }): Promise<Browser>;
  close(): void;
};

const KEYS: Record<string, { code: string; keyCode: number }> = {
  Tab: { code: "Tab", keyCode: 9 },
  Escape: { code: "Escape", keyCode: 27 },
};

const NO_PORT = "Chrome did not open its debugging port";

/** Starts Chrome, and once more when a busy machine gave no debugging port in 20 s (K-1054). */
export async function launch(): Promise<Browser> {
  sweepProfiles();
  try {
    return await start();
  } catch (e) {
    if (!(e instanceof Error) || e.message !== NO_PORT) throw e;
    return start();
  }
}

async function start(): Promise<Browser> {
  const profile = mkdtempSync(join(tmpdir(), "kestrel-chrome-"));
  // K-724 and K-946: the whole process group ends, the profile goes once every process is gone,
  // and in any case when the test process ends. Chrome's child processes kept writing after the
  // main process exited, so removing the folder too early failed and left it behind.
  let cleaned = false;
  // The proxy and password-store flags keep headless Chrome from hanging on http URLs on Linux.
  const chrome: ChildProcess = spawn(
    chromePath(),
    [
      "--headless=new",
      // Chrome takes a free port and writes it to its profile. A random port was sometimes one that
      // another test file's Chrome already had, and then both files drove the same page (K-947).
      "--remote-debugging-port=0",
      "--no-sandbox",
      "--no-first-run",
      "--proxy-server=direct://",
      "--proxy-bypass-list=*",
      "--password-store=basic",
      "--use-mock-keychain",
      "--disable-background-networking",
      // K-1199: a new profile has none of Chrome's components, and Chrome fetches them even with
      // background networking off: about 90 MB in a 100-second trial (decision 0973).
      "--disable-component-update",
      // K-1046: a window behind another still renders (frames, intersection observers, timers), so
      // several windows driven at once behave as the one a reader looks at.
      "--disable-backgrounding-occluded-windows",
      "--disable-renderer-backgrounding",
      "--disable-background-timer-throttling",
      "--hide-scrollbars",
      `--user-data-dir=${profile}`,
      "about:blank",
    ],
    {
      stdio: "ignore",
      detached: process.platform !== "win32",
      // Chrome's own scratch files go with the run (K-1054). On macOS a Chrome socket below the longer
      // path could pass the system's limit, and each user has a temporary folder of their own there.
      // K-1087: never the desktop's Wayland display. Given one, headless Chrome takes its frames from
      // that screen, and on the CI machine it then drew none: every test that waits for one timed out.
      env: process.platform === "linux" ? { ...process.env, TMPDIR: runDir(), WAYLAND_DISPLAY: undefined } : process.env,
    },
  );
  const pid = chrome.pid;
  const groupAlive = (): boolean => {
    if (pid === undefined) return false;
    try {
      process.kill(-pid, 0);
      return true;
    } catch (e) {
      return (e as NodeJS.ErrnoException).code === "EPERM";
    }
  };
  const signalGroup = (signal: NodeJS.Signals) => {
    if (pid !== undefined && process.platform !== "win32") {
      try {
        process.kill(-pid, signal);
      } catch {
        // The group already left.
      }
    } else {
      try {
        chrome.kill(signal);
      } catch {
        // The process already left.
      }
    }
  };
  const removeProfile = () => {
    if (cleaned) return;
    cleaned = true;
    process.off("exit", removeProfile);
    signalGroup("SIGTERM");
    if (!waitSync(() => !groupAlive(), 1000)) {
      signalGroup("SIGKILL");
      waitSync(() => !groupAlive(), 2000);
    }
    for (let i = 0; i < 10 && existsSync(profile); i++) {
      try {
        rmSync(profile, { recursive: true, force: true, maxRetries: 3 });
      } catch {
        // Chrome may still be writing; retry briefly below.
      }
      if (!existsSync(profile)) break;
      sleepSync(50);
    }
  };
  process.once("exit", removeProfile);
  chrome.once("exit", removeProfile);
  let ws: WebSocket | null = null;
  let port = "";
  for (let i = 0; i < 100 && !ws; i++) {
    try {
      port = readFileSync(join(profile, "DevToolsActivePort"), "utf8").split("\n")[0] ?? "";
      const targets = (await (await fetch(`http://127.0.0.1:${port}/json/list`)).json()) as {
        type: string;
        webSocketDebuggerUrl: string;
      }[];
      const page = targets.find((t) => t.type === "page");
      if (page) ws = new WebSocket(page.webSocketDebuggerUrl);
    } catch {
      // Chrome is still starting.
    }
    if (!ws) await wait(200);
  }
  if (!ws) {
    removeProfile();
    throw new Error(NO_PORT);
  }
  const tabs: Browser[] = [];
  // Every page load comes from its own address, so a long run never meets the per-IP rate limit;
  // the count is shared by every tab.
  let visit = 0;
  const connect = async (socket: WebSocket, onClose: () => void): Promise<Browser> => {
    await new Promise((r) => socket.addEventListener("open", r, { once: true }));
    let nextId = 0;
    const pending = new Map<number, Pending>();
    const loaded: (() => void)[] = [];
    const listeners = new Map<string, ((params: Record<string, unknown>) => void)[]>();
    socket.addEventListener("message", (e) => {
      const m = JSON.parse(String(e.data)) as {
        id?: number;
        method?: string;
        params?: Record<string, unknown>;
        result?: unknown;
        error?: { message: string };
      };
      if (m.id && pending.has(m.id)) {
        const p = pending.get(m.id)!;
        pending.delete(m.id);
        if (m.error) p.reject(new Error(m.error.message));
        else p.resolve(m.result);
      } else if (m.method) {
        for (const h of listeners.get(m.method) ?? []) h(m.params ?? {});
        if (m.method === "Page.loadEventFired") loaded.splice(0).forEach((f) => f());
      }
    });
    const send = <T,>(method: string, params: Record<string, unknown> = {}) =>
      new Promise<T>((resolve, reject) => {
        const id = ++nextId;
        pending.set(id, { resolve: resolve as (v: unknown) => void, reject });
        socket.send(JSON.stringify({ id, method, params }));
      });
    const evaluate = async <T,>(expression: string): Promise<T> => {
      const r = await send<{ result: { value: T }; exceptionDetails?: { text: string; exception?: { description?: string } } }>(
        "Runtime.evaluate",
        { expression, awaitPromise: true, returnByValue: true },
      );
      if (r.exceptionDetails) throw new Error(r.exceptionDetails.exception?.description ?? r.exceptionDetails.text);
      return r.result.value;
    };
    await send("Page.enable");
    await send("Network.enable");
    return {
      send,
      evaluate,
      async open(url, { width = 375, theme = "light", reduceMotion = false } = {}) {
        visit += 1;
        await send("Network.setExtraHTTPHeaders", { headers: { "x-forwarded-for": `10.43.${(visit >> 8) & 255}.${visit & 255}` } });
        await send("Emulation.setDeviceMetricsOverride", { width, height: 812, deviceScaleFactor: 1, mobile: width < 640 });
        const features: { name: string; value: string }[] = [{ name: "prefers-color-scheme", value: theme }];
        if (reduceMotion) features.push({ name: "prefers-reduced-motion", value: "reduce" });
        await send("Emulation.setEmulatedMedia", { features });
        const done = new Promise<void>((r) => loaded.push(r));
        await send("Page.navigate", { url });
        await Promise.race([done, wait(30_000)]);
        // Fonts and hydration settle before anything is measured.
        await evaluate("document.fonts.ready.then(() => true)");
        await wait(300);
      },
      // Longer in ci, like vitest.config.ts's limit: the host runs other suites at the same time.
      async until(expression, ms = process.env.CI ? 30_000 : 15_000) {
        const deadline = Date.now() + ms;
        while (!(await evaluate<boolean>(`!!(${expression})`))) {
          if (Date.now() > deadline) throw new Error(`timed out waiting for ${expression}`);
          await wait(100);
        }
      },
      async key(key, { shift = false } = {}) {
        const k = KEYS[key] ?? { code: key, keyCode: 0 };
        const base = { key, code: k.code, windowsVirtualKeyCode: k.keyCode, modifiers: shift ? 8 : 0 };
        await send("Input.dispatchKeyEvent", { type: "rawKeyDown", ...base });
        await send("Input.dispatchKeyEvent", { type: "keyUp", ...base });
        await wait(100);
      },
      async tap(x, y) {
        for (const type of ["mousePressed", "mouseReleased"]) {
          await send("Input.dispatchMouseEvent", { type, x, y, button: "left", clickCount: 1, pointerType: "mouse" });
        }
        await wait(150);
      },
      on(method, handler) {
        const arr = listeners.get(method) ?? [];
        arr.push(handler);
        listeners.set(method, arr);
        return () => {
          const i = arr.indexOf(handler);
          if (i >= 0) arr.splice(i, 1);
        };
      },
      async screenshot() {
        const r = await send<{ data: string }>("Page.captureScreenshot", { format: "png" });
        return r.data;
      },
      async newPage({ isolated = false } = {}) {
        // Contexts and windows are the browser's to make, over its own connection.
        const { webSocketDebuggerUrl } = (await (await fetch(`http://127.0.0.1:${port}/json/version`)).json()) as { webSocketDebuggerUrl: string };
        const root = new WebSocket(webSocketDebuggerUrl);
        await new Promise((r) => root.addEventListener("open", r, { once: true }));
        let n = 0;
        const call = <T,>(method: string, params: Record<string, unknown>) =>
          new Promise<T>((resolve, reject) => {
            const id = ++n;
            const on = (e: MessageEvent) => {
              const m = JSON.parse(String(e.data)) as { id?: number; result?: T; error?: { message: string } };
              if (m.id !== id) return;
              root.removeEventListener("message", on);
              if (m.error) reject(new Error(m.error.message));
              else resolve(m.result as T);
            };
            root.addEventListener("message", on);
            root.send(JSON.stringify({ id, method, params }));
          });
        const context = isolated ? (await call<{ browserContextId: string }>("Target.createBrowserContext", {})).browserContextId : undefined;
        // A window of its own: a background tab gets no animation frames, so a page in one never settles.
        const { targetId } = await call<{ targetId: string }>("Target.createTarget", { url: "about:blank", newWindow: true, ...(context ? { browserContextId: context } : {}) });
        root.close();
        const tab = await connect(new WebSocket(`ws://127.0.0.1:${port}/devtools/page/${targetId}`), () => undefined);
        tabs.push(tab);
        return tab;
      },
      close() {
        socket.close();
        onClose();
      },
    };
  };
  const first = ws;
  return connect(first, () => {
    for (const t of tabs) t.close();
    removeProfile();
  });
}
