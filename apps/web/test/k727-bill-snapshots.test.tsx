// K-727 preserves the bill panel frame and mounts. K-880 changes the pending guest prompt only.
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import type { Preset } from "@/lib/ai/client/presets";
import { AskAiReserve } from "@/components/ai/panel/AskAiReserve";
import { AskAiSection } from "@/components/ai/panel/AskAiSection";
import { PanelView, type PanelProps } from "@/components/ai/panel/PanelView";
import { initialState, reduce, type OutputView, type PanelState, type Viewer } from "@/components/ai/panel/state";

const V1 = "00000000-0000-4000-8000-000000000001";
const V2 = "00000000-0000-4000-8000-000000000002";
const PRESET: Preset = { task: "summary", audience: "public", length: "words_100", format: "paragraph", language: "en" };
const SIGNED_OUT: Viewer = { signedIn: false, model: { kind: "none" } };
const WITH_KEY: Viewer = { signedIn: true, model: { kind: "key", provider: "openai", model: "gpt-5-mini" } };

function output(over: Partial<OutputView> = {}): OutputView {
  return {
    id: "out-1",
    versionId: V2,
    compareVersionId: null,
    ...PRESET,
    presetVersion: "r1.t1.a1.l1.f1.g1",
    provider: "anthropic",
    mode: "byok",
    model: "claude-haiku-5-5",
    params: { temperature: 0.2, max_tokens: 500 },
    promptTemplate: "You explain state and federal legislation.\n\n---\n\nBill: WA HB 1000\n\n{{BILL_TEXT}}",
    textSha256: "ab".repeat(32),
    inputChars: 1200,
    textChars: 1200,
    truncated: false,
    inputTokens: 12031,
    outputTokens: 412,
    msFirstToken: 830,
    msTotal: 4210,
    finishReason: "stop",
    checks: {},
    body: "Requires landlords to give **60 days** notice.",
    visibility: "public",
    servedCount: 17,
    lastServedAt: null,
    createdAt: "2026-12-08T19:44:00.000Z",
    ...over,
  };
}

function loaded(viewer: Viewer, outputs: OutputView[], preset: Preset = PRESET): PanelState {
  return reduce(initialState(preset, viewer), { type: "loaded", outputs });
}

function props(state: PanelState, over: Partial<PanelProps> = {}): PanelProps {
  return {
    state,
    canCompare: true,
    versionLabels: { [V1]: "Original bill", [V2]: "Substitute bill" },
    textSource: "the bill text on the Legislature's website",
    votesHref: "#votes",
    signInHref: "/sign-in?redirect_url=%2Fbills%2Fwa%2F2025-2026%2Fhb-1000%23ask-ai",
    timeZone: "America/Los_Angeles",
    hrefFor: (p) => `/bills/wa/2025-2026/hb-1000?ai=${p.task}.${p.audience}.${p.length}.${p.format}.${p.language}#ask-ai`,
    onChoose: () => {},
    onPick: () => {},
    onGenerate: () => {},
    onStop: () => {},
    onRetryLoad: () => {},
    now: 0,
    ...over,
  };
}

const draw = (state: PanelState, over: Partial<PanelProps> = {}) => renderToStaticMarkup(<PanelView {...props(state, over)} />);

describe("the bill panel's markup from main", () => {
  it("the reserve", () => {
    expect(renderToStaticMarkup(<AskAiReserve />)).toMatchSnapshot();
  });

  it("each panel view", () => {
    expect(draw(initialState(PRESET, SIGNED_OUT))).toMatchSnapshot("closed");
    expect(draw(loaded(SIGNED_OUT, []))).toMatchSnapshot("signed-out");
    expect(draw(loaded(WITH_KEY, []))).toMatchSnapshot("generate");
    expect(draw(loaded(SIGNED_OUT, [output()]))).toMatchSnapshot("saved");
    const outlookTemplate =
      "Rules...\n\n<facts>\n- Current stage: In committee\n- Primary sponsor: Jane Doe (Democratic)\n" +
      "- Senate floor roll call, 2026-02-03, Final passage: 30 Aye, 19 Nay; passed\n</facts>\n\nWrite the vote outlook now.";
    expect(draw(loaded(SIGNED_OUT, [output({ task: "vote_outlook", promptTemplate: outlookTemplate })], { ...PRESET, task: "vote_outlook" }))).toMatchSnapshot(
      "vote-outlook",
    );
  });

  it("the bill section on all three mounts", () => {
    const version = { id: V2, label: "Substitute bill", hasText: true };
    const compare = { version, earlier: { id: V1, label: "Original bill", hasText: true } };
    // The public bill page: a paper section.
    expect(
      renderToStaticMarkup(
        <AskAiSection version={version} compare={compare} textSource="the bill text on the Legislature's website" votesHref="#votes" timeZone="America/Los_Angeles" />,
      ),
    ).toMatchSnapshot("mount-public");
    // The bill text page: no class, a level-3 heading inside "Bill text".
    expect(
      renderToStaticMarkup(
        <AskAiSection className="" level={3} version={version} compare={compare} textSource="the bill text on the Legislature's website" votesHref="/bills/wa/2025-2026/hb-1000#votes" timeZone="America/Los_Angeles" />,
      ),
    ).toMatchSnapshot("mount-text");
    // The workspace bill page.
    expect(
      renderToStaticMarkup(
        <AskAiSection version={version} compare={compare} textSource="the bill text on the Legislature's website" votesHref="/w/acme/bills/bill-1?tab=votes" timeZone="America/Los_Angeles" />,
      ),
    ).toMatchSnapshot("mount-workspace");
  });
});
