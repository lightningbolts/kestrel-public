// K-769: the download line is honest. Chrome fires downloadprogress 0 and 1 even when its model is
// already on disk, so a turn that started "available" emits no download event at all; only a
// "downloadable" or "downloading" turn shows progress. The drawer also refuses to draw a line for
// an available turn whatever an event says.
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import type { Availability } from "@/lib/ai/client/onDevice";
import type { LanguageModelApi, LanguageModelSession, OnDeviceEvent } from "@/lib/assistant/onDevice";
import { runOnDeviceTurn } from "@/lib/assistant/onDevice";
import { DrawerView, type TurnView } from "@/components/assistant/DrawerView";
import { ON_DEVICE_COPY } from "@/lib/assistant/client/copy";

const TOOLS = [
  {
    name: "find_bills",
    description: "Find bills by state.",
    inputSchema: { type: "object", properties: { states: { type: "array" } } },
  },
];

type Listener = (event: { loaded: number }) => void;

/** A model that starts instantly, records its monitor, and answers the first prompt. */
function model(availability: Availability): {
  api: LanguageModelApi;
  fire: (loaded: number) => void;
  monitored: boolean;
} {
  const listeners: Listener[] = [];
  let monitored = false;
  const session: LanguageModelSession = {
    prompt: async () => JSON.stringify({ answer: "HB 1 moved." }),
    destroy: () => undefined,
  };
  const api: LanguageModelApi = {
    availability: async () => availability as Exclude<Availability, "unsupported">,
    create: async (options = {}) => {
      if (options.monitor) {
        monitored = true;
        options.monitor({
          addEventListener: (_type, fn) => {
            listeners.push(fn);
          },
        });
      }
      return session;
    },
  };
  return {
    api,
    fire: (loaded) => listeners.forEach((fn) => fn({ loaded })),
    get monitored() {
      return monitored;
    },
  };
}

function fetcher() {
  return (async (input: RequestInfo | URL) => {
    expect(String(input)).toBe("/api/assistant/tool");
    return Response.json({ turn: "t1", tools: TOOLS });
  }) as typeof fetch;
}

async function collect(availability: Availability, allowDownload: boolean) {
  const stub = model(availability);
  const events: OnDeviceEvent[] = [];
  const result = await runOnDeviceTurn(
    { question: "Question?", allowDownload },
    {
      languageModel: stub.api,
      fetch: fetcher(),
      origin: "https://kestrel.test",
      onEvent: (event) => events.push(event),
    },
  );
  return { stub, events, result };
}

describe("a turn that started available has nothing to download", () => {
  it("emits no download event even when Chrome fires progress 0 and 1", async () => {
    const { stub, events, result } = await collect("available", true);
    stub.fire(0);
    stub.fire(1);
    expect(events.filter((event) => event.type === "download")).toEqual([]);
    expect(result).toMatchObject({ status: "done", availability: "available" });
  });
});

describe("a real download reports its progress", () => {
  it("emits download events for a downloadable turn with the reader's click", async () => {
    const { stub, events } = await collect("downloadable", true);
    expect(stub.monitored).toBe(true);
    stub.fire(0);
    stub.fire(0.5);
    stub.fire(1);
    expect(events.filter((event) => event.type === "download")).toEqual([
      { type: "download", loaded: 0, availability: "downloadable" },
      { type: "download", loaded: 0.5, availability: "downloadable" },
      { type: "download", loaded: 1, availability: "downloadable" },
    ]);
  });
});

describe("the drawer's progress line", () => {
  const checks = { ok: true, nonEmpty: true, links: { checked: 0, unverified: [] }, numbers: { checked: 0, missing: [] }, voteWords: false };
  const base: TurnView = {
    id: "t1",
    question: "Question?",
    steps: [],
    draft: "",
    answer: "",
    checks,
    running: true,
    stopped: false,
    error: null,
    model: "chrome-built-in",
    asOf: null,
    mode: "on_device",
    limited: true,
  };

  function draw(turn: TurnView) {
    return renderToStaticMarkup(
      <DrawerView
        id="ask-kestrel-drawer"
        state="ready"
        turns={[turn]}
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
      />,
    );
  }

  it("draws nothing for an available turn even if a number arrived", () => {
    const html = draw({ ...base, download: 0.42, availability: "available" });
    expect(html).not.toContain(ON_DEVICE_COPY.download_progress.replace("{percent}", "42"));
    expect(html).not.toContain('class="ask-download-bar"');
  });

  it("still draws the line while a downloadable turn arrives", () => {
    const html = draw({ ...base, download: 0.42, availability: "downloadable" });
    expect(html).toContain("Downloading the on-device model: 42%");
  });
});
