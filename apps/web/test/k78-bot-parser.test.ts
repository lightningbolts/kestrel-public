// K-78: the bot's shared command parser. Recorded wordings of each intent, as email and as Slack,
// give the expected structured intents; messages the regular expressions cannot read give null,
// and the language model's answer is held to the same closed sets.
import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import {
  billMentions,
  commandBody,
  INTENT_KINDS,
  intentFromModel,
  parseRegex,
  type Intent,
} from "@/lib/bot/command-parser";

const fixtures = JSON.parse(readFileSync(new URL("./fixtures/bot/commands.json", import.meta.url), "utf8")) as {
  cases: { channel: "email" | "slack"; text: string; intent: Intent }[];
  unreadable: string[];
};

describe("parseRegex fixtures", () => {
  for (const c of fixtures.cases) {
    it(`${c.channel}: ${c.text.split("\n")[0]}`, () => {
      expect(parseRegex(c.text)).toEqual(c.intent);
    });
  }

  it("covers every intent in both email and Slack wording", () => {
    for (const kind of INTENT_KINDS) {
      for (const channel of ["email", "slack"]) {
        expect(fixtures.cases.some((c) => c.intent.kind === kind && c.channel === channel), `${kind} ${channel}`).toBe(true);
      }
    }
  });

  for (const text of fixtures.unreadable) {
    it(`cannot read: ${text}`, () => {
      expect(parseRegex(text)).toBeNull();
    });
  }
});

describe("billMentions", () => {
  it("keeps Washington version prefixes as written; resolve.ts drops them (rule 6)", () => {
    expect(billMentions("ESSB 5001 and SB 5001").map((b) => b.identifier)).toEqual(["ESSB 5001", "SB 5001"]);
    expect(billMentions("E2SSB 5100, SHB 1200").map((b) => b.identifier)).toEqual(["E2SSB 5100", "SHB 1200"]);
  });

  it("reads Congress forms", () => {
    expect(billMentions("H.R. 1, S. 5, H.J.Res. 7").map((b) => b.identifier)).toEqual(["HR 1", "S 5", "HJRES 7"]);
    expect(billMentions("HR 1 in the 119th Congress")[0]).toEqual({ identifier: "HR 1", state: "us", session: "119" });
  });

  it("does not take everyday words for states", () => {
    expect(billMentions("Alert me HB 1000")[0]!.state).toBeNull();
    expect(billMentions("Tell us or HB 1000")[0]!.state).toBeNull();
    expect(billMentions("the gas HB 1000")[0]!.state).toBeNull();
    expect(billMentions("ME HB 1000")[0]!.state).toBe("me");
  });

  it("leaves the state open when the message names two", () => {
    const bills = billMentions("HB 1000 in Oregon or in Washington");
    expect(bills[0]!.state).toBeNull();
  });

  it("tells West Virginia from Virginia", () => {
    expect(billMentions("West Virginia HB 2")[0]!.state).toBe("wv");
    expect(billMentions("track HB 2 in West Virginia")[0]!.state).toBe("wv");
  });

  it("does not read the bill's own number as a session year", () => {
    expect(billMentions("HB 2025")[0]).toEqual({ identifier: "HB 2025", state: null, session: null });
  });
});

describe("commandBody", () => {
  it("drops quoted lines, the signature, and a leading mention", () => {
    expect(commandBody("<@U07KESTREL|kestrel> track HB 1\n> quoted\n-- \nsig")).toBe("track HB 1");
    expect(commandBody("@Kestrel: brief SB 5")).toBe("brief SB 5");
  });
});

describe("intentFromModel", () => {
  const bill = { identifier: "SB 5001", state: "", session: "" };

  it("maps a well-formed answer", () => {
    expect(intentFromModel({ intent: "votes", bills: [bill], note: "", position: "", events: [] })).toEqual({
      kind: "votes",
      bills: [{ identifier: "SB 5001", state: null, session: null }],
    });
    expect(
      intentFromModel({ intent: "note", bills: [{ ...bill, state: "wa" }], note: "Chair is a yes", position: "support", events: [] }),
    ).toEqual({
      kind: "note",
      bills: [{ identifier: "SB 5001", state: "wa", session: null }],
      body: "Chair is a yes",
      position: { grade: "support", client: null, reason: null },
    });
    expect(intentFromModel({ intent: "alert", bills: [bill], note: "", position: "", events: ["vote.recorded", "nope"] })).toEqual({
      kind: "alert",
      bills: [{ identifier: "SB 5001", state: null, session: null }],
      events: ["vote.recorded"],
    });
  });

  it("refuses unknown intents, invented bills, states, positions, and junk", () => {
    expect(intentFromModel({ intent: "unknown", bills: [], note: "", position: "", events: [] })).toBeNull();
    expect(intentFromModel({ intent: "delete", bills: [bill], note: "", position: "", events: [] })).toBeNull();
    expect(intentFromModel({ intent: "track", bills: [{ ...bill, identifier: "the big one" }], note: "", position: "", events: [] })).toBeNull();
    expect(intentFromModel({ intent: "track", bills: [{ ...bill, state: "zz" }], note: "", position: "", events: [] })).toBeNull();
    expect(intentFromModel({ intent: "note", bills: [bill], note: "x", position: "lukewarm", events: [] })).toBeNull();
    expect(intentFromModel({ intent: "track", bills: [], note: "", position: "", events: [] })).toBeNull();
    expect(intentFromModel("track SB 5001")).toBeNull();
    expect(intentFromModel(null)).toBeNull();
  });
});
