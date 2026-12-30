// K-1218 (decision 0985): `next start` keeps no answer from one request to the next. The real
// @opennextjs/cloudflare runs here, with its context stored the two ways the package stores it.
import { AsyncLocalStorage } from "node:async_hooks";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import { dirname, join } from "node:path";
import { getCloudflareContext } from "@opennextjs/cloudflare";
import { afterEach, describe, expect, it } from "vitest";
import { perRequest, requestContext, sharedInRequest } from "@/lib/requestCache";

const KEY = Symbol.for("__cloudflare-context__");
const tx = { ws: { id: "w1", userId: "u1" } };
const reader = () => {
  let n = 0;
  return async () => ++n;
};

afterEach(() => {
  delete (globalThis as Record<symbol, unknown>)[KEY];
});

describe("the request context", () => {
  it("is none when one context serves the whole process, as under next start", async () => {
    (globalThis as Record<symbol, unknown>)[KEY] = { env: {}, cf: {}, ctx: {} };
    expect(getCloudflareContext().ctx).toBeTruthy();
    expect(requestContext()).toBeNull();
    const memo = perRequest(reader());
    expect([await memo(), await memo()]).toEqual([1, 2]);
    const read = reader();
    expect([await sharedInRequest(tx, "folders", read), await sharedInRequest(tx, "folders", read)]).toEqual([1, 2]);
  });

  it("is each request's own in a Worker, where an answer is still shared within the request", async () => {
    const als = new AsyncLocalStorage<object>();
    Object.defineProperty(globalThis, KEY, { configurable: true, get: () => als.getStore() });
    const read = perRequest(reader());
    const request = () => als.run({ env: {}, cf: {}, ctx: {} }, async () => [await read(), await read()]);
    expect(await request()).toEqual([1, 1]);
    expect(await request()).toEqual([2, 2]);
    expect(requestContext()).toBeNull();
  });

  it("is stored by the installed OpenNext in those two ways", () => {
    const dist = dirname(dirname(createRequire(import.meta.url).resolve("@opennextjs/cloudflare")));
    expect(readFileSync(join(dist, "cli/templates/init.js"), "utf8")).toMatch(
      /defineProperty\(globalThis, Symbol\.for\("__cloudflare-context__"\), \{\s*get\(\)/,
    );
    const node = readFileSync(join(dist, "api/cloudflare-context.js"), "utf8");
    expect(node).toContain('Symbol.for("__cloudflare-context__")');
    expect(node).toContain("global[cloudflareContextSymbol] = cloudflareContext;");
  });
});
