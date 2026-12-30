import { renderToStaticMarkup } from "react-dom/server";
import { expect, it } from "vitest";
import { edgeLabel } from "@/components/BillGraph";
import { RelatedBillsBox } from "@/components/MachineText";
import type { RelatedBill } from "@/lib/data/machineText";

const bill: RelatedBill = {
  billId: "1", href: "/bills/or/2025/sb-1", identifier: "SB 1", title: "Water rights",
  jurisdictionName: "Oregon", abbr: "or", sessionName: "2025 Regular", sameJurisdiction: false,
  rank: 1, similarity: 0.91, computedAt: new Date("2026-01-10T12:00Z"), policy: true,
};
const render = (related: RelatedBill[]) =>
  renderToStaticMarkup(<RelatedBillsBox related={related} jurisdictionName="Washington" />);

it("keeps policy scores out of the shared wording labels", () => {
  const html = render([bill]);
  for (const label of ["Similar policy", "Machine-matched by meaning.", "OR SB 1", "2025 Regular", "Water rights", "As of"]) {
    expect(html).toContain(label);
  }
  expect(html).not.toContain("%");
  expect(html).not.toContain("highest overlap");
  expect(edgeLabel("policy", 0.91)).toBe("");
});

it("omits empty groups and keeps shared text first", () => {
  const text = { ...bill, billId: "2", policy: false };
  expect(render([])).toBe("");
  expect(render([text])).not.toContain("Similar policy");
  const both = render([bill, text]);
  expect(both.indexOf("Similar policy")).toBeGreaterThan(both.indexOf("Other legislatures"));
});

it("keeps the policy graph source and label independent of text overlap", async () => {
  const { billGraph } = await import("@/lib/data/billGraph");
  const { BillConnectionsList } = await import("@/components/BillConnections");
  const center = { id: "0", identifier: "HB 2", title: "Water", abbr: "wa", session: "2025", sessionName: "2025", path: "/bills/wa/2025/hb-2" };
  const graph = await billGraph({
    async query<T>(sql: string) {
      if (sql.includes("core.policy_directions")) return { rows: [] as T[] };
      if (sql.includes("ml.policy_matches")) {
        return { rows: [{ ...bill, otherId: bill.billId, path: bill.href, session: "2025" }] as T[] };
      }
      return { rows: (sql.includes("core.bill_relations") ? [] : [center]) as T[] };
    },
  }, center.id);
  expect(graph!.edges).toEqual([{ from: center.id, to: bill.billId, kind: "policy" }]);
  expect(graph!.policyAt).toBe(bill.computedAt.toISOString());
  expect(graph!.relatedAt).toBeNull();
  const html = renderToStaticMarkup(<BillConnectionsList graph={graph!} />);
  expect(html).toContain("Same subject");
  expect(html).not.toContain("%");
});
