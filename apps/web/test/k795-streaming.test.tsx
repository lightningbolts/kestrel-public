// K-795: the answer's box exists from the turn's start, one line tall, and the running line and
// the done line share one slot, so the first token and the last one never move the page.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { DrawerView, type DrawerViewProps, type TurnView } from "@/components/assistant/DrawerView";

const WEB = join(__dirname, "..");
const read = (path: string) => readFileSync(join(WEB, path), "utf8");

const turn: TurnView = {
  id: "t1",
  question: "How did H.R. 1520 vote?",
  steps: [],
  draft: "",
  answer: "",
  checks: null,
  running: true,
  stopped: false,
  error: null,
  model: "claude-haiku-5-5",
  asOf: null,
};

function draw(over: Partial<TurnView>): string {
  const props: DrawerViewProps = {
    id: "ask",
    state: "ready",
    turns: [{ ...turn, ...over }],
    question: "",
    suggestion: null,
    busy: true,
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

describe("the answer's reserved box", () => {
  it("exists before the first token", () => {
    const html = draw({});
    expect(html.match(/class="ask-answer"/g)).toHaveLength(1);
    expect(html).not.toContain("ask-answer-md");
  });

  it("is the same box as tokens append, and after the answer lands", () => {
    const first = draw({ draft: "" });
    const streamed = draw({ draft: "It passed" });
    const done = draw({ running: false, draft: "", answer: "It passed", asOf: "2026-12-11T10:00:00.000Z" });
    for (const html of [first, streamed, done]) {
      expect(html.match(/class="ask-answer"/g)).toHaveLength(1);
    }
    // K-848: the owner asked for Markdown while streaming, so the draft and the answer share
    // the Markdown box and the switch between them does not move the layout.
    expect(streamed).toContain("ask-answer-md");
    expect(done).toContain("ask-answer-md");
    for (const html of [first, streamed, done]) {
      expect(html.indexOf('class="ask-answer"')).toBeLessThan(html.indexOf('class="ask-status"'));
    }
    expect(read("components/assistant/DrawerView.tsx")).toContain('<div className="ask-answer"');
  });
});

describe("the status slot", () => {
  it("is the same node while generating and when done", () => {
    const running = draw({ running: true });
    const done = draw({ running: false, answer: "It passed.", asOf: "2026-12-11T10:00:00.000Z" });
    expect(running.match(/class="ask-status"/g)).toHaveLength(1);
    expect(done.match(/class="ask-status"/g)).toHaveLength(1);
    expect(running).toContain('data-running=""');
    expect(done).not.toContain('data-running=""');
    expect(running).toMatch(/class="ask-working"[^>]*>[\s\S]*?<svg class="ask-spinner"/);
    expect(running.match(/class="ask-spinner"/g)).toHaveLength(1);
    expect(running).toContain("ask-status-done");
    expect(done).not.toContain("ask-spinner");
    expect(done).toContain("ask-status-done");
  });

  it("cross-fades with opacity only on --ease", () => {
    const css = read("app/styles/controls.css");
    expect(css).toMatch(/\.ask-status > \* \{[^}]*transition: opacity 160ms var\(--ease\)/);
    expect(css).toMatch(/\.ask-status\[data-running\] \.ask-status-done \{[^}]*opacity: 0/);
  });
});

describe("the scroller", () => {
  it("still follows only while pinned", () => {
    const view = read("components/assistant/DrawerView.tsx");
    expect(view).toContain("if (!el || !pinned.current) return");
    expect(view).toContain("el.scrollTop = el.scrollHeight");
  });
});
