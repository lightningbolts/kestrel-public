import { readFileSync } from "node:fs";
import { renderToStaticMarkup } from "react-dom/server";
import { expect, it } from "vitest";
import { Markdown } from "@/components/Markdown";

const css = readFileSync(new URL("../app/styles/controls.css", import.meta.url), "utf8");

it("keeps short table cells on one line and lets long ones wrap between words", () => {
  const html = renderToStaticMarkup(
    <Markdown numericColumns source={"| Bill | Date | Vote |\n| --- | --- | --- |\n| HB 2179 - Port workers PERS membership | Mar 12, 2026 | Aye |"} />,
  );
  expect(html).toMatch(/<td class="md-nowrap">Mar 12, 2026<\/td>/);
  expect(html).toMatch(/<td class="md-nowrap">Aye<\/td>/);
  expect(html).toMatch(/<td>HB 2179 - Port workers PERS membership<\/td>/);
  expect(renderToStaticMarkup(<Markdown source={"| A |\n| --- |\n| Aye |"} />)).not.toContain("md-nowrap");
  expect(css).toMatch(/\.ask-answer-md \.md-table :is\(th, td\) \{ overflow-wrap: normal; word-break: normal; \}/);
  expect(css).toMatch(/\.ask-answer-md \.md-table \.md-nowrap \{ white-space: nowrap; \}/);
});

it("gives the model picker its own row when the composer is under 640 px", () => {
  expect(css).toMatch(/\.ask-drawer-foot \{[^}]*container-type: inline-size;/);
  expect(css).toMatch(/@container \(max-width: 639px\) \{\s*\.ask-composer \{ flex-wrap: wrap; \}\s*\.ask-model \{ order: -1; flex: 1 0 100%; max-width: 100%; \}/);
});
