// K-1041 (decision 0911): "New lobbying report" and "Committee sign-ins" as bill, list, topic and
// Slack alert choices, off by default; their words in the bell, the feed and the timeline, as the
// email says them (alerts/message.py); and a click that opens the bill at its section.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { ActivityFeed } from "@/components/ActivityFeed";
import { bellTime } from "@/components/AlertBell";
import { AlertHistoryTable } from "@/components/AlertHistoryTable";
import { AlertEvent } from "@/components/SinceLastVisit";
import { BILL_EVENT_TYPES, DEFAULT_BILL_EVENTS, PAID_BILL_EVENTS } from "@/lib/billAlertKinds";
import { parseRegex } from "@/lib/bot/command-parser";
import { SLACK_EVENT_TYPES } from "@/lib/data/slack";
import { eventHref, eventText } from "@/lib/eventText";
import { readTopicSentence, TOPIC_EVENT_KEYS } from "@/lib/topicAlertKinds";

const lobby = {
  orgs: Array.from({ length: 10 }, (_, i) => ({ orgId: String(i), name: `Org ${i}`, kind: "report" })),
  orgCount: 13,
  kinds: ["report"],
  source: "lda",
  sourceLabel: "LDA.gov",
};

describe("the two choices", () => {
  it("are offered everywhere a bill alert is, and off by default", () => {
    for (const value of ["lobbying.reported", "testimony.added"]) {
      expect(BILL_EVENT_TYPES.find((e) => e.value === value)?.default).toBe(false);
      expect(SLACK_EVENT_TYPES.some((e) => e.value === value)).toBe(true);
      expect(TOPIC_EVENT_KEYS).toContain(value);
      expect(DEFAULT_BILL_EVENTS).not.toContain(value);
      expect(PAID_BILL_EVENTS).not.toContain(value); // the plan rules of every other choice
    }
    expect(BILL_EVENT_TYPES.find((e) => e.value === "lobbying.reported")?.label).toBe("New lobbying report");
  });

  it("say where sign-ins come from, and never suggest Washington has them", () => {
    const signins = BILL_EVENT_TYPES.find((e) => e.value === "testimony.added")!;
    expect(signins.label).toBe("Committee sign-ins");
    expect(signins.note).toBe("Arizona and Texas");
    expect(`${signins.label} ${signins.note}`).not.toMatch(/washington/i);
  });

  it("are read from the assistant's and the topic alert's words", () => {
    const intent = parseRegex("alert me on HB 1000 when there is new lobbying or committee sign-ins");
    expect(intent?.kind).toBe("alert");
    expect(intent && "events" in intent ? intent.events : []).toEqual(expect.arrayContaining(["lobbying.reported", "testimony.added"]));
    expect(readTopicSentence("Tell me about lobbying on bills about rent in Washington").types).toContain("lobbying.reported");
  });
});

// "Signed in" at a hearing is a sign-in; "signed", "signed into law" and "signed in March" are a
// signature on the bill. Both parsers read "signed in" as both (the review's finding 12).
describe("signed in and signed", () => {
  const SIGN_INS = [
    "alert me on HB 1000 when someone signed in",
    "alert me on HB 1000 when people signed in at a hearing",
    "alert me on HB 1000 when an organization has signed in against it",
  ];
  const ENACTED = [
    "alert me on HB 1000 when it is signed",
    "alert me on HB 1000 when it is signed into law",
    "alert me on HB 1000 when it is signed in March",
    "alert me on HB 1000 if the governor signed in 2027",
  ];
  const events = (text: string) => {
    const intent = parseRegex(text);
    return intent && "events" in intent ? intent.events : [];
  };
  it.each(SIGN_INS)("the bot reads sign-ins only: %s", (text) => {
    expect(events(text)).toContain("testimony.added");
    expect(events(text)).not.toContain("bill.enacted");
  });
  it.each(ENACTED)("the bot reads enacted only: %s", (text) => {
    expect(events(text)).toContain("bill.enacted");
    expect(events(text)).not.toContain("testimony.added");
  });
  it("reads both when both are asked for", () => {
    expect(events("alert me on HB 1000 when someone signed in or it is signed into law")).toEqual(
      expect.arrayContaining(["testimony.added", "bill.enacted"]),
    );
  });

  it.each([
    "Tell me when someone signed in on a bill about rent",
    "Tell me when groups signed in against a rent bill",
  ])("a topic alert reads sign-ins only: %s", (text) => {
    expect(readTopicSentence(text).types).toEqual(["testimony.added"]);
  });
  it.each([
    ["Tell me when a rent bill is signed into law", []],
    ["Tell me when a rent bill is signed", []],
    ["Tell me when a rent bill is signed in Oregon", ["or"]],
    ["Tell me when a governor signed in Washington a rent bill", ["wa"]],
    ["Tell me when a rent bill is signed in WA", ["wa"]],
    ["Tell me when a rent bill gets signed in March", []],
  ] as const)("a topic alert reads enacted only: %s", (text, places) => {
    const draft = readTopicSentence(text);
    expect(draft.types).toEqual(["bill.enacted"]);
    expect(draft.places).toEqual(places);
    expect(draft.q).toContain("rent");
    expect(draft.q).not.toMatch(/signed|into/);
  });
});

