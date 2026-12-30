// K-795: one collapsed steps row per turn. The old "Step 1 of 4" list is gone; inside, one line
// per tool call with its own small icon, and a refused line keeps its plain words.
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { DrawerView, type DrawerViewProps, type TurnView } from "@/components/assistant/DrawerView";
import { ASK_COPY } from "@/lib/assistant/client/copy";
import { stepKind, stepRows, stepsSummary } from "@/lib/assistant/client/view";

const base: TurnView = {
  id: "t1",
  question: "How did H.R. 1520 vote?",
  steps: ["Step 1 of 4", "Searched bills", "Step 2 of 4", "Read a bill", "Step 3 of 4", "Counted bills", "Step 4 of 4", "Refused: Read a roll call."],
  draft: "",
  answer: "It passed.",
  checks: null,
  running: false,
  stopped: false,
  error: null,
  model: "claude-haiku-5-5",
  asOf: null,
};

function draw(turn: TurnView): string {
  const props: DrawerViewProps = {
    id: "ask",
    state: "ready",
    turns: [turn],
    question: "",
    suggestion: null,
    busy: false,
    signInHref: "/sign-in",
    origin: "https://kestrel.test",
    onQuestion: () => undefined,
    onSubmit: () => undefined,
    onStop: () => undefined,
    onClose: () => undefined,
    onRetry: () => undefined,
  };
  return renderToStaticMarkup(<DrawerView {...props} />);
}

describe("one collapsible row", () => {
  it("renders one details, collapsed, with the turn's step count", () => {
    const html = draw(base);
    expect(html.match(/<details class="ask-worked">/g)).toHaveLength(1);
    expect(html).not.toMatch(/<details[^>]*\sopen/);
    expect(html).toContain("Worked through 4 steps");
  });

  it("draws one line per tool call with an icon, never the Step N of M markers", () => {
    const html = draw(base);
    expect(html.match(/class="ask-step"/g)).toHaveLength(4);
    expect(html.match(/class="ask-step"[^>]*><svg/g)).toHaveLength(4);
    expect(html).toContain("Searched bills");
    expect(html).toContain("Read a bill");
    expect(html).toContain("Counted bills");
    expect(html).not.toContain("Step 1 of 4");
    expect(html).not.toContain("Step 2 of 4");
  });

  it("keeps a refused line's plain words and its own icon", () => {
    const html = draw(base);
    expect(html).toContain('data-kind="failed"');
    expect(html).toContain("Read a roll call");
    expect(html).not.toContain("Refused: Read a roll call");
  });

  it("says 1 step, not 1 steps", () => {
    expect(draw({ ...base, steps: ["Read a bill"] })).toContain("Worked through 1 step");
    expect(draw({ ...base, steps: ["Read a bill"] })).not.toContain("Worked through 1 steps");
  });
});

describe("while the turn runs", () => {
  it("shows completed steps followed by one writing indicator", () => {
    const html = draw({ ...base, running: true, answer: "" });
    expect(html.split("Writing answer...")).toHaveLength(2);
    expect(html.match(/class="ask-step"/g)).toHaveLength(5);
    expect(html).not.toContain("<details");
    expect(html).toContain('class="ask-spinner"');
    expect(html).toContain('class="ask-status"');
  });

  it("still says Working... before its first tool call", () => {
    const html = draw({ ...base, steps: ["Step 1 of 4"], running: true, answer: "" });
    expect(html).toContain('class="ask-working"');
    expect(html.split(ASK_COPY.working)).toHaveLength(2);
    expect(html).not.toContain("Step 1 of 4");
  });
});

describe("the pure lines", () => {
  it("classifies search, read, count, and refused lines", () => {
    expect(stepKind("Searched bills")).toBe("search");
    expect(stepKind("Compared votes")).toBe("search");
    expect(stepKind("Read a bill")).toBe("read");
    expect(stepKind("Counted bills")).toBe("count");
    expect(stepKind("Ran a query")).toBe("count");
    expect(stepKind("Refused: Read a bill.")).toBe("refused");
  });

  it("drops the old progress markers and strips a refused prefix", () => {
    expect(stepRows(["Step 1 of 4", "Refused: Read a bill."])).toEqual([{ text: "Read a bill", kind: "refused" }]);
  });

  it("writes the singular and plural summaries", () => {
    expect(stepsSummary(1, false)).toBe("Worked through 1 step");
    expect(stepsSummary(795, false)).toBe("Worked through 795 steps");
    expect(stepsSummary(1, true)).toBe("Working... 1 step");
    expect(stepsSummary(795, true)).toBe("Working... 795 steps");
  });
});
