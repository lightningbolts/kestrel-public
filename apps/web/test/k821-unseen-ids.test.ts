// K-821: the fourth K-817 run sent get_person_votes a made-up id in the right shape, and
// get_hearings committee_id "HB010001". Ids no tool returned are dropped when the question names
// the person, bill or committee, and the question's own value takes their place.
import { describe, expect, it } from "vitest";
import { dropUnseenIds, fillCommitteeFromQuestion, fillPersonFromQuestion, idsIn } from "@/lib/assistant/subjectArgs";

const MADE_UP = "e92b4a03-9bc2-40a9-b098-c9b1a1f0a1e9";
const REAL = "01a2015f-b3b0-7028-9be9-aaa83e090010";

describe("an id no tool returned is made up (K-821)", () => {
  it("collects ids from any result", () => {
    expect(idsIn({ people: [{ person_id: REAL.toUpperCase(), note: `see ${MADE_UP}` }] })).toEqual([REAL, MADE_UP]);
  });

  it("drops an unseen person id when the question names a person, so the name fills it", () => {
    const q = "How has Chris Corry voted recently?";
    const dropped = dropUnseenIds("get_person_votes", { person_id: MADE_UP, limit: 25 }, new Set(), q);
    expect(dropped).toEqual({ limit: 25 });
    expect(fillPersonFromQuestion("get_person_votes", dropped, q)).toEqual({ limit: 25, person_id: "Chris Corry" });
  });

  it("keeps an id a tool returned, and any id when the question names nothing", () => {
    expect(dropUnseenIds("get_person_votes", { person_id: REAL }, new Set([REAL]), "How has Chris Corry voted?")).toEqual({ person_id: REAL });
    expect(dropUnseenIds("get_person_votes", { person_id: MADE_UP }, new Set(), "How did they vote?")).toEqual({ person_id: MADE_UP });
    expect(dropUnseenIds("get_bill", { bill_id: MADE_UP }, new Set(), "Summarize WA SB 5001")).toEqual({});
    expect(dropUnseenIds("get_bill", { bill_id: MADE_UP }, new Set(), "Summarize this bill")).toEqual({ bill_id: MADE_UP });
  });
});

describe("a committee value unlike the question's committee is replaced (K-821)", () => {
  const q = "What has the Washington House Finance committee heard recently?";
  it("replaces HB010001 and keeps a name that shares a word", () => {
    expect(fillCommitteeFromQuestion("get_hearings", { committee_id: "HB010001" }, q)).toEqual({ committee_id: "Washington House Finance" });
    expect(fillCommitteeFromQuestion("get_hearings", { committee_id: "Finance" }, q)).toEqual({ committee_id: "Finance" });
  });
});
