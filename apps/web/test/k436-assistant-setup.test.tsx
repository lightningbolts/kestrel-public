// K-436 (decision 0494): the Account page says, step by step, how to connect Claude, ChatGPT,
// Claude Code, Cursor, and other MCP clients, with the address in a code box and a Copy button.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import type { ReactElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, describe, expect, it, vi } from "vitest";

// A tiny state store, so the test can call CopyButton as a function, click it through its props,
// and call it again, the way React would re-render it.
const store = vi.hoisted(() => ({ slots: [] as unknown[], next: 0, live: false }));
vi.mock("react", async (importOriginal) => {
  const react = await importOriginal<typeof import("react")>();
  return {
    ...react,
    useState: (<T,>(init: T) => {
      if (!store.live) return react.useState(init);
      const i = store.next++;
      if (!(i in store.slots)) store.slots[i] = init;
      const set = (v: T | ((p: T) => T)) => {
        store.slots[i] = typeof v === "function" ? (v as (p: T) => T)(store.slots[i] as T) : v;
      };
      return [store.slots[i] as T, set];
    }) as typeof react.useState,
  };
});

import { AssistantSetup, CopyButton } from "@/app/account/AssistantSetup";
import { spokenNow } from "@/components/Toast";
import { AssistantsTable } from "@/app/account/AssistantsTable";
import { siteCss } from "./k377-css";

const ADDRESS = "https://kestrel.test/mcp";
const html = renderToStaticMarkup(<AssistantSetup address={ADDRESS} />);
const text = (s: string) => s.replace(/<[^>]+>/g, "").replace(/&gt;/g, ">").replace(/&#x27;/g, "'").replace(/&quot;/g, '"').replace(/&amp;/g, "&");
const page = readFileSync(join(__dirname, "..", "app", "account", "page.tsx"), "utf8");

/** The text of each step in the section whose id is `as-<id>`, in order. */
function steps(id: string): string[] {
  const section = html.match(new RegExp(`<section id="as-${id}"[\\s\\S]*?</section>`))?.[0] ?? "";
  // A Copy button's hidden "Copied" (K-1030 SwapLabel) is not part of what a reader hears.
  return [...section.matchAll(/<li>([\s\S]*?)<\/li>/g)].map((m) => text(m[1]!.replace(/<span aria-hidden="true">[^<]*<\/span>/g, "")).replace(/Copy$/, "").trim());
}

describe("the steps to connect an assistant", () => {
  it("opens with the intro and the address in a code box", () => {
    expect(text(html)).toContain(
      "Connect an AI assistant like Claude or ChatGPT to read the bills, votes, legislators, lists, and notes you can see in your workspaces. Access is read-only, so it cannot change, track, or send anything, and you connect by signing in to Kestrel without pasting a key or password.",
    );
    expect(html).toContain("Kestrel connector address");
    expect(html).toContain(`<pre id="as-address"><code>${ADDRESS}</code></pre>`);
  });

  it("gives the four clients their steps in order", () => {
    const order = ["claude", "chatgpt", "claude-code", "other"].map((id) => html.indexOf(`<section id="as-${id}"`));
    expect(order.every((i) => i > 0)).toBe(true);
    expect([...order].sort((a, b) => a - b)).toEqual(order);
    expect(steps("claude")).toEqual([
      "Click Copy next to the address above.",
      "Open claude.ai or the Claude desktop app and go to Settings > Connectors.",
      "Click Add custom connector.",
      "Name it Kestrel, paste the address, and click Add.",
      "Click Connect, then sign in to Kestrel and approve access when the window opens.",
    ]);
    expect(steps("chatgpt")).toEqual([
      "Click Copy next to the address above.",
      "Open ChatGPT, go to Settings > Apps & Connectors > Advanced settings, and turn on Developer mode (availability varies by ChatGPT plan).",
      "Select Create (or Add) to add a connector and paste the address.",
      "Set authentication to OAuth.",
      "Sign in to Kestrel and approve access when the sign-in window opens.",
    ]);
    expect(steps("claude-code")).toEqual([
      `Run this command in your terminal:claude mcp add --transport http kestrel ${ADDRESS}`,
      "Open Claude Code and type /mcp.",
      "Choose Kestrel, then sign in and approve access when the Kestrel window opens.",
    ]);
    expect(steps("other")[0]).toBe("Open your client's MCP settings file (for Cursor, ~/.cursor/mcp.json).");
    expect(steps("other")[2]).toBe("Sign in to Kestrel and approve access when the client asks.");
    for (const label of ["Claude", "ChatGPT", "Claude Code", "Cursor and other MCP clients"]) {
      expect(html).toContain(`>${label}</button>`);
      expect(html).toContain(`>${label}</h3>`);
    }
  });

  it("puts the address in the Claude Code command and the Cursor file", () => {
    expect(html).toContain(`<code>claude mcp add --transport http kestrel ${ADDRESS}</code>`);
    const json = text(html.match(/<section id="as-other"[\s\S]*?<code>([\s\S]*?)<\/code>/)![1]!);
    expect(JSON.parse(json)).toEqual({ mcpServers: { kestrel: { url: ADDRESS } } });
    expect(json).toContain("\n"); // pretty-printed
  });

  it("lists the example questions", () => {
    expect(html).toContain("What you can ask");
    for (const q of [
      "What is the current status of [bill number]?",
      "How did [legislator name] vote on [bill number]?",
      "What changed on my lists this week?",
    ]) {
      expect(html).toContain(`<li>${q}</li>`);
    }
  });

  it("says the revoke sentence, the empty sentence, and the new toast", () => {
    expect(page).toContain("Your connected assistants appear below; click Revoke to stop an assistant&apos;s access within a minute.");
    expect(page).toContain('<AssistantSetup address={`${origin}/mcp`} />');
    expect(page).toContain('message="Assistant disconnected. Access stops within a minute."');
    expect(renderToStaticMarkup(<AssistantsTable assistants={[]} revoke={async () => {}} />)).toBe(
      '<p class="ac-empty">No AI assistants are connected yet.</p>',
    );
  });
});

describe("with scripts off and on a phone", () => {
  const css = siteCss();

  it("shows every section with scripts off, and only the chosen one with scripts on", () => {
    // The server marks the unchosen sections; only a rule under (scripting: enabled) hides them.
    expect(html).toContain('<section id="as-claude" class="as-panel"');
    expect(html.match(/data-off=""/g)?.length).toBe(3);
    expect(html).not.toMatch(/<section[^>]*hidden/);
    const before = css.slice(0, css.indexOf("@media (scripting: enabled) {\n  .as-copy"));
    expect(before).toMatch(/\.as-copy, \.as-seg \{ display: none; \}/);
    expect(before).not.toContain(".as-panel[data-off]");
    const scripted = css.slice(css.indexOf("@media (scripting: enabled) {\n  .as-copy"));
    expect(scripted).toMatch(/^@media \(scripting: enabled\) \{[^}]*\}[^}]*\}[^}]*\.as-panel\[data-off\] \{ display: none; \}/);
  });

  it("fits a 375 px screen", () => {
    expect(css).toMatch(/\.as-code pre \{[^}]*min-width: 0;[^}]*overflow-x: auto;/);
    expect(css).toMatch(/\.as-code pre code \{[^}]*overflow-wrap: anywhere;/);
    expect(css).toMatch(/@media \(max-width: 480px\) and \(scripting: enabled\) \{\s*\.as-seg \{[^}]*grid-template-columns: 1fr 1fr;/);
  });
});

