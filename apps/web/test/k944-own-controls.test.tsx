// K-944: the list forms use Kestrel's own menus and check boxes, and still send the
// same field names, with or without scripts (server markup is what a reader without scripts gets).
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
import { ListRules } from "@/components/ListRules";

vi.mock("@/lib/actions/ruleFollows", () => ({
  addListRuleAction: { bind: () => () => {} },
  removeListRuleAction: { bind: () => () => {} },
  updateListRuleAction: { bind: () => () => {} },
}));

const names = (html: string, tag: string) => [...html.matchAll(new RegExp(`<${tag}\\b[^>]*?\\bname="([^"]+)"`, "g"))].map((m) => m[1]);

describe("a listed rulemaking's form", () => {
  it("sends owner, position, and note from Kestrel's menus", () => {
    const html = renderToStaticMarkup(
      <ListRules
        slug="a"
        listId="l"
        rows={[{ id: "r", kind: "rulemaking", target: "j|1", label: "WSR 1", path: "/rules", assigneeId: null, position: "monitor", note: null, stage: null, nextOn: null }]}
        suggested={[]}
        owners={[{ value: "u", label: "Ana" }]}
        canEdit
        reads={[]}
      />,
    );
    expect(names(html, "select")).toEqual(["assignee", "position"]);
    expect(names(html, "input")).toContain("note");
    expect(html).not.toMatch(/<select(?![^>]*sel-native)/);
  });
});
