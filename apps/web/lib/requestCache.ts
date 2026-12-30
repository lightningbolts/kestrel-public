// A per-request memo with the call shape of React's cache() (K-925, decision 0826).
//
// React's cache() finds its store through react-server-dom's module-level `currentRequest` before
// AsyncLocalStorage. When that pointer stays on an old request inside a Workers isolate, every later
// request reuses the old request's result: a signed-out null, or another user's identity. This memo is
// keyed by the Cloudflare ExecutionContext of the current invocation instead, which OpenNext reads
// from its own AsyncLocalStorage (runWithCloudflareRequestContext), so React's pointer cannot reach it.
//
// No context (tests, build, `next dev`, `next start`) means no memo: every call runs fn.
import { getCloudflareContext } from "@opennextjs/cloudflare";

/** Where @opennextjs/cloudflare keeps its context (dist/api/cloudflare-context.js). */
const CONTEXT = Symbol.for("__cloudflare-context__");

/**
 * True when the context belongs to the whole process, not to one request (K-1218, decision 0985).
 * In a Worker, OpenNext defines a getter that answers the current request's context. In a Node
 * process, the first `getCloudflareContext({ async: true })` stores one stand-in from wrangler as a
 * plain value, and every later request would share its memos.
 */
const isProcessWide = (): boolean => Object.getOwnPropertyDescriptor(globalThis, CONTEXT)?.value !== undefined;

/** The current invocation's ExecutionContext, or null outside a Worker request. */
export function requestContext(): object | null {
  if (isProcessWide()) return null;
  try {
    const ctx = getCloudflareContext().ctx as unknown;
    return ctx && typeof ctx === "object" ? ctx : null;
  } catch {
    return null;
  }
}

/**
 * One string per argument list, with no collisions: each argument carries its type, and the list is
 * JSON, so "a","b" and "a\0b" differ, and so do null, undefined and "null". Null when an argument is
 * not a primitive, because an object has no stable key and must not be memoized by guesswork.
 */
export function argsKey(args: readonly unknown[]): string | null {
  const parts: string[][] = [];
  for (const a of args) {
    if (a === null) parts.push(["null"]);
    else if (a === undefined) parts.push(["undefined"]);
    else if (typeof a === "string") parts.push(["string", a]);
    else if (typeof a === "number") parts.push(["number", Object.is(a, -0) ? "-0" : String(a)]);
    else if (typeof a === "boolean") parts.push(["boolean", String(a)]);
    else if (typeof a === "bigint") parts.push(["bigint", String(a)]);
    else return null;
  }
  return JSON.stringify(parts);
}

function isThenable(value: unknown): value is PromiseLike<unknown> {
  return typeof (value as { then?: unknown } | null)?.then === "function";
}

/**
 * Memoize fn for the length of one Worker request. A pending promise is shared; a rejected one is
 * dropped, so a failure is never replayed to a later caller in the same request.
 */
export function perRequest<A extends unknown[], R>(fn: (...args: A) => R): (...args: A) => R {
  const stores = new WeakMap<object, Map<string, R>>();
  return (...args: A): R => {
    const ctx = requestContext();
    const key = ctx ? argsKey(args) : null;
    if (!ctx || key === null) return fn(...args);
    let store = stores.get(ctx);
    if (!store) {
      store = new Map();
      stores.set(ctx, store);
    }
    if (store.has(key)) return store.get(key) as R;
    const result = fn(...args);
    store.set(key, result);
    if (isThenable(result)) {
      const mine = store;
      result.then(undefined, () => {
        if (mine.get(key) === result) mine.delete(key);
      });
    }
    return result;
  };
}

const slots = perRequest((_name: string, _workspace: string, _user: string): { held: Promise<unknown> | null } => ({ held: null }));

/**
 * One read for the workspace frame and the page inside it (K-1078): both draw at once, each in its own
 * transaction, and some need the same rows. The first to ask reads; the other takes its answer. The
 * key names the workspace and the user, so an answer never leaves either. When the shared read fails,
 * the other caller reads for itself in its own transaction. No request context means no sharing.
 */
export async function sharedInRequest<T>(
  tx: { ws: { id: string; userId: string } },
  name: string,
  read: () => Promise<T>,
): Promise<T> {
  const slot = slots(name, tx.ws.id, tx.ws.userId);
  if (slot.held) {
    try {
      return (await slot.held) as T;
    } catch {
      return read();
    }
  }
  const mine = read();
  slot.held = mine;
  mine.then(undefined, () => {
    if (slot.held === mine) slot.held = null;
  });
  return mine;
}
