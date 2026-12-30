// K-798: Regenerate appears under the last finished answer only, deletes that saved pair, then
// asks the same question with the same page and model. A failed delete still runs the turn and
// shows the existing quiet save note; the old answer is replaced, never stacked. The decisions are
// a plain module and the markup is rendered to a string, so this file needs no DOM.
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { DrawerView, type DrawerViewProps, type TurnView } from "@/components/assistant/DrawerView";
import { DIALOG_COPY } from "@/lib/assistant/client/dialog-copy";
import { regeneratePlan } from "@/lib/assistant/client/turnActions";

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

describe("where Regenerate and Edit appear", () => {
  it("shows them only on the last finished turn", () => {
    const html = renderToStaticMarkup(<DrawerView {...viewProps} />);
    expect(html.match(/aria-label="Regenerate"/g)).toHaveLength(1);
    expect(html.match(/aria-label="Edit"/g)).toHaveLength(1);
    expect(html.indexOf("And then?")).toBeLessThan(html.indexOf(DIALOG_COPY.regenerate));
  });

  it("shows neither while a turn runs", () => {
    const html = renderToStaticMarkup(
      <DrawerView {...viewProps} busy turns={[turn({ id: "t1" }), turn({ id: "t2", running: true, answer: "" })]} />,
    );
    expect(html).not.toContain(`aria-label="${DIALOG_COPY.regenerate}"`);
    expect(html).not.toContain(`aria-label="${DIALOG_COPY.edit}"`);
  });
});

describe("regenerating the last turn", () => {
  it("deletes the saved pair first, then asks the same question and replaces the answer", async () => {
    const log: string[] = [];
    const plan = await regeneratePlan({
      turns: actionTurns,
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
    expect(plan).toEqual({ question: "And then?", replace: true, saveNote: false });
    expect(plan?.question).toBe(actionTurns[actionTurns.length - 1]?.question);
  });

  it("still runs the turn when the delete fails, with the quiet save note", async () => {
    const plan = await regeneratePlan({
      turns: actionTurns,
      busy: false,
      phase: "ready",
      threadId: "thread-1",
      drop: async () => false,
    });
    expect(plan).toEqual({ question: "And then?", replace: true, saveNote: true });
  });

  it("refuses a busy turn, a running last turn, an empty answer, and a composer that is not ready", async () => {
    const drop = async () => true;
    await expect(
      regeneratePlan({ turns: actionTurns, busy: true, phase: "ready", threadId: "t", drop }),
    ).resolves.toBeNull();
    await expect(
      regeneratePlan({
        turns: [{ ...actionTurns[1]!, running: true }],
        busy: false,
        phase: "ready",
        threadId: "t",
        drop,
      }),
    ).resolves.toBeNull();
    await expect(
      regeneratePlan({
        turns: [{ question: "Only", answer: "", running: false }],
        busy: false,
        phase: "ready",
        threadId: "t",
        drop,
      }),
    ).resolves.toBeNull();
    await expect(
      regeneratePlan({ turns: actionTurns, busy: false, phase: "provider_error", threadId: "t", drop }),
    ).resolves.toBeNull();
  });
});
