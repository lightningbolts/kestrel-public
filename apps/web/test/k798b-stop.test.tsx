// K-798: Stop aborts the running turn, keeps the text that already streamed as the visible answer,
// marks it "Stopped.", gives the composer back at once, and never saves the stopped turn. The
// decision is a plain module and the view is rendered to a string, so this file needs no DOM.
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { DrawerView, type DrawerViewProps, type TurnView } from "@/components/assistant/DrawerView";
import { ASK_COPY, CHAT_COPY } from "@/lib/assistant/client/copy";
import { savesTurn, stoppedPatch } from "@/lib/assistant/client/turnActions";

const stopped: TurnView = {
  id: "t1",
  question: "How did it vote?",
  steps: [],
  draft: "Partial answer",
  answer: "",
  checks: null,
  running: false,
  stopped: true,
  error: null,
  model: "claude-haiku-5-5",
  asOf: null,
};

const props: DrawerViewProps = {
  id: "ask",
  state: "ready",
  turns: [stopped],
  question: "How did it vote?",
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

describe("Stop", () => {
  it("marks the turn stopped and never saves it", () => {
    expect(stoppedPatch()).toEqual({ running: false, stopped: true });
    expect(savesTurn("stopped")).toBe(false);
    expect(savesTurn("error")).toBe(false);
    expect(savesTurn("done")).toBe(true);
  });

  it("keeps the partial answer, shows Stopped., and frees the composer", () => {
    const html = renderToStaticMarkup(<DrawerView {...props} />);
    // The text already streamed stays as the visible answer, with the one plain note.
    expect(html).toContain("Partial answer");
    expect(html).toContain(ASK_COPY.stopped);
    // The composer is usable at once: Send is back and the input is enabled.
    expect(html).toContain(`aria-label="${ASK_COPY.send}"`);
    expect(html).not.toContain(`aria-label="${ASK_COPY.stop}"`);
    const input = /<textarea[^>]*id="ask-question"[^>]*>/.exec(html)?.[0] ?? "";
    expect(input).toContain('id="ask-question"');
    expect(input).not.toContain("disabled");
    // A stopped turn is not saved, so its quiet save line is absent, and it is not a finished
    // answer to copy.
    expect(html).not.toContain(CHAT_COPY.save_failed);
    expect(html).not.toContain("ask-copy");
  });
});
