// K-1235 (decision 1003), as decision 1005 changed it: a workspace page opened from an address sends
// its frame and skeleton at once, and nothing else changes: the router's own fetches wait for the whole
// page, and there a page that fails still fails before anything is sent. Files named by their content
// are kept by the browser.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import type { ReactElement, ReactNode } from "react";
import { renderToReadableStream } from "react-dom/server.browser";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { firstLoad } from "@/components/FirstLoad";

const h = vi.hoisted(() => ({ dest: "document" as string | null }));
vi.mock("next/headers", () => ({ headers: async () => new Map([["sec-fetch-dest", h.dest]]) }));

type Frame = ReactElement<{ late: boolean; children: ReactNode; skeleton: ReactElement<{ route: string }> | null }>;
const after = <T,>(ms: number, value: T) => new Promise<T>((resolve) => setTimeout(() => resolve(value), ms));
const load = async (page: Promise<string>) => (await firstLoad("/w/[ws]/insights", page)) as Frame;
const html = async (node: ReactNode) => new Response(await renderToReadableStream(node)).text();

beforeEach(() => {
  h.dest = "document";
});

describe("firstLoad", () => {
  it("never waits to see whether the page is quick (K-1238)", async () => {
    const out = await load(Promise.resolve("page"));
    expect(out.props.late).toBe(true);
    expect(await html(out)).toContain("page");
  });

  it("sends the page's skeleton first when it is opened as a document", async () => {
    let done = false;
    const page = after(120, "page").then((p) => ((done = true), p));
    const out = await load(page);
    expect(done).toBe(false);
    expect(out.props.late).toBe(true);
    expect(out.props.skeleton?.props.route).toBe("/w/[ws]/insights");
    await page;
  });

  it.each(["empty", null])("waits for the whole page when the router asks for it (%s)", async (dest) => {
    h.dest = dest;
    expect((await load(after(60, "page"))).props).toEqual({ late: false, skeleton: null, children: "page" });
  });

  it("throws what a failure threw when the router asks", async () => {
    h.dest = "empty";
    await expect(load(Promise.reject(new Error("no")))).rejects.toThrow("no");
  });
});

describe("static files", () => {
  it("are kept for a year, and only those named by their content", () => {
    const file = readFileSync(join(__dirname, "../public/_headers"), "utf8");
    const rules = file.split("\n").filter((l) => /^\//.test(l));
    expect(rules).toEqual(["/_next/static/*"]);
    expect(file).toContain("max-age=31536000, immutable");
  });
});
