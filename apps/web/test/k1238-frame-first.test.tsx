// K-1238 (decision 1005): the workspace frame waits for the access check and the short reads only.
// What is new, what was viewed and the last bill arrive after it, and their failure leaves the frame
// and the page alone. Real rows, read as the web app reads them.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import type { ReactNode } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { afterAll, afterEach, beforeAll, describe, expect, it, vi } from "vitest";
import { cleanup, makeUser, makeWorkspace, tag } from "./fixtures";

const h = vi.hoisted(() => ({ userId: "" }));
vi.mock("next/navigation", () => ({
  notFound: () => {
    throw new Error("notFound");
  },
  redirect: (to: string) => {
    throw new Error(`redirect ${to}`);
  },
  usePathname: () => "/w/x",
  useRouter: () => ({ push: () => undefined, refresh: () => undefined }),
  useSearchParams: () => new URLSearchParams(),
}));
vi.mock("@/lib/auth", async (real) => ({
  ...(await real<typeof import("@/lib/auth")>()),
  requireUserId: async () => h.userId,
  sessionProfile: async () => ({ email: null, name: null, avatarUrl: null }),
}));

const views = await import("@/lib/data/views");
const { openWorkspace } = await import("@/lib/page");
const { default: Layout } = await import("@/app/w/[ws]/layout");

const t = tag();
const slug = `k1238-${t}`;
let owner: { id: string };
let outsider: { id: string };

beforeAll(async () => {
  owner = await makeUser(t, "Owner");
  outsider = await makeUser(t, "Outsider");
  await makeWorkspace(owner.id, slug, "K1238 firm");
}, 60_000);
afterEach(() => void vi.restoreAllMocks());
afterAll(() => cleanup(t), 60_000);

function hold<T>() {
  let release!: (value: T) => void;
  let fail!: (error: Error) => void;
  const promise = new Promise<T>((resolve, reject) => ((release = resolve), (fail = reject)));
  return { promise, release, fail };
}
const frame = async () => Layout({ children: <p>the page</p>, params: Promise.resolve({ ws: slug }) }) as Promise<ReactNode>;

describe("openWorkspace", () => {
  it("answers with the first part while the rest is still being read", async () => {
    h.userId = owner.id;
    const later = hold<string>();
    const out = await openWorkspace(slug, "/w", async (tx) => tx.ws.name, () => later.promise);
    expect(out.first).toBe("K1238 firm");
    later.release("late");
    expect(await out.rest).toBe("late");
  });

  it("refuses an outsider before either part is read", async () => {
    h.userId = outsider.id;
    const read = vi.fn(async () => 1);
    await expect(openWorkspace(slug, "/w", read, read)).rejects.toThrow("notFound");
    expect(read).not.toHaveBeenCalled();
  });

  it("fails when the first part fails, and not when only the rest does", async () => {
    h.userId = owner.id;
    await expect(openWorkspace(slug, "/w", () => Promise.reject(new Error("first")), async () => 1)).rejects.toThrow("first");
    const out = await openWorkspace(slug, "/w", async () => "ok", () => Promise.reject(new Error("rest")));
    expect(out.first).toBe("ok");
    await expect(out.rest).rejects.toThrow("rest");
  });
});

describe("the workspace frame", () => {
  it("draws the bar, the folders and the page before the viewed count is read", async () => {
    h.userId = owner.id;
    const count = hold<number>();
    const read = vi.spyOn(views, "viewedCount").mockReturnValue(count.promise);
    const html = renderToStaticMarkup(await frame());
    expect(read).toHaveBeenCalledOnce();
    for (const part of ["K1238 firm", "All tracked bills", "Recently viewed", "Followed legislators", "the page"]) expect(html).toContain(part);
    count.release(4321);
  });

  it("keeps the frame and the page when a late read fails", async () => {
    h.userId = owner.id;
    const error = vi.spyOn(console, "error").mockImplementation(() => undefined);
    vi.spyOn(views, "viewedCount").mockRejectedValue(new Error("slow"));
    const html = renderToStaticMarkup(await frame());
    expect(html).toContain("Recently viewed");
    expect(html).toContain("the page");
    await vi.waitFor(() => expect(error).toHaveBeenCalledWith("workspace frame: the late reads failed", expect.any(Error)));
  });
});

describe("the late dot", () => {
  it("opens from nothing, and is still under reduced motion", () => {
    const css = readFileSync(join(__dirname, "../app/styles/workspace.css"), "utf8");
    expect(css).toMatch(/@keyframes dot-late \{ from \{ width: 0; margin-right: 0;/);
    expect(css).toContain("@media (prefers-reduced-motion: reduce) { .tree .dot-late { animation: none; } }");
  });
});
