// The page suggestion sits below the empty chat's composer.
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { DrawerView, type DrawerViewProps } from "@/components/assistant/DrawerView";
import { ASK_COPY } from "@/lib/assistant/client/copy";

const props: DrawerViewProps = {
  id: "ask",
  state: "ready",
  turns: [],
  question: "next",
  suggestion: "Ask about H.R. 1520",
  busy: false,
  signInHref: "/sign-in",
  origin: "https://kestrel.test",
  modelPicker: { choice: "key", keyLabel: "Your key: Anthropic", onChange: () => undefined },
  onQuestion: () => undefined,
  onSubmit: () => undefined,
  onStop: () => undefined,
  onClose: () => undefined,
  onRetry: () => undefined,
};

describe("the composer", () => {
  it("holds one textarea, the model picker, and Send in one form", () => {
    const html = renderToStaticMarkup(<DrawerView {...props} />);
    const form = html.slice(html.indexOf('class="ask-composer"'));
    expect(form).toContain('<textarea');
    expect(form).toContain("ask-model-select");
    expect(form).toContain(`aria-label="${ASK_COPY.send}"`);
  });

  it("puts the suggestion after the composer", () => {
    const html = renderToStaticMarkup(<DrawerView {...props} />);
    expect(html).toContain('class="ask-empty"');
    expect(html).toContain('class="btn ask-suggestion"');
    expect(html).toContain("Ask about H.R. 1520");
    expect(html.indexOf("ask-suggestion")).toBeGreaterThan(html.indexOf("</form>"));
    const foot = html.slice(html.indexOf('class="ask-drawer-foot"'), html.indexOf("</form>"));
    expect(foot).not.toContain("ask-suggestion");
  });

  it("keeps the empty conversation's chip out when a turn is on screen", () => {
    const html = renderToStaticMarkup(
      <DrawerView
        {...props}
        turns={[
          {
            id: "t1",
            question: "How did H.R. 1520 vote?",
            steps: [],
            draft: "",
            answer: "It passed.",
            checks: null,
            running: false,
            stopped: false,
            error: null,
            model: "claude-haiku-5-5",
            asOf: null,
          },
        ]}
      />,
    );
    expect(html).not.toContain("ask-suggestion");
  });
});
