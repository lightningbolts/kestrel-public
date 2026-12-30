import { renderToStaticMarkup } from "react-dom/server";
import { expect, it, vi } from "vitest";
import { DrawerView, type TurnView } from "@/components/assistant/DrawerView";

vi.stubGlobal("window", {});
function draw(draft: string, over: Partial<TurnView> = {}) {
  const turn: TurnView = { id: "1", question: "Question", steps: [], draft, answer: "", checks: null,
    running: true, stopped: false, error: null, model: "test", asOf: null, ...over };
  return renderToStaticMarkup(<DrawerView id="ask" state="ready" question="" turns={[turn]} busy={turn.running}
    suggestion={null} signInHref="/" origin="https://kestrel.test" onQuestion={vi.fn()} onSubmit={vi.fn()}
    onStop={vi.fn()} onClose={vi.fn()} onRetry={vi.fn()} />);
}

it("starts closed and lists all saved sources", () => {
  const sources = Array.from({ length: 130 }, (_, n) => ({ href: "/bills/" + n, label: "Bill " + n }));
  const html = draw("", { answer: "Answer", running: false, sources });
  expect(html).toContain('<details class="ask-sources"><summary>Sources (130)</summary>');
  expect(html.match(/href="\/bills\//g)).toHaveLength(130);
});

it("renders the same long memo during and after streaming", () => {
  const memo = "## Votes\n\n- **House**\n- Senate\n\n|Bill|Aye|Nay|\n|---|---|---|\n" +
    Array.from({length: 200}, (_, i) => "|HB " + i + "|2|1|").join("\n");
  const draft = draw(memo);
  expect(draft).toContain("<h5>Votes</h5>");
  expect(draft).toContain("<li><strong>House</strong></li>");
  expect(draft.match(/<tr>/g)).toHaveLength(201);
  const md = (html: string) => html.match(/<div class="md ask-answer-md">.*?<\/table>/s)?.[0];
  expect(md(draft)).toEqual(md(draw("", { answer: memo, running: false })));
});

it("holds incomplete syntax and leaves unchecked links inert", () => {
  expect(draw("**Votes")).toContain("<strong>Votes</strong>");
  expect(draw("**")).not.toContain("**");
  expect(draw("|Bill|Aye|\n|---|--")).not.toContain("|---");
  expect(draw("[HB 1](/bill")).not.toContain("](/bill");
  expect(draw("[HB 1](/bills/1) [site](https://bad.test) <https://bad.test>")).not.toMatch(/href="(\/bills|https:\/\/bad)/);
  expect(draw("```js\nconst a = 1")).toContain("<code>const a = 1</code>");
  expect(draw("", { reconnecting: true })).toContain("Reconnecting...");
});

it("collapses completed steps before the first draft paragraph", () => {
  const steps = ["Read a bill", "Read a vote"];
  const draft = draw("## Results", { steps });
  const finished = draw("", { steps, answer: "## Results", running: false });
  const header = (html: string) => html.match(/<div class="ask-response".*?<div class="ask-answer"/s)?.[0];
  expect(header(draft)).toContain('<details class="ask-worked">');
  expect(header(draft)).toEqual(header(finished));
});

it("shows a dropped connection with a retry and no provider accusation", () => {
  const html = draw("", { error: "interrupted", running: false });
  expect(html).toContain("connection dropped");
  expect(html).toContain("Try again");
  expect(html).not.toContain("provider failed");
});
