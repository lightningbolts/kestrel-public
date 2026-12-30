// K-798: Edit appears only on the last question. It fills the composer, says so in the note row,
// Esc restores the draft that was there, and Send drops the saved pair then replaces the question
// and answer. The decisions are a plain module and the markup is rendered to a string.
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
import { DrawerView, type DrawerViewProps, type TurnView } from "@/components/assistant/DrawerView";
import { DIALOG_COPY } from "@/lib/assistant/client/dialog-copy";
import { editPlan, editSubmitPlan } from "@/lib/assistant/client/turnActions";

const turn = (over: Partial<TurnView>): TurnView => ({
  id: "t1",
  question: "What passed?",
  steps: [],
  draft: "",
  answer: "It passed.",
  checks: null,
  running: false,
  stopped: false,
  error: null,
  model: "claude-haiku-5-5",
  asOf: "2026-12-12T15:00:00.000Z",
  ...over,
});

const turns: TurnView[] = [
  turn({ id: "t1" }),
  turn({ id: "t2", question: "And then?", answer: "And then it passed." }),
];

const viewProps: DrawerViewProps = {
  id: "ask",
  state: "ready",
  turns,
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

const actionTurns = turns.map(({ question, answer, running }) => ({ question, answer, running }));

describe("where Edit appears", () => {
  it("is the last question only", () => {
    const html = renderToStaticMarkup(<DrawerView {...viewProps} />);
    expect(html.match(/aria-label="Edit"/g)).toHaveLength(1);
    expect(html.indexOf("And then?")).toBeLessThan(html.indexOf(DIALOG_COPY.edit));
    expect(html.slice(0, html.indexOf("And then?"))).not.toContain(DIALOG_COPY.edit);
  });

  it("keeps the note row reserved while it is not editing", () => {
    const html = renderToStaticMarkup(<DrawerView {...viewProps} />);
    expect(html).toContain('class="ask-composer-note"');
    expect(html).not.toContain(DIALOG_COPY.editing);
  });

  it("says it is editing when the note row is on", () => {
    const html = renderToStaticMarkup(<DrawerView {...viewProps} editing />);
    expect(html).toContain('class="ask-composer-note"');
    expect(html).toContain(DIALOG_COPY.editing);
  });
});

describe("editing the last question", () => {
  it("fills the last question and remembers the draft Esc restores", () => {
    expect(editPlan(actionTurns, false, "unsent draft")).toEqual({
      question: "And then?",
      restore: "unsent draft",
    });
    expect(editPlan(actionTurns, true, "unsent draft")).toBeNull();
    expect(editPlan([{ ...actionTurns[1]!, running: true }], false, "unsent draft")).toBeNull();
    expect(editPlan([{ question: "Only", answer: "", running: false }], false, "unsent draft")).toBeNull();
  });

  it("drops the saved pair before the edited question replaces it", async () => {
    const log: string[] = [];
    const plan = await editSubmitPlan({
      editing: true,
      value: "Edited question",
      busy: false,
      phase: "ready",
      threadId: "thread-1",
      drop: async (threadId) => {
        log.push(`delete:${threadId}`);
        return true;
      },
    });
    log.push("turn");
    expect(log).toEqual(["delete:thread-1", "turn"]);
    expect(plan).toEqual({ question: "Edited question", replace: true, saveNote: false });
  });

  it("still replaces when the DELETE fails, with the quiet save note", async () => {
    const plan = await editSubmitPlan({
      editing: true,
      value: "  Edited question  ",
      busy: false,
      phase: "ready",
      threadId: "thread-1",
      drop: async () => false,
    });
    expect(plan).toEqual({ question: "Edited question", replace: true, saveNote: true });
  });

  it("leaves a normal send alone", async () => {
    const drop = vi.fn(async () => true);
    await expect(
      editSubmitPlan({ editing: false, value: "Another", busy: false, phase: "ready", threadId: "t", drop }),
    ).resolves.toBeNull();
    expect(drop).not.toHaveBeenCalled();
  });
});
