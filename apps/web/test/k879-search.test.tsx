import { expect, it, vi } from "vitest";
import { renderToStaticMarkup as render } from "react-dom/server";
import { displayHeading } from "@/lib/data/statutes";
import { distinctCommittees, parseDirectory } from "@/lib/data/directory";
import { SearchList, SearchDialog } from "@/components/SearchDialog";
import { LawSearch } from "@/components/LawSearch";

vi.mock("next/navigation", () => ({ useRouter: () => ({}) }));
vi.mock("@/lib/actions/views", () => ({ recentBillsAction: async () => [] }));

it("omits empty headings and spaces bill examples once", () => {
  expect(render(<SearchList groups={[{kind:"committees", label:"Committees", items:[]}]} id="s"
    text="" shownQ="" active={0} onActive={vi.fn()} onCloseClick={vi.fn()} onAsk={vi.fn()}
    listRef={{current:null}} loading={false} workspace={null}/>)).not.toContain("Committees");
  expect(render(<SearchDialog onClose={vi.fn()} workspace={null}/>).replace(/<[^>]*>/g,"")).toContain("like HB 1427, RCW 82.04.272, or WAC 296-128-010");
});

it("searches all codes or just one and formats headings", async () => {
  for (const state of [undefined, "wa"]) {
    expect(render(await LawSearch({state, q:""}))).toContain('name="q"');
  }
  expect(displayHeading("CORPORATIONS AND ASSOCIATIONS (PROFIT) RCW US LLC")).toBe("Corporations and Associations (Profit) RCW US LLC");
});

it("keeps name queries and shows each committee once", () => {
  expect(parseDirectory({q:"Hernández Rivera"}).q).toBe("hernández rivera");
  expect(distinctCommittees([{name:"Finance"}, {name:" FINANCE "}])).toEqual([{name:"Finance"}]);
});
