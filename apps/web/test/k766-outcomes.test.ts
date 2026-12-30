// K-766: one on-device result becomes one plain line and at most one action. The mapping is pure,
// so every stop reason, the two failures, an abort, and a done answer are checked here; the drawer's
// own integration is in k766-drawer.test.tsx and the markup in k766-view.test.tsx.
import { describe, expect, it } from "vitest";
import type { OnDeviceResult, OnDeviceStop } from "@/lib/assistant/onDevice";
import { ON_DEVICE_COPY } from "@/lib/assistant/client/copy";
import { onDeviceOutcome, onDeviceSources } from "@/lib/assistant/client/onDeviceView";

const BASE: OnDeviceResult = {
  status: "stopped",
  steps: [],
  sources: [],
  model: "chrome-built-in",
  mode: "on_device",
  limited: true,
  availability: "available",
};

function stopped(reason: OnDeviceStop): OnDeviceResult {
  return { ...BASE, status: "stopped", stopped: reason };
}

describe("each on-device outcome", () => {
  it("keeps a done answer on the existing answer path", () => {
    expect(onDeviceOutcome({ ...BASE, status: "done", answer: "An answer", checks: undefined })).toEqual({
      kind: "done",
      line: null,
      action: null,
      error: null,
      state: null,
    });
  });

  it("reuses the loop's TOO_LARGE words and points at the AI model settings", () => {
    const shown = onDeviceOutcome(stopped("context"));
    expect(shown).toMatchObject({
      kind: "context",
      line: "Too large for the on-device model. Use your own key for this question.",
      action: "settings",
      state: null,
      error: null,
    });
    expect(shown.line).toBe(ON_DEVICE_COPY.too_large);
  });

  it("offers Try again for a step limit and an unreadable answer", () => {
    expect(onDeviceOutcome(stopped("steps"))).toMatchObject({
      kind: "steps",
      line: ON_DEVICE_COPY.steps,
      action: "try_again",
    });
    expect(onDeviceOutcome(stopped("invalid"))).toMatchObject({
      kind: "invalid",
      line: ON_DEVICE_COPY.invalid,
      action: "try_again",
    });
  });

  it("maps a rate or free refusal to today's daily limit, which blocks the composer", () => {
    for (const reason of ["rate", "free"] as const) {
      expect(onDeviceOutcome(stopped(reason))).toMatchObject({
        kind: reason,
        line: null,
        action: null,
        state: "daily_limit",
        error: null,
      });
    }
  });

  it("keeps a cap and a budget inside their turn like a tool cap", () => {
    for (const reason of ["cap", "budget"] as const) {
      expect(onDeviceOutcome(stopped(reason))).toMatchObject({
        kind: reason,
        line: null,
        action: null,
        state: null,
        error: "tool_cap",
      });
    }
  });

  it("maps a 401 to the signed-out state", () => {
    expect(onDeviceOutcome(stopped("signed_out"))).toMatchObject({
      kind: "signed_out",
      line: null,
      action: null,
      state: "signed_out",
    });
  });

  it("offers the one-time Download, and Try again while it is still downloading", () => {
    expect(onDeviceOutcome(stopped("downloadable"))).toMatchObject({
      kind: "downloadable",
      line: ON_DEVICE_COPY.downloadable,
      action: "download",
    });
    expect(onDeviceOutcome(stopped("downloading"))).toMatchObject({
      kind: "downloading",
      line: ON_DEVICE_COPY.still_downloading,
      action: "try_again",
    });
  });

  it("says Chrome's model is not available when the turn failed, and marks an abort stopped", () => {
    expect(onDeviceOutcome({ ...BASE, status: "failed", availability: "unsupported" })).toMatchObject({
      kind: "failed",
      line: ON_DEVICE_COPY.failed,
      action: "settings",
    });
    expect(onDeviceOutcome({ ...BASE, status: "aborted" })).toEqual({
      kind: "aborted",
      line: null,
      action: null,
      error: null,
      state: null,
    });
  });
});

describe("the Sources an on-device turn shows", () => {
  const checks = {
    ok: true,
    nonEmpty: true,
    links: { checked: 2, unverified: ["/bills/wa/2025-2026/sb-5001"] },
    numbers: { checked: 1, missing: [] },
    voteWords: false,
  };

  it("merges the answer's checked Kestrel links with the tool results' addresses", () => {
    const sources = onDeviceSources(
      "See [HB 1000](/bills/wa/2025-2026/hb-1000).",
      checks,
      ["/bills/wa/2025-2026/hb-1000", "/people/abc", "https://example.com/x"],
      "https://kestrel.test",
    );
    expect(sources).toEqual([
      { href: "/bills/wa/2025-2026/hb-1000", label: "HB 1000" },
      { href: "/people/abc", label: "Abc" },
    ]);
  });

  it("never makes a flagged or outside address a Source", () => {
    const sources = onDeviceSources(
      "",
      checks,
      ["/bills/wa/2025-2026/sb-5001", "//evil.test/x", "javascript:alert(1)", "https://kestrel.test/votes/1"],
      "https://kestrel.test",
    );
    expect(sources).toEqual([{ href: "https://kestrel.test/votes/1", label: "Vote 1" }]);
  });
});
