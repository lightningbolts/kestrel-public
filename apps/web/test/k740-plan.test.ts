// K-740: the two new proposal tools follow the plan rule. Team and Firm are offered
// propose_draft and propose_report; Advocate keeps K-739's four and is never offered these two;
// a free account and a client guest get no proposal tool at all. A forged call from a plan that is
// not offered the tool is refused before anything is read or written.
import { describe, expect, it } from "vitest";
import {
  DRAFT_REPORT_TOOL_NAMES,
  PROPOSAL_TOOL_NAMES,
  buildProposal,
  draftReportAllowed,
} from "@/lib/assistant/proposals";
import { toolDefsFor } from "@/lib/assistant/tools";

// Pass proposals = true so this checks the plan gate itself, not only the route's flag.
const names = (tier: "public" | "advocate" | "team" | "firm", guest = false) =>
  toolDefsFor(tier, false, guest, true).map((tool) => tool.name);

describe("who is offered the draft and report proposals", () => {
  it("offers both to Team and Firm, and K-739's four to Advocate", () => {
    for (const tier of ["team", "firm"] as const) {
      expect(names(tier)).toEqual(expect.arrayContaining([...PROPOSAL_TOOL_NAMES, ...DRAFT_REPORT_TOOL_NAMES]));
    }
    expect(names("advocate")).toEqual(expect.arrayContaining([...PROPOSAL_TOOL_NAMES]));
    for (const tool of DRAFT_REPORT_TOOL_NAMES) expect(names("advocate")).not.toContain(tool);
  });

  it("offers no proposal tool to a free account or a client guest", () => {
    for (const tier of ["public"] as const) {
      for (const tool of [...PROPOSAL_TOOL_NAMES, ...DRAFT_REPORT_TOOL_NAMES]) expect(names(tier)).not.toContain(tool);
    }
    for (const tier of ["advocate", "team", "firm"] as const) {
      for (const tool of [...PROPOSAL_TOOL_NAMES, ...DRAFT_REPORT_TOOL_NAMES]) expect(names(tier, true)).not.toContain(tool);
    }
  });

  // Decision 0755 (K-837): the on-device loop may carry the list card only, which the loop plans
  // itself and the reader confirms. Every other proposal stays out, and a guest gets none.
  it("adds only the list card to the on-device loop", () => {
    for (const tier of ["advocate", "team", "firm"] as const) {
      const onDevice = toolDefsFor(tier, true, false, true).map((tool) => tool.name);
      for (const tool of [...PROPOSAL_TOOL_NAMES, ...DRAFT_REPORT_TOOL_NAMES]) {
        if (tool === "propose_add_to_list") expect(onDevice).toContain(tool);
        else expect(onDevice).not.toContain(tool);
      }
      const guest = toolDefsFor(tier, true, true, true).map((tool) => tool.name);
      for (const tool of [...PROPOSAL_TOOL_NAMES, ...DRAFT_REPORT_TOOL_NAMES]) expect(guest).not.toContain(tool);
    }
  });
});

describe("the plan predicates", () => {
  it("keeps draft and report proposals to Team and Firm, never a guest", () => {
    expect(draftReportAllowed("public", false)).toBe(false);
    expect(draftReportAllowed("advocate", false)).toBe(false);
    expect(draftReportAllowed("team", false)).toBe(true);
    expect(draftReportAllowed("firm", false)).toBe(true);
    expect(draftReportAllowed("firm", true)).toBe(false);
  });
});

describe("a forged call is refused without a card", () => {
  it("refuses draft and report tools on an Advocate plan", async () => {
    for (const name of DRAFT_REPORT_TOOL_NAMES) {
      const built = await buildProposal(
        name,
        { workspace: "acme", bill_id: "00000000-0000-4000-8000-000000000001", title: "A draft", name: "A report" },
        { userId: "user-1", tier: "advocate", origin: "https://kestrel.test" },
      );
      expect(built.ok).toBe(false);
      if (!built.ok) expect(built.message).toMatch(/Team and Firm/);
    }
  });

  it("refuses every proposal tool on a free account and a client guest", async () => {
    for (const deps of [
      { userId: "user-1", tier: "public" as const, origin: "https://kestrel.test" },
      { userId: "user-1", tier: "firm" as const, guest: true, origin: "https://kestrel.test" },
    ]) {
      for (const name of [...PROPOSAL_TOOL_NAMES, ...DRAFT_REPORT_TOOL_NAMES]) {
        const built = await buildProposal(name, { workspace: "acme" }, deps);
        expect(built.ok).toBe(false);
      }
    }
  });
});
