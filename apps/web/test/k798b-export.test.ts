// K-798: a chat exports as Markdown in the browser. The builder is pure, so its exact text, its
// file name, and its slug are pinned here; K-849 puts the download in the saved chat menu.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { DrawerView, type DrawerViewProps, type TurnView } from "@/components/assistant/DrawerView";
import { ASK_DRAFT_COPY } from "@/lib/assistant/client/ask-draft-copy";
import { chatFileName, chatMarkdown, chatSlug, exportDate } from "@/lib/assistant/client/export";

const WEB = join(__dirname, "..");
const NOW = new Date("2026-12-12T15:30:00.000Z");

const turn: TurnView = {
  id: "t1",
  question: "What passed?",
  steps: [],
  draft: "",
  answer: "The levy passed.",
  checks: null,
  running: false,
  stopped: false,
  error: null,
  model: "claude-haiku-5-5",
  asOf: "2026-12-12T15:00:00.000Z",
};

function draw(over: Partial<DrawerViewProps> = {}) {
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
    onExport: () => undefined,
    ...over,
  };
  return renderToStaticMarkup(createElement(DrawerView, props));
}

describe("the Markdown builder", () => {
  it("writes the title, the export date, each turn, and its Sources list", () => {
    const markdown = chatMarkdown(
      "Housing levy",
      [
        { question: "What passed?", answer: "The levy passed." },
        {
          question: "And the Senate?",
          answer: "It passed too.",
          sources: [{ href: "/bills/wa/2025-2026/sb-5001", label: "SB 5001" }],
        },
      ],
      NOW,
    );
    expect(markdown).toBe(
      [
        "# Housing levy",
        "",
        "Exported 2026-12-12.",
        "",
        "## You",
        "",
        "What passed?",
        "",
        "## Ask Kestrel",
        "",
        "The levy passed.",
        "",
        "## You",
        "",
        "And the Senate?",
        "",
        "## Ask Kestrel",
        "",
        "It passed too.",
        "",
        "### Sources",
        "",
        "- [SB 5001](/bills/wa/2025-2026/sb-5001)",
        "",
      ].join("\n"),
    );
  });

  it("keeps the answer's Markdown exactly as stored", () => {
    const markdown = chatMarkdown("Code", [{ question: "Show it", answer: "```js\nconst x = 1;\n```" }], NOW);
    expect(markdown).toContain("```js\nconst x = 1;\n```");
  });

  it("uses the UTC date in the date line and the file name", () => {
    expect(exportDate(NOW)).toBe("2026-12-12");
    expect(chatFileName("Housing levy", NOW)).toBe("housing-levy-2026-12-12.md");
  });
});

describe("the slug", () => {
  it("lowercases, joins words with hyphens, and drops punctuation", () => {
    expect(chatSlug("Housing levy: 2026 & more!")).toBe("housing-levy-2026-more");
    expect(chatSlug("  ESSB 5001 / Senate  ")).toBe("essb-5001-senate");
    expect(chatSlug("")).toBe("chat");
    expect(chatSlug("---")).toBe("chat");
    expect(chatSlug("a".repeat(100))).toHaveLength(60);
  });
});

describe("the header's Export button", () => {
  const saved = {
    activeThreadId: "saved",
    list: { status: "ready" as const, nearCap: false, next: null,
      threads: [{ id: "saved", title: "Housing levy", updatedAt: "", workspaceId: null, messageCount: 2 }] },
  };

  it("is disabled for an empty saved thread and absent on New chat", () => {
    const html = draw({ ...saved, turns: [], exportDisabled: true });
    expect(html).toMatch(/role="menuitem" class="ask-chat-menu-item ask-export" disabled/);
    expect(html).toContain(ASK_DRAFT_COPY.downloadMarkdown);
    expect(html).toContain('class="ask-export-icon"');
    expect(draw({ turns: [], exportDisabled: true })).not.toContain("ask-export");
  });

  it("is enabled in the keyboard menu once there is a turn", () => {
    const html = draw({ ...saved, exportDisabled: false });
    expect(html).toContain('aria-haspopup="menu"');
    expect(html).toContain('role="menuitem" class="ask-chat-menu-item ask-export">');
    expect(html).toContain(ASK_DRAFT_COPY.downloadMarkdown);
  });

  it("is how the drawer computes emptiness", () => {
    const drawer = readFileSync(join(WEB, "components/assistant/Drawer.tsx"), "utf8");
    expect(drawer).toContain("exportDisabled={turns.length === 0}");
  });
});
