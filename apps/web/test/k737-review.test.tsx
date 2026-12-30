// K-737 review fixes: a link is clickable only when it is a checked Kestrel page, a streaming draft
// goes through the same filter, a stopped or failed turn takes its question back out of the
// conversation, and a tool cap or provider error belongs to its turn rather than shutting the drawer.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { renderToStaticMarkup } from "react-dom/server";
import type { ComponentProps } from "react";
import { describe, expect, it } from "vitest";
import { DrawerView, type DrawerState, type TurnView } from "@/components/assistant/DrawerView";
import { ASK_COPY } from "@/lib/assistant/client/copy";
import { checkedAnswer } from "@/lib/assistant/client/view";
import { alternates, answered, asked, withdrawn } from "@/lib/assistant/client/conversation";

const WEB = join(__dirname, "..");
const read = (path: string) => readFileSync(join(WEB, path), "utf8");
const ORIGIN = "https://kestrel.test";

const checks = {
  ok: false,
  nonEmpty: true,
  links: { checked: 1, unverified: ["/bills/wa/2025-2026/hb-1000"] },
  numbers: { checked: 1, missing: [] },
  voteWords: false,
};

const turn: TurnView = {
  id: "t1",
  question: "How did HB 1000 vote?",
  steps: ["Step 1 of 20"],
  draft: "",
  answer: "See [HB 1000](/bills/wa/2025-2026/hb-1000).",
  checks: null,
  running: false,
  stopped: false,
  error: null,
  model: "claude-haiku-5-5",
  asOf: null,
};

function draw(state: DrawerState = "ready", over: Partial<ComponentProps<typeof DrawerView>> = {}) {
  return renderToStaticMarkup(
    <DrawerView
      id="ask-kestrel-drawer"
      state={state}
      turns={[turn]}
      question=""
      suggestion={null}
      busy={false}
      signInHref="/sign-in"
      origin={ORIGIN}
      onQuestion={() => undefined}
      onSubmit={() => undefined}
      onStop={() => undefined}
      onClose={() => undefined}
      onRetry={() => undefined}
      {...over}
    />,
  );
}

describe("only a checked Kestrel link stays clickable", () => {
  it("turns an outside https link into its label even when no check flagged a link", () => {
    const answer = "See [outside](https://example.com/x).";
    expect(checkedAnswer(answer, { ...checks, links: { checked: 1, unverified: [] } }, ORIGIN)).toBe("See outside.");
  });

  it("turns javascript: and protocol-relative links into their labels", () => {
    expect(checkedAnswer("[bad](javascript:alert(1))", null, ORIGIN)).toBe("bad");
    expect(checkedAnswer("[bad](//evil.com/x)", null, ORIGIN)).toBe("bad");
  });

  it("turns a flagged Kestrel link into its label", () => {
    expect(checkedAnswer("[HB 1000](/bills/wa/2025-2026/hb-1000)", checks, ORIGIN)).toBe("HB 1000");
  });

  it("keeps an unflagged relative Kestrel link", () => {
    expect(checkedAnswer("[HB 1000](/bills/wa/2025-2026/hb-1000)", null, ORIGIN)).toBe(
      "[HB 1000](/bills/wa/2025-2026/hb-1000)",
    );
  });

  it("keeps an unflagged absolute Kestrel link and drops an outside one", () => {
    expect(checkedAnswer(`[HB](${ORIGIN}/bills/x)`, null, ORIGIN)).toBe(`[HB](${ORIGIN}/bills/x)`);
    expect(checkedAnswer("[out](https://example.com/x)", null, ORIGIN)).toBe("out");
  });

  it("shows a bare outside URL as text", () => {
    expect(checkedAnswer("See https://example.com/x for more.", null, ORIGIN)).toBe(
      "See `https://example.com/x` for more.",
    );
  });
});

