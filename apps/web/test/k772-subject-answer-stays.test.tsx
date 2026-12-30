// K-772: a finished on-device answer about a subject stays on screen. The panel is driven through
// its own hooks (as K-766 drives the drawer), so the real Generate handler runs against a mocked
// on-device runner and a read-back that misses the new row: the answer must not vanish until a
// reload. A key run keeps its own done output unchanged, and the finished answer fades in over
// one wrapper with no motion under prefers-reduced-motion.
import { readFileSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import type { ReactElement, ReactNode } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

type Slot = { value: unknown };
type Effect = { deps?: unknown[]; cleanup?: void | (() => void) };

const h = {
  on: false,
  slots: [] as Slot[],
  memos: [] as { deps?: unknown[]; value: unknown }[],
  callbacks: [] as { deps?: unknown[]; fn: unknown }[],
  effects: [] as Effect[],
  at: 0,
  mAt: 0,
  cAt: 0,
  eAt: 0,
  pending: [] as (() => void)[],
  reset() {
    this.slots = [];
    this.memos = [];
    this.callbacks = [];
    this.effects = [];
    this.at = 0;
    this.mAt = 0;
    this.cAt = 0;
    this.eAt = 0;
    this.pending = [];
  },
};

function changed(next?: unknown[], prev?: unknown[]): boolean {
  if (!prev || !next || next.length !== prev.length) return true;
  return next.some((value, i) => !Object.is(value, prev[i]));
}

function mockReact(real: Record<string, unknown>): Record<string, unknown> {
  const when =
    <F extends (...a: never[]) => unknown>(name: string, fake: F) =>
    (...args: Parameters<F>) =>
      h.on ? fake(...args) : (real[name] as F)(...args);
  const effect =
    (fake: (fn: () => void | (() => void), deps?: unknown[]) => void) =>
    (fn: () => void | (() => void), deps?: unknown[]) => {
      if (!h.on) return fake(fn, deps);
      const i = h.eAt++;
      const prev = h.effects[i];
      if (prev && !changed(deps, prev.deps)) return;
      prev?.cleanup?.();
      h.effects[i] = { deps };
      h.pending.push(() => {
        h.effects[i]!.cleanup = fn();
      });
    };
  return {
    ...real,
    useState: when("useState", (init: unknown) => {
      const i = h.at++;
      if (!h.slots[i]) h.slots[i] = { value: typeof init === "function" ? (init as () => unknown)() : init };
      const slot = h.slots[i]!;
      return [
        slot.value,
        (value: unknown) => {
          slot.value = typeof value === "function" ? (value as (p: unknown) => unknown)(slot.value) : value;
        },
      ];
    }),
    useReducer: when("useReducer", (reducer: (s: unknown, a: unknown) => unknown, initialArg: unknown, init?: (a: unknown) => unknown) => {
      const i = h.at++;
      if (!h.slots[i]) h.slots[i] = { value: typeof init === "function" ? init(initialArg) : initialArg };
      const slot = h.slots[i]!;
      return [slot.value, (action: unknown) => {
        slot.value = reducer(slot.value, action);
      }];
    }),
    useRef: when("useRef", (init: unknown) => {
      const i = h.at++;
      if (!h.slots[i]) h.slots[i] = { value: { current: init } };
      return h.slots[i]!.value;
    }),
    useMemo: when("useMemo", (fn: () => unknown, deps?: unknown[]) => {
      const i = h.mAt++;
      const prev = h.memos[i];
      if (prev && !changed(deps, prev.deps)) return prev.value;
      const value = fn();
      h.memos[i] = { deps, value };
      return value;
    }),
    useCallback: when("useCallback", (fn: unknown, deps?: unknown[]) => {
      const i = h.cAt++;
      const prev = h.callbacks[i];
      if (prev && !changed(deps, prev.deps)) return prev.fn;
      h.callbacks[i] = { deps, fn };
      return fn;
    }),
    useEffect: when("useEffect", effect((fn) => void fn())),
    useLayoutEffect: when("useLayoutEffect", effect((fn) => void fn())),
    useId: when("useId", () => ":k772:"),
    useContext: when("useContext", (ctx: { _currentValue?: unknown }) => ctx._currentValue),
    useSyncExternalStore: when("useSyncExternalStore", (_s: unknown, client: () => unknown) => client()),
  };
}

const PERSON = "11111111-1111-4111-8111-111111111111";
const PAGE_AS_OF = "2026-12-09T12:00:00.000Z";
const FACTS_AS_OF = "2026-12-08T12:00:00.000Z";
const BODY = "This legislator voted on 412 roll calls.";

const saved = vi.hoisted(() => ({ key: null as null | { provider: "openai"; model: string; key: string }, onDevice: false }));
const answer = vi.hoisted(() => ({ done: null as null | ((input: Record<string, unknown>) => Promise<unknown>) }));
const od = vi.hoisted(() => ({ run: null as null | ((input: Record<string, unknown>) => Promise<unknown>) }));

vi.mock("react", async (orig) => mockReact(await orig<Record<string, unknown>>()));
vi.mock("@/lib/ai/client/keys", () => ({ getKey: () => saved.key }));
vi.mock("@/lib/ai/client/generate", () => ({
  generateAnswer: (input: Record<string, unknown>) => answer.done!(input),
}));
vi.mock("@/lib/ai/client/onDevice", () => ({
  ON_DEVICE_MODEL: "chrome-built-in",
  onDeviceAvailability: async () => "available",
}));
vi.mock("@/lib/ai/client/onDeviceSubject", () => ({
  warmSubjectOnDevice: async () => undefined,
  coolSubjectOnDevice: () => undefined,
  runSubjectOnDevice: (input: Record<string, unknown>) => od.run!(input),
}));

const { AskAiSubjectPanel } = await import("@/components/ai/panel/AskAiSubjectPanel");
const { SubjectPanelView } = await import("@/components/ai/panel/SubjectPanelView");
const { initialState, reduce, shownOutput } = await import("@/components/ai/panel/subject-state");
type PanelState = import("@/components/ai/panel/subject-state").PanelState;
type SubjectOutputView = import("@/lib/ai/server/store").SubjectOutputView;
type SubjectPreset = import("@/lib/ai/subjects/presets").SubjectPreset;
type Viewer = import("@/components/ai/panel/subject-state").Viewer;

const WEB = resolve(dirname(fileURLToPath(import.meta.url)), "..");

const PERSON_PRESET: SubjectPreset = { task: "person_profile", audience: "public", length: "words_100", format: "paragraph", language: "en" };

const INPUT = {
  label: "Rep. Ana Ruiz (D), Washington House District 15",
  facts: {
    text: "- Party: Democratic\n- Voting record, 2027-28 session: voted on 412 roll calls",
    facts: [
      { kind: "profile", text: "Party: Democratic", href: `/people/${PERSON}` },
      { kind: "votes", text: "Voting record, 2027-28 session: voted on 412 roll calls", href: `/people/${PERSON}#votes` },
    ],
    asOf: FACTS_AS_OF,
  },
};

function subjectOutput(over: Partial<SubjectOutputView> = {}): SubjectOutputView {
  return {
    id: "run-1",
    subjectKind: "person",
    subjectId: PERSON,
    ...PERSON_PRESET,
    presetVersion: "s1.person.t1.a1.l1.f1.g1",
    provider: "on_device",
    mode: "on_device",
    model: "chrome-built-in",
    params: {},
    promptTemplate: "",
    textSha256: "",
    factsSha256: "",
    factsAsOf: FACTS_AS_OF,
    facts: INPUT.facts.facts,
    inputChars: 900,
    textChars: 900,
    truncated: false,
    inputTokens: null,
    outputTokens: null,
    msFirstToken: 120,
    msTotal: 900,
    finishReason: null,
    checks: {},
    body: BODY,
    visibility: "private",
    clientScoped: false,
    servedCount: 0,
    lastServedAt: null,
    createdAt: "2026-12-08T19:44:00.000Z",
    ...over,
  };
}

/** The read-back: the outputs route's answer, a failed read, or a server row. */
function stubFetch(outputs: () => Response): void {
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string) => {
      const u = String(url);
      if (u.startsWith("/api/ai/input")) return Response.json(INPUT);
      if (u.startsWith("/api/ai/outputs")) return outputs();
      throw new Error(`unexpected fetch: ${u}`);
    }),
  );
}

