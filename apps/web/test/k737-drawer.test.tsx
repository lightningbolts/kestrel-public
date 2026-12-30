// K-737: the drawer's states, steps, answer links, Sources, checks line, model and as-of line, and
// the suggestion. The view is pure, so every state renders on the server here.
import { renderToStaticMarkup } from "react-dom/server";
import type { ComponentProps } from "react";
import { describe, expect, it } from "vitest";
import { DrawerView, type DrawerState, type TurnView } from "@/components/assistant/DrawerView";
import { ASK_COPY } from "@/lib/assistant/client/copy";
import { isToolCapMessage } from "@/lib/assistant/client/view";
import { suggestionFor } from "@/lib/assistant/client/suggestion";

const checks = {
  ok: false,
  nonEmpty: true,
  links: { checked: 2, unverified: ["https://example.com/x"] },
  numbers: { checked: 1, missing: [] },
  voteWords: false,
};

const turn: TurnView = {
  id: "t1",
  question: "How did HB 1000 vote?",
  steps: ["Step 1 of 20", "Read a roll call", "Searched bills"],
  draft: "",
  answer: "See [HB 1000](/bills/wa/2025-2026/hb-1000) and [outside](https://example.com/x).",
  checks,
  running: false,
  stopped: false,
  error: null,
  model: "claude-haiku-5-5",
  asOf: "2026-12-10T18:00:00.000Z",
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
      signInHref="/sign-in?redirect_url=%2Fbills"
      origin="https://kestrel.test"
      onQuestion={() => undefined}
      onSubmit={() => undefined}
      onStop={() => undefined}
      onClose={() => undefined}
      onRetry={() => undefined}
      {...over}
    />,
  );
}

describe("the drawer's states", () => {
  it("offers example questions before sign-in", () => {
    const html = draw("signed_out", { turns: [] });
    expect(html).toContain("Example questions");
    expect(html).toContain('href="/sign-up?redirect_url=%2Fbills"');
  });

  it("asks a signed-out reader to sign in", () => {
    const html = draw("signed_out");
    expect(html).toContain(ASK_COPY.signed_out);
    expect(html).toContain('href="/sign-in?redirect_url=%2Fbills"');
    expect(html).toContain(ASK_COPY.signed_out_action);
    expect(html).toContain("disabled");
  });

  it("sends a reader with no model to the AI key settings", () => {
    const html = draw("no_model");
    expect(html).toContain(ASK_COPY.no_model);
    expect(html).toContain('href="/account/ai"');
    expect(html).toContain(ASK_COPY.no_model_action);
  });

  it("names the daily limit and offers Close", () => {
    const html = draw("daily_limit").replace(/&#x27;/g, "'");
    expect(html).toContain(ASK_COPY.daily_limit);
    expect(html).toContain(`>${ASK_COPY.daily_limit_action}</button>`);
  });

  it("names the tool cap and offers Close", () => {
    const html = draw("tool_cap").replace(/&#x27;/g, "'");
    expect(html).toContain(ASK_COPY.tool_cap);
    expect(html).toContain(`>${ASK_COPY.tool_cap_action}</button>`);
  });

  it("names a provider error and offers Try again", () => {
    const html = draw("provider_error");
    expect(html).toContain(ASK_COPY.provider_error);
    expect(html).toContain(`>${ASK_COPY.provider_error_action}</button>`);
  });
});

describe("one turn on screen", () => {
  it("uses the bill title and recovers person and vote labels from older saved answers", () => {
    const bill = "/bills/wa/2025-2026/hb-1960";
    const html = draw("ready", { turns: [{
      ...turn,
      answer: "[bill](" + bill + ") [Lee](/people/1) [House passage](/votes/2)",
      checks: { ...checks, links: { ...checks.links, labels: { ["https://kestrel.test" + bill]: "HB 1960 — Housing" } } },
      sources: [bill, "/people/1", "/votes/2"].map((href) => ({ href, label: href })),
    }] });
    const sources = html.slice(html.indexOf("ask-sources"));
    expect(sources).toContain('href="' + bill + '">HB 1960 — Housing</a>');
    expect(sources).toContain('href="/people/1">Lee</a>');
    expect(sources).toContain('href="/votes/2">House passage</a>');
  });

  it("shows the question and one collapsed row for the step lines (K-795)", () => {
    const html = draw();
    expect(html).toContain(turn.question);
    expect(html).toContain('class="ask-worked"');
    expect(html).toContain("Worked through 2 steps");
    for (const step of ["Read a roll call", "Searched bills"]) expect(html).toContain(step);
    expect(html).not.toContain("Step 1 of 20");
  });

  it("keeps Kestrel links clickable and shows a flagged link as text with the checks line", () => {
    const html = draw();
    expect(html).toContain('href="/bills/wa/2025-2026/hb-1000"');
    expect(html).not.toContain('href="https://example.com/x"');
    expect(html).toContain("outside");
    expect(html).toContain("Links not in the records read are shown as text: 1.");
  });

  it("lists only the checked Kestrel page as a Source", () => {
    const html = draw();
    expect(html).toContain(ASK_COPY.sources);
    expect(html.slice(html.indexOf("ask-sources"))).toContain('href="/bills/wa/2025-2026/hb-1000">HB 1000</a>');
    expect(html).toContain('href="/bills/wa/2025-2026/hb-1000"');
    expect(html).not.toContain('href="https://example.com/x"');
  });

  it("names the model and the as-of time", () => {
    const html = draw();
    expect(html).toContain("claude-haiku-5-5");
    expect(html).toContain(ASK_COPY.as_of);
    expect(html).toContain("<time");
  });

  it("offers the page's suggestion before the first question", () => {
    const html = draw("ready", { turns: [], suggestion: "Ask about HB 1000" });
    expect(html).toContain('class="btn ask-suggestion"');
    expect(html).toContain("Ask about HB 1000");
  });

  it("shows Stop while a turn runs and no Send", () => {
    const html = draw("ready", { turns: [{ ...turn, running: true, answer: "", asOf: null }], busy: true, question: "next" });
    expect(html).toContain(ASK_COPY.stop);
    expect(html).not.toContain(`aria-label="${ASK_COPY.send}"`);
    expect(html).toContain("Writing answer...");
    expect(html.match(/class="ask-spinner"/g)).toHaveLength(1);
  });
});

describe("the page-aware suggestion", () => {
  it("asks about a bill by its number, and about a person by name", () => {
    expect(suggestionFor("/bills/wa/2025-2026/hb-1000", "A long official title", "HB 1000")).toBe("Ask about HB 1000");
    expect(suggestionFor("/people/abc", "Rep. Ann Example", null)).toBe("Ask about Rep. Ann Example");
    expect(suggestionFor("/committees/abc", "House Ways and Means", null)).toBe("Ask about House Ways and Means");
    expect(suggestionFor("/votes/abc", "Final passage", null)).toBe("Ask about Final passage");
    expect(suggestionFor("/dashboards/wa", "Washington", null)).toBe("Ask about Washington");
    expect(suggestionFor("/dashboards/districts/wa", "District map", null)).toBe("Ask about District map");
  });

  it("offers nothing on a page with no subject", () => {
    expect(suggestionFor("/bills", "Bills", null)).toBeNull();
    expect(suggestionFor("/people/abc", "Legislator not found", null)).toBeNull();
  });

  it("recognises the MCP daily cap's line", () => {
    expect(isToolCapMessage("You have used today's 100 Kestrel calls on the Public plan. The count starts again at midnight UTC.")).toBe(true);
    expect(isToolCapMessage("There is no result handle r1 in this turn.")).toBe(false);
  });
});
