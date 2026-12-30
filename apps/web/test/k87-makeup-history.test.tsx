// K-87 (F-07, review on PR 156): the seat chart's color follows the live address, so Back and
// Forward bring back the color their page had instead of keeping the last one clicked.
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
import type { Seat } from "@/lib/seats";

let search: string | null = null;
vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: () => {} }),
  useSearchParams: () => (search === null ? null : new URLSearchParams(search)),
}));

const { MakeupChart, modeFromAddress } = await import("@/components/MakeupChart");

const modes = [
  { value: "party" as const, label: "Party", href: "/people#makeup" },
  { value: "tenure" as const, label: "Tenure", href: "/people?color=tenure#makeup" },
];
const seat = (key: string, party: string, years: number): Seat => ({
  key,
  personId: null,
  name: key,
  title: "Rep.",
  party,
  district: "1",
  position: null,
  brokeWithParty: false,
  committeeKind: "policy",
  tenureYears: years,
  termYears: 2,
  unity: null,
  onCommittee: null,
  chair: false,
});
const chart = (mode: "party" | "tenure") =>
  renderToStaticMarkup(
    <MakeupChart
      seats={[seat("a", "Democratic", 1), seat("b", "Republican", 12)]}
      mode={mode}
      modes={modes}
      label="Seats"
      center={null}
      empty={<p>none</p>}
    />,
  );
const current = (html: string) => html.match(/aria-current="page"[^>]*>([^<]+)</)?.[1];

describe("the seat chart's color follows the address (F-07)", () => {
  it("reads the color key, falls back to Party, and uses the server's color outside the router", () => {
    expect(modeFromAddress(new URLSearchParams("page=2&color=tenure"), modes, "party")).toBe("tenure");
    expect(modeFromAddress(new URLSearchParams("page=2"), modes, "tenure")).toBe("party");
    expect(modeFromAddress(new URLSearchParams("color=bogus"), modes, "tenure")).toBe("party");
    expect(modeFromAddress(null, modes, "tenure")).toBe("tenure");
  });

  it("after Back to an address with no color, the chart shows Party even if Tenure was drawn last", () => {
    // Page 2 with Tenure chosen, then Back: the address is page 1 with no color key.
    search = "";
    expect(current(chart("tenure"))).toBe("Party");
    // Forward again: the address carries the color.
    search = "page=2&color=tenure";
    expect(current(chart("party"))).toBe("Tenure");
    // Outside the router the server's color stands.
    search = null;
    expect(current(chart("tenure"))).toBe("Tenure");
  });
});
