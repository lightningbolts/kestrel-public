// K-1069 (decision 0933): executive orders are followed by who issues them, and a code by any part of
// it. The matcher writes the address of a changed part, so it must be the one the site gives that part.
import { describe, expect, it } from "vitest";
import { statutePath } from "@/lib/data/statutes";
import { alertChoices, FOLLOW_TARGET_KINDS, KIND_WORDS, parseTarget } from "@/lib/follow/kinds";

const WA = "ocd-jurisdiction/country:us/state:wa/government";

describe("what can be followed", () => {
  it("includes a legislature's executive orders and any part of a code", () => {
    expect(parseTarget("orders", "wa")).toEqual({ kind: "orders", target: "wa" });
    expect(parseTarget("law", `${WA}|RCW 49.46`)).toEqual({ kind: "law", target: `${WA}|RCW 49.46` });
    for (const bad of ["", "WA", "wash", "wa|1"]) expect(parseTarget("orders", bad)).toBeNull();
    expect(parseTarget("law", "RCW 49.46")).toBeNull();
  });
  it("gives every kind a name and at least one alert", () => {
    for (const kind of FOLLOW_TARGET_KINDS) {
      expect(KIND_WORDS[kind]).toBeTruthy();
      expect(alertChoices(kind).length).toBeGreaterThan(0);
    }
    expect(alertChoices("orders").map(([type]) => type)).toEqual(["order.signed", "order.status"]);
    expect(alertChoices("law").map(([type]) => type)).toEqual(["law.changed"]);
  });
});

it("opens a changed part at the address the matcher writes (tests/wa_wslws/test_k1069_order_law_alerts.py)", () => {
  expect(statutePath("wa", "RCW 49.46.020")).toBe("/law/wa/RCW-49.46.020");
  expect(statutePath("us", "42 U.S.C. 1983")).toBe("/law/us/42%20U.S.C.%201983");
  expect(statutePath("ca", "Cal. Bus. & Prof. Code § 1", "CA")).toBe("/law/ca/CA-+Cal._Bus._~26_Prof._Code_~C2~A7_1");
});
