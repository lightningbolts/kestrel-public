// K-1227 (decision 0995): administering-office scope guidance, coordinated & role-noun subject
// scope in coversOf(), 1-state headline capitalization, and l13 -> l14 versioning.
import { describe, expect, it } from "vitest";
import { asPolicyTopic, type StoredLaw } from "@/lib/topics/law/compare";
import { LAW_VERSION, OLDER_LAW_VERSIONS, readAnswers, readPrompt, type LawPlan } from "@/lib/topics/law/plan";
import { coversOf, subjectTold } from "@/lib/topics/law/scope";
import { lowerLead } from "@/lib/topics/policies";

const answer = (key: string, label: string) => ({ key, label, short: `set ${label}` });

describe("K-1227: coordinated subjects, role nouns, administering offices, and 1-state headlines", () => {
  it("treats unqualified coordinated unions containing the named subject as general (all)", () => {
    const told = subjectTold(
      "What restrictions apply to the use of automated tools by health benefit plans in coverage determinations?",
      "Prohibited as sole basis",
      ["Disclosure required"],
      ["automated tools"],
    );
    const law = "Health plans and carriers shall not use automated tools as the sole basis for denying coverage.";
    expect(coversOf({ covers: "some", who: "health plans and carriers", limit: "Health plans and carriers" }, [law], told))
      .toEqual({ scope: "all" });
  });

  it("keeps coordinated phrases narrow when qualified, when limit is qualified, or when only a shared modifier matches", () => {
    const told = subjectTold(
      "What restrictions apply to the use of automated tools by health benefit plans in coverage determinations?",
      "Prohibited as sole basis",
      [],
      ["automated tools"],
    );
    const qualifiedLaw = "Health plans and carriers with over 500 enrollees shall not use automated tools as the sole basis.";
    expect(coversOf({ covers: "some", who: "health plans and carriers with over 500 enrollees", limit: "with over 500 enrollees" }, [qualifiedLaw], told))
      .toMatchObject({ scope: "some" });
    expect(coversOf({ covers: "some", who: "health plans and carriers", limit: "health plans and carriers with over 500 enrollees" }, [qualifiedLaw], told))
      .toMatchObject({ scope: "some" });

    const sharedModifierLaw = "Health and disability insurers shall not use automated tools as the sole basis.";
    expect(coversOf({ covers: "some", who: "health and disability insurers", limit: "Health and disability insurers" }, [sharedModifierLaw], told))
      .toMatchObject({ scope: "some" });
  });

  it("treats minor account holders as general when minors are named, without confusing distinct groups like providers vs recipients", () => {
    const told = subjectTold(
      "What disclosures apply to interactive systems interacting with consumers or minors?",
      "Non-human status disclosure",
      [],
      ["interactive system"],
    );
    const minorLaw = "An operator must clearly disclose to minor account holders that the system is automated.";
    expect(coversOf({ covers: "some", who: "minor account holders", limit: "minor account holders" }, [minorLaw], told))
      .toEqual({ scope: "all" });

    const accountOnlyLaw = "An operator must clearly disclose to account holders that the system is automated.";
    expect(coversOf({ covers: "some", who: "account holders", limit: "account holders" }, [accountOnlyLaw], told))
      .toMatchObject({ scope: "some", who: "account holders" });

    const medicaidTold = subjectTold("What reporting duties apply to Medicaid providers?", "Required", []);
    const recipientLaw = "Rules for Medicaid recipients require an annual notice.";
    expect(coversOf({ covers: "some", who: "Medicaid recipients", limit: "Medicaid recipients" }, [recipientLaw], medicaidTold))
      .toMatchObject({ scope: "some", who: "Medicaid recipients" });
  });

  it("still marks genuinely narrow subsets like disability insurers or mental health suppliers as some", () => {
    const plan: LawPlan = {
      name: "automated review",
      terms: ["automated review"],
      policies: [{
        key: "review",
        label: "Health Plan Limits",
        question: "What restrictions apply to health benefit plans using automated review?",
        help: "Counts restrictions on health benefit plans.",
        about: ["automated review"],
        answers: [answer("ban", "Prohibited as sole basis")],
      }],
    };
    const law = {
      cite: "§ 10123",
      heading: "Disability insurers",
      body: "A disability insurer shall not use automated review as the sole basis for a coverage denial.",
    };
    const got = readAnswers(JSON.stringify({
      readings: [{
        policy: "review",
        answer: "ban",
        value: "shall not use automated review",
        cite: "§ 10123",
        quotes: ["A disability insurer shall not use automated review as the sole basis for a coverage denial."],
        covers: "some",
        who: "a disability insurer",
        limit: "A disability insurer",
      }],
      none: [],
    }), plan, [law])!;
    expect(got.readings).toMatchObject([{ answer: "ban", scope: "some", who: "a disability insurer" }]);
  });

  it("tells models in COVERS that administering or enforcing offices do not make a statewide rule narrow", () => {
    const plan: LawPlan = { name: "kites", terms: ["kite", "kites"], policies: [{ key: "a", label: "A", question: "Q?", help: "H.", answers: [answer("x", "Inventory required")] }] };
    const { system } = readPrompt(plan, "Ohio", [{ cite: "§ 1", heading: null, body: "x" }], [], "kites");
    expect(system).toContain("Naming the official, board or department that administers, enforces or carries out a statewide rule");
  });

  it("formats 1-state answer labels without breaking leading acronyms or multi-word proper titles", () => {
    expect(lowerLead("Attorney General enforcement")).toBe("Attorney General enforcement");
    expect(lowerLead("Supreme Court review")).toBe("Supreme Court review");
    expect(lowerLead("AI disclosure required")).toBe("AI disclosure required");
    expect(lowerLead("U.S. standards apply")).toBe("U.S. standards apply");
    expect(lowerLead("Require AI disclosure")).toBe("require AI disclosure");
    expect(lowerLead("Require Medicaid coverage")).toBe("require Medicaid coverage");
    expect(lowerLead("Non-human status disclosure")).toBe("non-human status disclosure");
    expect(lowerLead("Prohibited as sole basis")).toBe("prohibited as sole basis");
  });

  it("bumps LAW_VERSION to l15 and treats l13 as older (verified) rather than unchecked", () => {
    expect(LAW_VERSION).toBe("l15");
    expect(OLDER_LAW_VERSIONS[0]).toBe("l13");
    const stored: StoredLaw = {
      key: "kites",
      version: "l13",
      again: { read: [] },
      plan: { name: "kites", terms: ["kite", "kites"], policies: [{ key: "a", label: "A", question: "Q?", help: "H.", kinds: true, answers: [answer("x", "X")] }] },
      states: [{ abbr: "oh", readings: [{ policy: "a", answer: "x", value: "X", cite: "§ 1", quote: "is X" }], sections: 1, readOn: "2026-12-28", model: "m" }],
      held: ["oh"],
    };
    const topic = asPolicyTopic(stored, "2026-12-28");
    expect(topic.generated).toMatchObject({ older: true });
    expect(topic.generated?.unchecked).toBeUndefined();
  });
});
