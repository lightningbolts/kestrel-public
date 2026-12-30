// K-816: "How has Chris Corry voted recently?" called get_person_votes with a made-up id. The
// question's person takes the place of an id that is not real.
import { describe, expect, it } from "vitest";
import { fillPersonFromQuestion, personInQuestion } from "@/lib/assistant/subjectArgs";

describe("the person a question names (K-816)", () => {
  it("finds a name, past question words, titles, and states", () => {
    expect(personInQuestion("How has Chris Corry voted recently?")).toBe("Chris Corry");
    expect(personInQuestion("Who is Chris Corry?")).toBe("Chris Corry");
    expect(personInQuestion("What bills has Senator Jamie Pedersen sponsored?")).toBe("Jamie Pedersen");
    expect(personInQuestion("Has Washington Rep. Chris Corry voted on HB 1960?")).toBe("Chris Corry");
    expect(personInQuestion("How many bills has New York enacted?")).toBeNull();
    expect(personInQuestion("Find Washington bills about data centers")).toBeNull();
  });

  it("replaces a made-up or missing id, and keeps a real one or the person's own name", () => {
    const q = "How has Chris Corry voted recently?";
    expect(fillPersonFromQuestion("get_person_votes", { person_id: "a1b2c3d4e5f6", limit: 10 }, q)).toEqual({ person_id: "Chris Corry", limit: 10 });
    expect(fillPersonFromQuestion("get_person_votes", {}, q)).toEqual({ person_id: "Chris Corry" });
    const id = "0b9a3f7e-1c2d-4e5f-8a9b-0c1d2e3f4a5b";
    expect(fillPersonFromQuestion("get_person_votes", { person_id: id }, q)).toEqual({ person_id: id });
    expect(fillPersonFromQuestion("get_person_votes", { person_id: "Corry" }, q)).toEqual({ person_id: "Corry" });
    expect(fillPersonFromQuestion("get_person", { name: "Chris Corry" }, q)).toEqual({ name: "Chris Corry" });
    expect(fillPersonFromQuestion("get_bill", { bill_id: "x" }, q)).toEqual({ bill_id: "x" });
    expect(fillPersonFromQuestion("get_person", { person_id: "abc" }, "Who sponsored HB 1960?")).toEqual({ person_id: "abc" });
  });
});
