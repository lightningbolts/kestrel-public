// K-970 (decision 0867): the build stores each client reference manifest value once, shares small
// modules between routes, and keeps the browser's Supabase client out of the server build.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { runInNewContext } from "node:vm";
import { createElement } from "react";
import { renderToString } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";

// What the server build puts in place of the module: nothing.
vi.mock("@/lib/supabaseBrowser", () => ({ createBrowserClient: undefined }));

const root = join(import.meta.dirname, "..");
const script = (await import(/* @vite-ignore */ join(root, "scripts/dedupe-manifests.mjs"))) as {
  dedupeManifests(source: string): string;
};

// The shape OpenNext 1.21 writes: shared values in one `var`, then evalManifest.
const entry = (id: number, chunks: string) => `{id:${id},name:"*",chunks:${chunks},async:!1}`;
const HANDLER = `function loadManifest(path3){return path3}var v1a0=["12","static/chunks/12-abc.js"],v1a1={"/app/a \\"q\\" {.tsx":${entry(1, "v1a0")},"/app/b.tsx":${entry(2, "[]")}},v1a2={"/app/b.tsx":${entry(2, "[]")},"/app/a \\"q\\" {.tsx":${entry(1, "v1a0")}},v1a3={"/app/page":[{inlined:!1,path:"static/css/x.css"}],"/app/none":[]},v1a4={1:{"*":{id:7,name:"*",chunks:[],async:!0}}};function evalManifest(path3,shouldCache=!0){if(path3.endsWith("server/app/a/page_client-reference-manifest.js"))return globalThis.M=globalThis.M||{},globalThis.M["/a/page"]={moduleLoading:{prefix:"/_next/"},ssrModuleMapping:v1a4,edgeSSRModuleMapping:{},clientModules:v1a1,entryCSSFiles:v1a3},{M:{"/a/page":globalThis.M["/a/page"]}};if(path3.endsWith("server/app/b/page_client-reference-manifest.js"))return{M:{"/b/page":{clientModules:v1a2,entryCSSFiles:v1a3,ssrModuleMapping:v1a4}}};throw new Error("Unexpected evalManifest")}var after={clientModules:"v1a1"};`;
const PAGES = ["/x/server/app/a/page_client-reference-manifest.js", "/x/server/app/b/page_client-reference-manifest.js"];
const read = (source: string, page: string) => JSON.stringify(runInNewContext(`${source};evalManifest(${JSON.stringify(page)})`, {}));

describe("the manifest step", () => {
  it("gives every page the manifest it had, keys in the same order", () => {
    const out = script.dedupeManifests(HANDLER);
    for (const page of PAGES) expect(read(out, page)).toBe(read(HANDLER, page));
    expect(out).not.toContain("v1a0=");
    expect(out).toContain('var after={clientModules:"v1a1"};');
  });

  it("keeps a page's manifest intact while other pages load theirs", () => {
    const context: Record<string, unknown> = { pages: PAGES };
    const both = "var first=evalManifest(pages[0]),before=JSON.stringify(first);evalManifest(pages[1]);evalManifest(pages[0]);";
    runInNewContext(`${script.dedupeManifests(HANDLER)};${both}var after2=JSON.stringify(first)`, context);
    expect(context.after2).toBe(context.before);
    expect(context.before).toBe(read(HANDLER, PAGES[0]!));
  });

  it("leaves the rest of the script alone, and refuses one that still uses a value", () => {
    const same = "function other(vabc){return {clientModules:vabc}}";
    expect(script.dedupeManifests(HANDLER + same).endsWith(same)).toBe(true);
    expect(() => script.dedupeManifests(`${HANDLER}function other(){return v1a1}`)).toThrow(/used in a way/);
    expect(() => script.dedupeManifests(`${HANDLER}function other(v1a1){return {clientModules:v1a1}}`)).toThrow(/used in a way/);
  });

  it("is not fooled by its own name in a string", () => {
    const named = `${HANDLER}var s="function __kmGet( return __kmBuilt[i]=o}";`;
    expect(script.dedupeManifests(named)).not.toBe(named);
  });

  it("holds each path and entry once, however many pages list it", () => {
    const out = script.dedupeManifests(HANDLER);
    expect(out.split("/app/b.tsx").length - 1).toBe(1);
    expect(out.split("static/chunks/12-abc.js").length - 1).toBe(1);
  });

  it("builds nothing until a page asks", () => {
    const context: Record<string, unknown> = {};
    runInNewContext(script.dedupeManifests(HANDLER), context);
    expect(context.__kmNodes).toBeUndefined();
  });

  it("changes nothing when it runs twice", () => {
    const once = script.dedupeManifests(HANDLER);
    expect(script.dedupeManifests(once)).toBe(once);
  });

  it("fails the build on a shape it does not know", () => {
    expect(() => script.dedupeManifests("var x=1;")).toThrow(/evalManifest not found/);
    expect(() => script.dedupeManifests(`${HANDLER}function evalManifest(){}`)).toThrow(/evalManifest not found once/);
    expect(() => script.dedupeManifests("var x=1;function evalManifest(p){return{}}")).toThrow(/no manifest values/);
    expect(() => script.dedupeManifests(HANDLER.replace("throw new Error(", "use(v1a1);throw new Error("))).toThrow(/used in a way/);
    expect(() => script.dedupeManifests(HANDLER.replace("async:!0", "async:void 0"))).toThrow(/cannot store/);
  });
});

describe("the server build", () => {
  type Config = { resolve: { alias?: Record<string, unknown> }; plugins: unknown[]; optimization: { splitChunks: Record<string, unknown> | false } };
  const build = async (ctx: { isServer: boolean; nextRuntime?: string }) => {
    const { default: config } = await import("../next.config");
    const webpack = { NormalModuleReplacementPlugin: class {} };
    return (config.webpack as unknown as (c: Config, x: unknown) => Config)(
      { resolve: {}, plugins: [], optimization: { splitChunks: { chunks: "all" } } },
      { ...ctx, webpack },
    );
  };

  it("shares small modules between routes, in the Node build only", async () => {
    expect((await build({ isServer: true, nextRuntime: "nodejs" })).optimization.splitChunks).toMatchObject({ chunks: "all", minSize: 2000 });
    expect((await build({ isServer: true, nextRuntime: "edge" })).optimization.splitChunks).toEqual({ chunks: "all" });
    expect((await build({ isServer: false })).optimization.splitChunks).toEqual({ chunks: "all" });
  });

  it("leaves the browser's Supabase client out, and only sign-in uses it", async () => {
    expect((await build({ isServer: true, nextRuntime: "nodejs" })).resolve.alias?.["@/lib/supabaseBrowser$"]).toBe(false);
    expect((await build({ isServer: false })).resolve.alias?.["@/lib/supabaseBrowser$"]).toBeUndefined();
    expect(readFileSync(join(root, "components/SignInForm.tsx"), "utf8")).not.toContain("@supabase/ssr");
    const { SignInForm } = await import("@/components/SignInForm");
    const props = { url: "http://x.test", publishableKey: "k", next: "/w", clickSignUpUrl: "http://x.test/up" };
    for (const signUp of [false, true]) expect(renderToString(createElement(SignInForm, { ...props, signUp }))).toContain("Google");
  });
});