function signedIn(): void {
  vi.stubGlobal("document", {
    cookie: "sb-test-auth-token=1",
    activeElement: null,
    querySelector: () => null,
    documentElement: { style: {}, classList: { add: () => undefined, remove: () => undefined } },
  });
}

function stubWindow(): void {
  vi.stubGlobal("window", {
    location: { pathname: `/people/${PERSON}`, search: "", href: `https://kestrel.test/people/${PERSON}`, origin: "https://kestrel.test" },
    history: { state: null, replaceState: () => undefined },
    localStorage: {
      getItem: (key: string) => (key === "kestrel.ai.onDevice" && saved.onDevice ? "1" : null),
    },
  });
}

function render<P>(component: (props: P) => ReactNode, props: P): ReactNode {
  h.on = true;
  h.at = 0;
  h.mAt = 0;
  h.cAt = 0;
  h.eAt = 0;
  h.pending = [];
  try {
    return component(props);
  } finally {
    h.on = false;
  }
}

function runEffects(): void {
  const pending = h.pending;
  h.pending = [];
  for (const run of pending) run();
}

function elements(node: ReactNode): ReactElement<Record<string, unknown>>[] {
  if (Array.isArray(node)) return node.flatMap(elements);
  if (typeof node !== "object" || node === null || !("props" in node)) return [];
  const element = node as ReactElement<Record<string, unknown>>;
  return [element, ...elements(element.props.children as ReactNode)];
}

function panel(tree: ReactNode): ReactElement<Record<string, unknown>> {
  const found = elements(tree).find((el) => el.type === SubjectPanelView);
  if (!found) throw new Error("no subject panel");
  return found;
}

const props = { subject: { kind: "person" as const, id: PERSON, asOf: PAGE_AS_OF }, timeZone: "America/Los_Angeles" };

