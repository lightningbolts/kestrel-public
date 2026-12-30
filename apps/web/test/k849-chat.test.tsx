import { readFileSync } from "node:fs";
import { renderToStaticMarkup } from "react-dom/server";
import { expect, it, vi } from "vitest";
import { DrawerView, type TurnView } from "@/components/assistant/DrawerView";
import { deleteItem } from "@/components/assistant/ChatsList";
import { createUndoController } from "@/lib/assistant/client/undo";
import { atBottom, showJump } from "@/lib/assistant/client/scroll";

vi.stubGlobal("window", {});
const thread = { id: "saved", title: "Tax exemptions", updatedAt: "", messageCount: 2, workspaceId: null };
const table = "|Bill|Amount|Share|\n|---|---|---|\n|HB 1|$1,000|20%|\n|HB 2|42|5%|";
function draw(fullPage: boolean, saved: boolean, pinned = false, running = false) {
  const turn: TurnView = { id: "t", question: "Which bills?", steps: [], running, draft: running ? table : "",
    answer: running ? "" : table, checks: null, model: "test", asOf: null, stopped: false, error: null };
  return renderToStaticMarkup(<DrawerView id="ask" state="ready" fullPage={fullPage} signedIn
    turns={saved ? [turn] : []} question="" busy={running} suggestion={null} signInHref="/"
    activeThreadId={saved ? thread.id : null} list={{ status: "ready", next: null, nearCap: false, threads: [{ ...thread, pinned }] }}
    onToggleList={vi.fn()} onPinThread={vi.fn()} onExport={vi.fn()} onQuestion={vi.fn()} onSubmit={vi.fn()}
    onClose={vi.fn()} onRetry={vi.fn()} onStop={vi.fn()} />);
}

it.each([true, false])("shows the current title menu only for a saved chat (full page %s)", full => {
  const head = (html: string) => html.split('class="ask-drawer-head"')[1]!.split('class="ask-drawer-scroll')[0]!;
  const empty = head(draw(full, false));
  expect(empty).toContain("New chat");
  expect(empty).not.toContain('role="menu"');
  const open = head(draw(full, true));
  expect(open).toContain('aria-haspopup="menu"');
  expect(open).toContain("Tax exemptions");
  expect(open).toMatch(/Rename.*>Pin<.*Download as Markdown.*danger.*Delete/s);
  expect(head(draw(full, true, true))).toContain(">Unpin<");
});

it("defers the menu delete for six seconds and allows Undo", () => {
  const remove = vi.fn(), schedule = vi.fn(), onUndo = vi.fn();
  const controller = createUndoController({ schedule, clear: vi.fn(), onPending: vi.fn(), onUndo, remove });
  deleteItem(thread, thread.id, controller).props.onClick();
  expect(schedule).toHaveBeenCalledWith(expect.any(Function), 6000);
  expect(controller.pending()?.id).toBe(thread.id);
  controller.undo();
  expect(onUndo).toHaveBeenCalledWith(thread.id, true);
  expect(remove).not.toHaveBeenCalled();
});

it("separates the jump threshold from the follow threshold", () => {
  expect(showJump(299, 1000, 500)).toBe(true);
  expect(showJump(300, 1000, 500)).toBe(false);
  expect(atBottom(475, 1000, 500)).toBe(false);
  expect(atBottom(476, 1000, 500)).toBe(true);
});

it("fades the scroller and aligns numeric headers and cells during and after streaming", () => {
  for (const running of [true, false]) {
    const html = draw(true, true, false, running);
    expect(html).toContain('class="ask-drawer-scroll ask-fade"');
    expect(html).toContain('aria-label="Scroll to bottom"');
    expect(html).toContain('<div class="md-table"><table><thead><tr><th>Bill</th><th class="md-right">Amount</th>');
    expect(html.match(/<td class="md-right">/g)).toHaveLength(4);
  }
});

it("disables the jump transition for reduced motion", () => {
  const css = readFileSync("app/styles/controls.css", "utf8");
  expect(css).toMatch(/\.ask-jump \{[^}]*transition: opacity 160ms var\(--ease\)/);
  expect(css).toMatch(/@media \(prefers-reduced-motion: reduce\) \{\s*\.ask-jump \{ transition: none;/);
});