describe("the streaming draft uses the same filter", () => {
  it("never makes an outside link clickable mid-stream", () => {
    const html = draw("ready", {
      turns: [{ ...turn, running: true, answer: "", draft: "See [HB 1000](/bills/x) and [out](https://example.com/x)." }],
      busy: true,
    });
    // K-848 waits for final checks before activating even a local draft link.
    expect(html).toContain("HB 1000");
    expect(html).not.toContain('href="/bills/x"');
    const done = draw("ready", { turns: [{ ...turn, answer: "See [HB 1000](/bills/x) and [out](https://example.com/x)." }] });
    expect(done).toContain('href="/bills/x"');
    expect(done).not.toContain('href="https://example.com/x"');
    expect(html).not.toContain('href="https://example.com/x"');
    expect(html).toContain("out");
  });
});

describe("the conversation always alternates", () => {
  it("removes a stopped question before the next one", () => {
    let conversation = asked([], "first");
    conversation = withdrawn(conversation);
    conversation = asked(conversation, "second");
    expect(conversation).toEqual([{ role: "user", text: "second" }]);
    expect(alternates(conversation)).toBe(true);
  });

  it("adds a retried question once", () => {
    let conversation = asked([], "failed");
    conversation = withdrawn(conversation);
    conversation = asked(conversation, "failed");
    expect(conversation.filter((message) => message.role === "user")).toHaveLength(1);
    expect(alternates(conversation)).toBe(true);
  });

  it("keeps a finished answer and asks the next question after it", () => {
    let conversation = asked([], "first");
    conversation = answered(conversation, "an answer");
    conversation = asked(conversation, "second");
    expect(conversation.map((message) => message.role)).toEqual(["user", "assistant", "user"]);
  });
});

describe("a per-turn error leaves the composer usable", () => {
  it("shows a tool cap inside its turn and keeps the input ready", () => {
    const html = draw("ready", { turns: [{ ...turn, error: "tool_cap" }] }).replace(/&#x27;/g, "'");
    expect(html).toContain(ASK_COPY.tool_cap);
    expect(html).toContain(ASK_COPY.tool_cap_action);
    expect(html).not.toMatch(/<textarea[^>]*\sdisabled/);
  });

  it("shows a provider error with Try again inside its turn and keeps the input ready", () => {
    const html = draw("ready", { turns: [{ ...turn, error: "provider_error" }] });
    expect(html).toContain(ASK_COPY.provider_error);
    expect(html).toContain(`>${ASK_COPY.provider_error_action}</button>`);
    expect(html).not.toMatch(/<textarea[^>]*\sdisabled/);
  });

  it("still blocks the composer for the three account states", () => {
    for (const state of ["signed_out", "no_model", "daily_limit"] as const) {
      expect(draw(state)).toMatch(/<textarea[^>]*\sdisabled/);
    }
  });

  it("takes a tool cap and a provider error back to ready, not to a blocked state", () => {
    const drawer = read("lib/assistant/client/run.ts");
    expect(drawer).toContain('setState("ready")');
    expect(drawer).toContain("blocksComposer(shown)");
  });
});

describe("the words live in copy.ts", () => {
  it("keeps the tool fallback and every tool line in copy.ts", () => {
    const copy = read("lib/assistant/client/copy.ts");
    expect(copy).not.toContain("// COPY: Neon");
    expect(copy).toContain('tool_default: "Read a record"');
    expect(copy).toMatch(/export const TOOL_LINES: Record<string, string> = \{/);
    expect(copy).toContain('get_person: "Read a legislator"');
    expect(read("lib/assistant/client/view.ts")).not.toContain('"Read a record"');
  });

  it("keeps the first-load button and shell words there too", () => {
    const copy = read("lib/assistant/client/copy.ts");
    expect(copy).toContain("ASK_HEADER_COPY");
    expect(read("components/assistant/AskButton.tsx")).not.toMatch(/aria-label="Ask Kestrel"|>Ask Kestrel</);
    expect(read("components/assistant/DrawerShell.tsx")).not.toMatch(/aria-label="Ask Kestrel"|>Ask Kestrel</);
  });
});

describe("the signed-in header fits 375 px", () => {
  it("hides only the Workspace text link at 400 px and below, and the avatar menu still links /w", () => {
    const css = read("app/styles/controls.css");
    expect(css).toMatch(/@media \(max-width: 400px\) \{\s*\.pub-nav \.btn\.link\[href="\/w"\]\s*\{\s*display: none;\s*\}\s*\}/);
    expect(read("components/AvatarMenu.tsx")).toContain(`href="/w"`);
  });
});