function mount(): ReactNode {
  render(AskAiSubjectPanel, props);
  runEffects();
  return render(AskAiSubjectPanel, props);
}

/** Enough turns of the event loop for the input read, the runner, the read-back, and the save. */
async function settle(): Promise<void> {
  for (let i = 0; i < 16; i += 1) await new Promise((resolve) => setTimeout(resolve, 0));
}

/** Generate an on-device answer, then draw the panel from the state it leaves behind. */
async function generateOnDevice(outputs: () => Response): Promise<string> {
  saved.key = null;
  saved.onDevice = true;
  od.run = async (input) => {
    (input.onDelta as (text: string) => void)("This legislator ");
    (input.onDelta as (text: string) => void)("voted on 412 roll calls.");
    return { ok: true, id: "run-1", body: BODY, msFirstToken: 120, msTotal: 900 };
  };
  stubFetch(outputs);
  let tree = mount();
  (panel(tree).props.onGenerate as () => void)();
  await settle();
  tree = render(AskAiSubjectPanel, props);
  const markup = renderToStaticMarkup(tree as ReactElement);
  expect(panel(tree).props.state).toBeTruthy();
  return markup;
}

beforeEach(() => {
  h.reset();
  saved.key = null;
  saved.onDevice = false;
  answer.done = null;
  od.run = null;
  vi.stubGlobal("IntersectionObserver", undefined);
  signedIn();
  stubWindow();
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("a finished on-device answer", () => {
  it("stays on screen when the read-back returns no outputs", async () => {
    const markup = await generateOnDevice(() => Response.json({ outputs: [] }));
    expect(markup).toContain(BODY);
    // The streaming box is gone; the saved answer is in its place.
    expect(markup).not.toContain('aria-busy="true"');
  });

  it("stays on screen when the read-back fails", async () => {
    const markup = await generateOnDevice(() => new Response("{}", { status: 503 }));
    expect(markup).toContain(BODY);
    expect(markup).not.toContain('aria-busy="true"');
  });

  it("shows the server's own row when the read-back has it", async () => {
    const server = subjectOutput({ body: "The server's saved answer." });
    const markup = await generateOnDevice(() => Response.json({ outputs: [server] }));
    expect(markup).toContain("The server&#x27;s saved answer.");
    expect(markup).not.toContain(BODY);
  });
});

describe("a key run's done answer", () => {
  it("shows the done output unchanged", async () => {
    saved.key = { provider: "openai", model: "gpt-5-mini", key: "sk-test" };
    answer.done = async () => ({
      kind: "done",
      output: subjectOutput({ provider: "openai", mode: "byok", model: "gpt-5-mini", visibility: "public", body: "The key's saved answer." }),
    });
    stubFetch(() => Response.json({ outputs: [] }));
    let tree = mount();
    (panel(tree).props.onGenerate as () => void)();
    await settle();
    tree = render(AskAiSubjectPanel, props);
    expect(renderToStaticMarkup(tree as ReactElement)).toContain("The key&#x27;s saved answer.");
  });
});

describe("the loaded list", () => {
  const viewer: Viewer = { signedIn: true, model: { kind: "on_device" } };

  it("never drops the answer picked after a generation", () => {
    let state: PanelState = reduce(initialState(PERSON_PRESET, viewer), {
      type: "start",
      onDevice: true,
      stage: { step: "text" },
      at: 0,
    });
    state = reduce(state, { type: "done", output: subjectOutput({ id: "new-1", body: "Mine." }) });
    expect(state.picked).toBe("new-1");
    state = reduce(state, { type: "loaded", outputs: [subjectOutput({ id: "old-1", body: "Older." })] });
    expect(shownOutput(state)?.id).toBe("new-1");
    expect(state.picked).toBe("new-1");
    // A read that has the picked answer keeps the server's row.
    const server = subjectOutput({ id: "new-1", body: "The server's row." });
    state = reduce(state, { type: "loaded", outputs: [server] });
    expect(shownOutput(state)?.body).toBe("The server's row.");
    expect(state.picked).toBe("new-1");
  });
});

describe("the hand-off from the stream", () => {
  it("fades the finished answer in with an opacity transition, and not under reduced motion", () => {
    const css = readFileSync(join(WEB, "app/styles/bill-page.css"), "utf8");
    const rule = (sel: string) => new RegExp(`${sel.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")} \\{([^}]*)\\}`).exec(css)?.[1] ?? "";
    // The wrapper is shared with the bill panel and keeps its rule; the stream box holds the height.
    expect(rule(".ask-ai-answer")).not.toMatch(/min-height/);
    expect(rule(".ask-ai-stream")).toMatch(/min-height:\s*8rem/);
    expect(rule(".ask-ai-answer-finish")).toMatch(/transition:\s*opacity\s+160ms\s+var\(--ease\)/);
    const guarded = /@media \(prefers-reduced-motion: reduce\) \{([^}]*\.ask-ai-answer-finish[^}]*)\}/.exec(css)?.[1] ?? "";
    expect(guarded).toMatch(/transition:\s*none/);
  });
});
