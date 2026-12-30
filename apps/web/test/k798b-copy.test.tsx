// K-798: Copy on a finished answer takes its Markdown source, a fenced code block gets its own
// icon button, the old hidden-textarea fallback works, and a total failure says so in the same
// reserved slot. The buttons are rendered to a string and the copy paths are plain functions, so
// this file needs no DOM.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, describe, expect, it, vi } from "vitest";
import { CopyAnswer } from "@/components/assistant/CopyButton";
import { DrawerView, type DrawerViewProps, type TurnView } from "@/components/assistant/DrawerView";
import { DIALOG_COPY } from "@/lib/assistant/client/dialog-copy";
import {
  copyLabel,
  copyText,
  createCopyController,
  hiddenTextareaCopy,
  type TextareaDoc,
} from "@/lib/assistant/client/clipboard";

const WEB = join(__dirname, "..");
const ANSWER = "It passed.\n\n```js\nconst x = 1;\n```";

const turn: TurnView = {
  id: "t1",
  question: "What passed?",
  steps: [],
  draft: "",
  answer: ANSWER,
  checks: null,
  running: false,
  stopped: false,
  error: null,
  model: "claude-haiku-5-5",
  asOf: "2026-12-12T15:00:00.000Z",
};

const props: DrawerViewProps = {
  id: "ask",
  state: "ready",
  turns: [turn],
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

const timers = {
  schedule: (run: () => void, ms: number) => setTimeout(run, ms) as unknown,
  clear: (handle: unknown) => clearTimeout(handle as ReturnType<typeof setTimeout>),
};

function fakeDoc(execCommand: () => boolean) {
  const area = {
    value: "",
    style: { position: "", top: "", left: "", opacity: "" },
    setAttribute: vi.fn(),
    select: vi.fn(),
    remove: vi.fn(),
  };
  const doc: TextareaDoc = {
    createElement: vi.fn(() => area),
    body: { appendChild: vi.fn() },
    execCommand: vi.fn(execCommand),
  };
  return { doc, area };
}

afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
});

describe("the answer's Copy button", () => {
  it("copies the answer's Markdown source, not the Sources or checks", async () => {
    const writeText = vi.fn(async (text: string) => {
      expect(text).toBe(ANSWER);
    });
    const fallback = vi.fn(() => true);
    await expect(copyText(ANSWER, { clip: { writeText }, fallback })).resolves.toBe(true);
    expect(writeText).toHaveBeenCalledWith(ANSWER);
    expect(writeText.mock.calls[0]?.[0]).toContain("```js");
    expect(fallback).not.toHaveBeenCalled();
  });

  it("keeps Copy failed in the same slot when both mechanisms fail", async () => {
    vi.useFakeTimers();
    const onChange = vi.fn();
    const control = createCopyController({
      copy: async () => false,
      ...timers,
      onChange,
    });
    control.copy("Some text");
    await Promise.resolve();
    await Promise.resolve();
    expect(control.status).toBe("failed");
    expect(copyLabel(control.status)).toBe(DIALOG_COPY.copy_failed);
    await vi.advanceTimersByTimeAsync(1_500);
    expect(control.status).toBe("idle");
    expect(copyLabel(control.status)).toBe(DIALOG_COPY.copy);
  });

  it("shows Copied for 1.5 s in the one label slot", async () => {
    vi.useFakeTimers();
    const copy = vi.fn(async () => true);
    const control = createCopyController({ copy, ...timers, onChange: () => undefined });
    control.copy(ANSWER);
    await Promise.resolve();
    await Promise.resolve();
    expect(copy).toHaveBeenCalledWith(ANSWER);
    expect(control.status).toBe("copied");
    expect(copyLabel(control.status)).toBe(DIALOG_COPY.copied);
    await vi.advanceTimersByTimeAsync(1_499);
    expect(control.status).toBe("copied");
    await vi.advanceTimersByTimeAsync(1);
    expect(control.status).toBe("idle");
  });

  it("renders the Copy label in the answer's one reserved slot", () => {
    const html = renderToStaticMarkup(<CopyAnswer text={ANSWER} />);
    expect(html).toContain('class="btn link small ask-copy ask-icon-button"');
    expect(html).toContain('class="ask-copy-label"');
    expect(html).toContain(`>${DIALOG_COPY.copy}<`);
  });
});

describe("a fenced code block", () => {
  it("draws its own copy button and its source has no fences", () => {
    const html = renderToStaticMarkup(<DrawerView {...props} />);
    expect(html).toContain('class="ask-code-copy ask-icon-button"');
    expect(html).toContain(`aria-label="${DIALOG_COPY.copy_code}"`);
    const code = /<code>([\s\S]*?)<\/code>/.exec(html)?.[1] ?? "";
    expect(code).toContain("const x = 1;");
    expect(code).not.toContain("```");
  });
});

describe("the fallback and the reserved slot", () => {
  it("uses the hidden textarea when the Clipboard API refuses", async () => {
    const { doc, area } = fakeDoc(() => true);
    expect(hiddenTextareaCopy("fallback text", doc)).toBe(true);
    expect(area.value).toBe("fallback text");
    expect(doc.execCommand).toHaveBeenCalledWith("copy");
    expect(area.select).toHaveBeenCalledTimes(1);
    expect(area.remove).toHaveBeenCalledTimes(1);

    const fallback = vi.fn((text: string) => hiddenTextareaCopy(text, doc));
    await expect(
      copyText("fallback text", { clip: { writeText: async () => Promise.reject(new Error("denied")) }, fallback }),
    ).resolves.toBe(true);
    expect(fallback).toHaveBeenCalledWith("fallback text");
  });

  it("reports false when no mechanism can copy", async () => {
    const { doc } = fakeDoc(() => false);
    expect(hiddenTextareaCopy("nowhere", doc)).toBe(false);
    expect(hiddenTextareaCopy("nowhere", null)).toBe(false);
    await expect(
      copyText("nowhere", { clip: { writeText: async () => Promise.reject(new Error("denied")) }, fallback: () => false }),
    ).resolves.toBe(false);
  });

  it("reserves the label's width and overlays the code button without changing height", () => {
    const css = readFileSync(join(WEB, "app/styles/controls.css"), "utf8").replace(/\/\*[\s\S]*?\*\//g, "");
    const rule = (selector: string) => {
      const escaped = selector.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
      return new RegExp(`(?:^|\\n)\\s*${escaped}\\s*\\{([^}]*)\\}`).exec(css)?.[1] ?? "";
    };
    expect(rule(".ask-copy-label")).toMatch(/min-width:\s*11ch/);
    expect(rule(".ask-answer-md .ask-code-wrap")).toMatch(/position:\s*relative/);
    expect(rule(".ask-answer-md .ask-code-wrap .ask-code")).toMatch(
      /padding-right:\s*calc\(var\(--control-h-sm\) \+ 84px\)/,
    );
    const copy = rule(".ask-code-copy");
    expect(copy).toMatch(/position:\s*absolute/);
    expect(copy).toMatch(/height:\s*var\(--control-h-sm\)/);
    expect(copy).not.toMatch(/(^|[;\s])width\s*:/);
    expect(rule(".ask-code-copy-label")).toMatch(/min-width:\s*11ch/);
  });
});
