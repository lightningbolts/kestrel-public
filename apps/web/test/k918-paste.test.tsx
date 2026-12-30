import { createRequire } from "node:module";
import type { ComponentProps } from "react";
import type { ReactFormState } from "react-dom/client";
import { renderToReadableStream } from "react-dom/server";
import { expect, it, vi } from "vitest";
import type { AddBills } from "@/app/w/[ws]/lists/[id]/AddBills";
import Insights from "@/app/w/[ws]/insights/page";

type Props = ComponentProps<typeof AddBills>;
const paste = vi.hoisted(() => ({ send: vi.fn(), tracked: 0 }));
const tx = {
  ws: { slug: "acme", id: "ws", name: "Acme", plan: "firm", role: "editor", canEdit: true },
  client: { query: async (sql: string, params: unknown[]) => {
    if (sql.includes("from app.watchlist_items")) return { rows: [{ tracked: paste.tracked }] };
    if (sql.includes('as "clientId"')) {
      expect(params).toEqual(["ws", "l1"]);
      return { rows: [{ id: "l1", clientId: "client" }] };
    }
    if (sql.includes("from app.watchlists")) return { rows: [
      { id: "l1", name: "Housing", holder: "Schools" },
      { id: "l2", name: "Housing", holder: "Acme" },
    ] };
    if (sql.includes("regexp_replace")) return { rows: [] };
    if (sql.includes("from core.bills")) return { rows: [
      { idx: 0, id: "1", identifier: "HB 1" },
      { idx: 2, id: "1", identifier: "HB 1" },
      { idx: 3, id: "2", identifier: "HB 2" },
      { idx: 3, id: "3", identifier: "HB 2" },
    ] };
    if (sql.includes("insert into app.watchlist_items")) {
      expect(params.slice(1, 4)).toEqual(["l1", ["1"], "client"]);
      if (paste.tracked) return { rows: [] };
      paste.tracked = 1;
      return { rows: [{ id: "1" }] };
    }
    if (sql.includes("from core.jurisdictions")) return { rows: [{ id: "wa", name: "Washington", abbr: "wa" }] };
    throw new Error(sql);
  } },
};
const load = (_user: string, _slug: string, fn: (value: typeof tx) => unknown) => fn(tx);
vi.mock("@/lib/page", async orig => ({ ...await orig<object>(), loadWorkspace: (...args: Parameters<typeof load>) => load(...args) }));
vi.mock("@/lib/db", async orig => ({ ...await orig<object>(), inWorkspace: (...args: Parameters<typeof load>) => load(...args) }));
vi.mock("@/lib/auth", async orig => ({ ...await orig<object>(), requireUserId: () => "user" }));
vi.mock("@/lib/live/notify", () => ({ live: () => ({ bind: (fn: unknown) => fn, send: paste.send }) }));
vi.mock("next/navigation", () => ({ useRouter: () => ({}), usePathname: () => "/w/acme/insights" }));

// Vitest does not compile "use server". Register the real action for React's native POST markup.
let submit: Props["action"];
vi.mock("@/app/w/[ws]/lists/[id]/AddBills", async orig => {
  const { AddBills } = await orig<typeof import("@/app/w/[ws]/lists/[id]/AddBills")>();
  const { registerServerReference } = createRequire(import.meta.url)("next/dist/compiled/react-server-dom-webpack/client.node");
  return { AddBills: (props: Props) => {
    submit = props.action;
    registerServerReference(submit, "paste");
    return <AddBills {...props} />;
  } };
});

async function documentFor(url: string, formState?: ReactFormState) {
  const page = await Insights({
    params: Promise.resolve({ ws: "acme" }),
    searchParams: Promise.resolve(Object.fromEntries(new URL(url, "https://example.org").searchParams)),
  });
  const stream = await renderToReadableStream(page, { formState });
  await stream.allReady;
  return new Response(stream).text();
}

it("restores a mixed native POST on a fresh Insights render after the first insert", async () => {
  const html = await documentFor("/w/acme/insights?list=l1");
  expect(html).toContain("Housing (Schools)");
  // The paste form keeps its permalink; Start with a topic is the first form on the page now (K-966).
  const url = [...html.matchAll(/<form[^>]*action="([^"]+)"/g)]
    .map((m) => m[1]!.replaceAll("&amp;", "&"))
    .find((action) => action.includes("paste=1"))!;
  expect(url).toBeTruthy();
  const key = html.match(/name="\$ACTION_KEY" value="([^"]+)"/)![1]!.replaceAll("&amp;", "&");
  const form = new FormData();
  form.set("jurisdiction", "wa");
  form.set("bills", "HB 1, bad, HB 1, HB 2");
  const state = await submit(undefined, form);
  expect(state.added).toEqual(["HB 1"]);
  expect(paste.send).toHaveBeenCalledWith("track", ["l1"], { client: "client" });
  const response = await documentFor(url, [state, key, "paste", 0] as unknown as ReactFormState);
  expect(response).toMatch(/<textarea[^>]*>bad<\/textarea>/);
  expect(response).toContain("Multiple bills matched HB 2");
  expect(response.replaceAll("<!-- -->", "")).toContain("Duplicate entries skipped: HB 1");
  const retry = await submit(state, form);
  expect(paste.send).toHaveBeenCalledTimes(1);
  expect(retry.already).toEqual(["HB 1"]);
  const limited = { ...retry, truncated: ["HB 201"], overLimit: ["SB 9"] };
  expect(await documentFor(url, [limited, key, "paste", 0] as unknown as ReactFormState))
    .toMatch(/<textarea[^>]*>bad, HB 201, SB 9<\/textarea>/);
});
