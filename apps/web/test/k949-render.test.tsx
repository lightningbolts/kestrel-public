// K-949: the list's own page offers Rename and Archive to editors only; the workspace tree names
// archived lists in one place with Put back for editors only.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { ListSettings } from "@/components/ListSettings";

const read = (p: string) => readFileSync(join(__dirname, "..", p), "utf8");

describe("the list controls and archived lists", () => {
  it("renders rename and archive controls for an editor", () => {
    const html = renderToStaticMarkup(<ListSettings slug="acme" list={{ id: "l1", name: "Housing" }} />);
    expect(html).toContain("Rename or archive");
    expect(html).toContain('name="name"');
    expect(html).toContain('value="Housing"');
    expect(html).toContain(">Rename</button>");
    expect(html).toContain(">Archive list</button>");
    // Archive asks nothing: no confirm field or box.
    expect(html).not.toContain("_confirmed");
  });

  it("shows the controls only to an editor and archived lists in one plain place", () => {
    const page = read("app/w/[ws]/lists/[id]/page.tsx");
    expect(page).toContain('{ws.canEdit ? <ListSettings slug={ws.slug} list={{ id: list.id, name: list.name }} /> : null}');
    expect(page).toMatch(/actions=\{\s*ws\.role === "guest" \? null : \(/);
    const layout = read("app/w/[ws]/layout.tsx");
    expect(layout).toContain("tree.archived.length > 0 && ws.role !== \"guest\"");
    expect(layout).toContain("Archived lists");
    expect(layout).toContain('{ws.canEdit ? (');
    expect(layout).toContain(">Put back</SubmitButton>");
  });

  it("routes the archived-list Undo to the put-back action", () => {
    const form = read("components/ActionForm.tsx");
    expect(form).toContain('undo.kind === "list"');
    expect(form).toContain("actions.restoreListAction(undo.slug, undo.token)");
    expect(read("lib/inPlace.ts")).toContain('"bulk" | "list"');
  });
});
