// K-766: the drawer's markup for an on-device turn. The Limited label is on every on-device turn
// and never on a BYOK turn; each non-done outcome draws its one line and at most one action; the
// download draws one progress line and a transform-only bar; the blocked states still shut the
// composer while a per-turn outcome leaves it usable.
import { renderToStaticMarkup } from "react-dom/server";
import type { ComponentProps } from "react";
import { describe, expect, it } from "vitest";
import { DrawerView, type DrawerState, type TurnView } from "@/components/assistant/DrawerView";
import { ASK_COPY, ON_DEVICE_COPY } from "@/lib/assistant/client/copy";

const checks = {
  ok: true,
  nonEmpty: true,
  links: { checked: 1, unverified: [] },
  numbers: { checked: 1, missing: [] },
  voteWords: false,
};

const byok: TurnView = {
  id: "t1",
  question: "How did HB 1000 vote?",
  steps: ["Step 1 of 20", "Read a roll call"],
  draft: "",
  answer: "See [HB 1000](/bills/wa/2025-2026/hb-1000).",
  checks,
  running: false,
  stopped: false,
  error: null,
  model: "claude-haiku-5-5",
  asOf: "2026-12-10T18:00:00.000Z",
  mode: "byok",
};

function onDevice(over: Partial<TurnView> = {}): TurnView {
  return {
    ...byok,
    id: "t2",
    model: "chrome-built-in",
    mode: "on_device",
    limited: true,
    ...over,
  };
}

function draw(state: DrawerState = "ready", turns: TurnView[] = [byok], over: Partial<ComponentProps<typeof DrawerView>> = {}) {
  return renderToStaticMarkup(
    <DrawerView
      id="ask-kestrel-drawer"
      state={state}
      turns={turns}
      question=""
      suggestion={null}
      busy={false}
      signInHref="/sign-in"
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

describe("the Limited label", () => {
  it("shows the on-device model name and the Limited line on every on-device turn", () => {
    const html = draw("ready", [onDevice()]);
    expect(html).toContain("chrome-built-in");
    expect(html).toContain(ON_DEVICE_COPY.limited);
    expect(html).toContain('class="ask-limited"');
  });

  it("shows it on a stopped on-device turn too, and never on a BYOK turn", () => {
    const stopped = draw("ready", [onDevice({ stopped: true, answer: "", asOf: null })]);
    expect(stopped).toContain(ON_DEVICE_COPY.limited);
    const saved = draw("ready", [byok]);
    expect(saved).not.toContain(ON_DEVICE_COPY.limited);
    expect(saved).not.toContain('class="ask-limited"');
  });
});

describe("one line and at most one action", () => {
  it("shows TOO_LARGE with the AI model settings link", () => {
    const html = draw("ready", [onDevice({ outcome: { line: ON_DEVICE_COPY.too_large, action: "settings" } })]);
    expect(html).toContain(ON_DEVICE_COPY.too_large);
    expect(html).toContain('href="/account/ai"');
    expect(html).toContain(ASK_COPY.no_model_action);
  });

  it("shows Try again for a step limit and an unreadable answer", () => {
    for (const line of [ON_DEVICE_COPY.steps, ON_DEVICE_COPY.invalid]) {
      const html = draw("ready", [onDevice({ outcome: { line, action: "try_again" } })]);
      expect(html).toContain(line);
      expect(html).toContain(`>${ASK_COPY.provider_error_action}</button>`);
    }
  });

  it("shows a Download button for a downloadable model", () => {
    const html = draw("ready", [onDevice({ outcome: { line: ON_DEVICE_COPY.downloadable, action: "download" } })]);
    expect(html).toContain(ON_DEVICE_COPY.downloadable);
    expect(html).toContain(`>${ON_DEVICE_COPY.download}</button>`);
  });

  it("shows the model's own failure with the AI model settings link", () => {
    const html = draw("ready", [onDevice({ outcome: { line: ON_DEVICE_COPY.failed, action: "settings" } })]).replace(
      /&#x27;/g,
      "'",
    );
    expect(html).toContain(ON_DEVICE_COPY.failed);
    expect(html).toContain('href="/account/ai"');
  });
});

describe("the download's one progress line", () => {
  it("writes the percentage and moves the bar only by scaleX", () => {
    const html = draw("ready", [onDevice({ download: 0.42, asOf: null })]);
    expect(html).toContain("Downloading the on-device model: 42%");
    expect(html).toContain('class="ask-download-bar"');
    expect(html).toContain("transform:scaleX(0.42)");
    expect(html).not.toContain("width:42%");
  });

  it("stays between 0 and 100 percent", () => {
    expect(draw("ready", [onDevice({ download: -1, asOf: null })])).toContain("Downloading the on-device model: 0%");
    expect(draw("ready", [onDevice({ download: 2, asOf: null })])).toContain("Downloading the on-device model: 100%");
  });
});

describe("the composer stays usable only where it did before", () => {
  it("blocks the composer for the daily limit and the signed-out state", () => {
    for (const state of ["daily_limit", "signed_out"] as const) {
      expect(draw(state)).toMatch(/<textarea[^>]*\sdisabled/);
    }
  });

  it("leaves it usable for a per-turn on-device outcome, like a tool cap", () => {
    const html = draw("ready", [onDevice({ outcome: { line: ON_DEVICE_COPY.steps, action: "try_again" } })]);
    expect(html).not.toMatch(/<textarea[^>]*\sdisabled/);
  });
});
