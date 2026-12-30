import { expect, it, vi } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";
import { elements, harness, render } from "./k435-hooks";
vi.mock("react", async orig => (await import("./k435-hooks")).mockReact(await orig<Record<string, unknown>>()));
const { ActionCard } = await import("@/components/assistant/ActionCard");

it("replaces completed controls with row results and keeps Undo", async () => {
  harness.reset();
  const items = ["A", "B"].map(label => ({ kind: "add_to_list", args: {}, label }));
  const props = {
    card: { id: "id", workspace: { id: "ws", name: "Test" }, items },
    onRun: async ({label}: {label: string}) => label === "A" ? { ok: true, message: "Tracking A", undo: true } : { ok: false, message: "Failed" },
    onUndo: vi.fn(), onDismiss: vi.fn(),
  };
  const confirm = elements(render(ActionCard, props)).find(n => n.props.className === "btn primary")!;
  (confirm.props.onClick as () => void)();
  await Promise.resolve();
  await Promise.resolve();
  const html = renderToStaticMarkup(render(ActionCard, props));
  expect(html).not.toContain('type="checkbox"');
  expect(html).not.toContain('class="btn primary"');
  expect(html).toContain("Tracking A");
  expect(html).toContain(">Undo<");
  expect(html).toContain('data-failed=""');
});
