// K-634 (decision 0653): a topic alert written as a sentence is read by plain rules into the
// fields of one alert, the same way in the browser and on the server.
import { describe, expect, it } from "vitest";
import { DEFAULT_TOPIC_EVENTS, TOPIC_EVENT_KEYS, placesPhrase, readTopicSentence, topicScope, draftOfScope } from "@/lib/topicAlertKinds";

describe("reading a topic sentence (K-634)", () => {
  it("finds the topic, the states, and the activity", () => {
    const d = readTopicSentence("Tell me when a bill about short-term rentals gets a hearing in Washington or Oregon");
    expect(d.q).toBe("short-term rentals");
    expect(d.places).toEqual(["or", "wa"]);
    expect(d.types).toEqual(["hearing.scheduled", "hearing.changed"]);
    expect(d.channels).toEqual(["in_app"]);
    expect(d.text).toBe(false);
  });

  it("keeps the milestones when no activity is named, and email when asked", () => {
    const d = readTopicSentence("Email me about affordable housing bills");
    expect(d.q).toBe("affordable housing");
    expect(d.places).toEqual([]);
    expect(d.types).toEqual(DEFAULT_TOPIC_EVENTS);
    expect(d.channels).toEqual(["in_app", "email"]);
  });

  it("reads capital codes, Congress, and D.C., but not capitalized words", () => {
    expect(readTopicSentence("New bills on wolves in ID, MT, WY").places).toEqual(["mt", "wy"]);
    expect(readTopicSentence("Federal bills on crypto").places).toEqual(["us"]);
    expect(readTopicSentence("Any action on vaping in Washington, D.C.").places).toEqual(["dc"]);
    expect(readTopicSentence("Vaping bills in West Virginia").places).toEqual(["wv"]);
    expect(readTopicSentence("Salmon OR steelhead").places).toEqual([]);
  });

  it("keeps quoted phrases, or, and exclusions in the query", () => {
    expect(readTopicSentence('Bills that mention "prior authorization" or step therapy').q).toBe('step therapy "prior authorization"');
    expect(readTopicSentence("Bills about salmon or steelhead").q).toBe("salmon or steelhead");
    expect(readTopicSentence("Firearms bills but not hunting").q).toBe("firearms -hunting");
  });

  it("searches bill text when the sentence asks for it", () => {
    expect(readTopicSentence('Any bill that mentions "data broker"').text).toBe(true);
    expect(readTopicSentence("Anything in the full text about PFAS").text).toBe(true);
  });

  it("reads the activity words", () => {
    expect(readTopicSentence("When a bill on rent control is signed or vetoed").types).toEqual(["bill.enacted", "bill.vetoed"]);
    expect(readTopicSentence("Roll calls on the budget").types).toEqual(["vote.recorded"]);
    expect(readTopicSentence("Newly introduced bills on AI").types).toEqual(["bill.introduced"]);
    expect(readTopicSentence("Every update on broadband").types).toEqual(TOPIC_EVENT_KEYS);
    expect(readTopicSentence("Every update on broadband").q).toBe("broadband");
  });

  it("gives an empty topic for a sentence with none, and never throws", () => {
    expect(readTopicSentence("Tell me when anything happens in Texas")).toMatchObject({ q: "", places: ["tx"] });
    expect(readTopicSentence("").q).toBe("");
    expect(readTopicSentence("!!! ??? ...").q).toBe("");
  });

  it("names the places in a sentence", () => {
    expect(placesPhrase([])).toBe("all states and Congress");
    expect(placesPhrase(["wa", "or"])).toBe("Washington and Oregon");
    expect(placesPhrase(["us", "wa", "or"])).toBe("Congress, Washington, and Oregon");
  });

  it("stores and restores a draft", () => {
    const d = readTopicSentence('Tell me about "net metering" in Arizona');
    const scope = topicScope("k1", d);
    expect(scope).toEqual({ filter: { key: "k1", said: d.said, q: '"net metering"', jurisdictions: ["az"] } });
    expect(draftOfScope(scope.filter, d.types, d.channels)).toEqual(d);
  });
});