// A filing is no act of the legislature, so its event has no legislative date (occurred_on is null,
// tests/test_k1041_lobbying_events.py), and nothing here may call the day it was found an "Action".
describe("the date", () => {
  const seenAt = "2026-12-25T02:30:00Z";
  it("on the bill page is when Kestrel detected it", () => {
    const change = { id: "7", type: "lobbying.reported", text: "New lobbying report", occurredOn: null, detectedAt: seenAt };
    const html = renderToStaticMarkup(createElement(AlertEvent, { event: change as never, timeZone: "America/Los_Angeles" }));
    expect(html).toContain("Detected");
    expect(html).not.toContain("Action");
  });
  it("in the bell is when Kestrel detected it", () => {
    const text = bellTime({ on: "2026-12-24", actedOn: null, seenAt, timeZone: "America/Los_Angeles" });
    expect(text).toMatch(/^Detected Dec 24, 2026/);
    expect(text).not.toContain("Action");
  });
});

describe("the words", () => {
  it("name ten organizations, then a count, and the source", () => {
    const text = eventText({ type: "lobbying.reported", dedupeKey: "lobbying:2026-12-24", payload: lobby, abbr: "us" });
    expect(text).toBe("New lobbying report (LDA.gov): Org 0, Org 1, Org 2, Org 3, Org 4, Org 5, Org 6, Org 7, Org 8, Org 9 and 3 more");
    const reg = eventText({ type: "lobbying.reported", dedupeKey: "k", payload: { ...lobby, orgCount: 1, orgs: [lobby.orgs[0]], kinds: ["registration"] }, abbr: "us" });
    expect(reg).toBe("New lobbying registration (LDA.gov): Org 0");
  });

  it("give a sign-in's stated position and individuals as counts", () => {
    const payload = {
      orgs: [{ orgId: "1", name: "Sierra Club", kind: "signin", position: "pro", people: 1 }],
      orgCount: 1,
      committee: "Natural Resources",
      individuals: { pro: 12, con: 3 },
    };
    expect(eventText({ type: "testimony.added", dedupeKey: "k", payload, abbr: "tx" })).toBe(
      "Committee sign-ins, Natural Resources: Sierra Club (support); individuals 12 for, 3 against",
    );
    // No position stated: none shown.
    const none = { ...payload, orgs: [{ orgId: "1", name: "Sierra Club", kind: "signin" }], individuals: {} };
    expect(eventText({ type: "testimony.added", dedupeKey: "k", payload: none, abbr: "tx" })).toBe("Committee sign-ins, Natural Resources: Sierra Club");
  });
});

describe("the link", () => {
  it("opens the bill at its Lobbying or sign-in section", () => {
    expect(eventHref("acme", "b1", "7", "lobbying.reported")).toBe("/w/acme/bills/b1?event=7#lobbying");
    expect(eventHref("acme", "b1", "7", "testimony.added")).toBe("/w/acme/bills/b1?event=7#who-signed-in");
    expect(eventHref("acme", "b1", "7", "vote.recorded")).toBe("/w/acme/bills/b1?event=7");
    expect(eventHref("acme", "b1", null, "lobbying.reported")).toBe("/w/acme/bills/b1#lobbying");
  });

  // What is new (K-1068) and Alert history draw these two tables, so both open the section too.
  it("is the one in the actions and the alerts of What is new", () => {
    const at = new Date("2026-12-25T02:30:00Z");
    const row = {
      eventId: "7", type: "lobbying.reported", dedupeKey: "lobbying:2026-12-24", occurredOn: null, detectedAt: at, payload: lobby,
      billId: "b1", identifier: "HB 1", abbr: "wa", title: "Rent", position: null, clientName: null, voteId: null, alerted: true,
    };
    const actions = renderToStaticMarkup(createElement(ActivityFeed, { events: [row] as never, slug: "acme", paged: false, news: new Map() }));
    expect(actions).toContain('href="/w/acme/bills/b1#lobbying"');
    expect(actions).toContain("New lobbying report (LDA.gov): Org 0");
    const alert = {
      eventId: "7", type: "lobbying.reported", us: "1", at: at.toISOString(), stream: "", billId: "b1", identifier: "HB 1", title: "Rent",
      timeZone: "America/Los_Angeles", text: "New lobbying report", actedOn: null, seenAt: at.toISOString(), channels: [], rules: [],
    };
    const alerts = renderToStaticMarkup(createElement(AlertHistoryTable, { slug: "acme", rows: [alert] as never }));
    expect(alerts).toContain('href="/w/acme/bills/b1?event=7#lobbying"');
    expect(alerts).not.toContain("Action ");
  });
});