describe("the Copy button", () => {
  afterEach(() => {
    store.live = false;
    store.slots = [];
    vi.unstubAllGlobals();
    vi.useRealTimers();
  });

  // K-1030 (decision 0901): the label is a SwapLabel, Copy and Copied stacked in one slot, so the
  // shown word is its `shown` and the button keeps one width.
  type Shown = ReactElement<{ shown: string; words: string[] }>;
  it("copies the address and says Copied", async () => {
    vi.useFakeTimers();
    const writeText = vi.fn(async () => undefined);
    vi.stubGlobal("navigator", { clipboard: { writeText } });
    store.live = true;
    store.next = 0;
    const first = CopyButton({ text: ADDRESS, label: "Copy" }) as ReactElement<{ onClick: () => Promise<void>; children: Shown }>;
    expect(first.props.children.props.shown).toBe("Copy");
    expect(first.props.children.props.words).toEqual(["Copy", "Copied"]);
    await first.props.onClick();
    expect(writeText).toHaveBeenCalledWith(ADDRESS);
    // K-1030 review: the fixed aria-label hides the word Copied, so the live region says it.
    expect(spokenNow()).toMatchObject({ text: "Copied", toast: false });
    store.next = 0;
    const after = CopyButton({ text: ADDRESS, label: "Copy" }) as ReactElement<{ children: Shown }>;
    expect(after.props.children.props.shown).toBe("Copied");
    vi.advanceTimersByTime(2200);
    store.next = 0;
    expect((CopyButton({ text: ADDRESS, label: "Copy" }) as ReactElement<{ children: Shown }>).props.children.props.shown).toBe("Copy");
  });

  it("stays Copy when the browser refuses", async () => {
    vi.stubGlobal("navigator", { clipboard: { writeText: async () => Promise.reject(new Error("denied")) } });
    store.live = true;
    store.next = 0;
    const button = CopyButton({ text: ADDRESS, label: "Copy" }) as ReactElement<{ onClick: () => Promise<void> }>;
    await button.props.onClick();
    store.next = 0;
    expect((CopyButton({ text: ADDRESS, label: "Copy" }) as ReactElement<{ children: Shown }>).props.children.props.shown).toBe("Copy");
  });

  it("is on the address the page shows", () => {
    expect(html).toMatch(/<pre id="as-address"><code>[^<]+<\/code><\/pre><button type="button" class="btn as-copy" aria-label="Copy the Kestrel connector address"><span class="swap"><span>Copy<\/span><span aria-hidden="true">Copied<\/span><\/span><\/button>/);
  });
});
