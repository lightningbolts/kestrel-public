import { describe, expect, it } from "vitest";
import { CONCEPTS } from "@/lib/topics/concepts";
import { billsQuery, headingsQuery, interpretTopic, widerTopics, type Topic, type TopicPart } from "@/lib/topics/interpret";

const SENTENCES: string[] = [
  "abortion",
  "How do different states handle AI?",
  "ai",
  "energy",
  "governance",
  "immigration in Texas and Ohio",
  "ice cream shop zoning laws",
  "ice cream and zoning",
  "food truck permits",
  "Airbnb rules",
  "right to repair",
  "vote by mail",
  '"public option" health',
  "cats or dogs",
  "or",
  "???",
  "'; drop table",
  "the",
  `${"word ".repeat(60)}`,
  "gun control vs. gun rights",
  "zoning",
  "Washington state data privacy",
  "West Virginia opioids",
  "OR psilocybin",
  '-abortion "public option" -or',
  "cats -dogs",
  "data privacy",
  "minimum wage",
  "property tax",
  "rent control",
  "climate change",
  "electric vehicles",
  "cannabis legalization",
  "paid sick leave",
  "school vouchers",
  "transgender care",
  "New York and West Virginia abortion",
  "Texas property tax and school funding",
  '"short-term rental" rules in Vermont',
  "cats, dogs, and birds",
  "AI or data privacy",
  "non-compete agreements",
  "daylight savings",
  "magic mushrooms",
  "book bans",
  "land use",
  "workers compensation",
  "unemployment benefits",
  "prescription drug prices",
  "social media and children",
  "campaign finance",
  "West Virginia and Virginia hemp",
  "Washington, D.C. abortion",
  "FEDERAL PFAS regulations",
  "zoning in Oregon or Washington",
  "minimum wage and paid leave",
  "tattoo licensing",
  "food trucks, parking, and noise",
  "nuclear energy",
  "ice cream",
  "affordable housing",
  "pfas",
  "kratom",
  "psilocybin",
  "short-term rentals",
  "daylight saving time",
  "data centers",
  "noncompetes",
  "school library books",
];

describe.sequential("topic interpreter (K-951)", () => {
  it.each(SENTENCES)("reads %j into a safe topic", (sentence) => {
    const topic = interpretTopic(sentence);
    expect(topic.raw.length).toBeLessThanOrEqual(200);
    expect(topic.parts.length).toBeLessThanOrEqual(4);
    expect(topic.bills.length).toBeLessThanOrEqual(200);
    expect(topic.headings).toMatch(/^[a-z0-9 ()|&<>-]*$/);
    expect(Array.isArray(topic.abbrs)).toBe(true);
  });

  it("maps the core examples to curated parts", () => {
    expect(interpretTopic("abortion").parts[0]).toMatchObject({ key: "abortion", curated: true });
    expect(interpretTopic("How do different states handle AI?").parts[0]).toMatchObject({ key: "ai", curated: true });
    expect(interpretTopic("ai").parts[0]!.key).toBe("ai");
    expect(interpretTopic("energy").parts[0]!.key).toBe("energy");
    expect(interpretTopic("governance").parts[0]!.key).toBe("governance");
    expect(interpretTopic("governance").bills).not.toContain("governance");
    expect(interpretTopic("immigration in Texas and Ohio")).toMatchObject({ abbrs: ["oh", "tx"] });
    expect(interpretTopic("immigration in Texas and Ohio").parts.map((p) => p.key)).toEqual(["immigration"]);
  });

  it("keeps both curated parts for ice cream and zoning, and marks local topics", () => {
    const one = interpretTopic("ice cream shop zoning laws");
    expect(one.parts.map((p) => p.key)).toEqual(["ice-cream", "zoning"]);
    expect(one.parts.find((p) => p.key === "zoning")!.local).toBe(true);
    expect(one.parts.find((p) => p.key === "ice-cream")!.local).toBe(false);
    expect(one.bills).toContain('"ice cream"');
    expect(one.bills).toContain("zoning");
    // Expansion of two parts is an OR of ANDs, and stays within 200 characters.
    expect(one.bills).toContain(" or ");
    expect(one.bills.length).toBeLessThanOrEqual(200);

    const two = interpretTopic("ice cream and zoning");
    expect(two.parts.map((p) => p.key)).toEqual(["ice-cream", "zoning"]);
  });

  it("reads single concepts, fillers, and places", () => {
    expect(interpretTopic("food truck permits").parts.map((p) => p.key)).toEqual(["food-trucks"]);
    expect(interpretTopic("food truck permits").parts[0]!.local).toBe(true);
    expect(interpretTopic("Airbnb rules").parts.map((p) => p.key)).toEqual(["short-term-rentals"]);
    expect(interpretTopic("Airbnb rules").parts[0]!.local).toBe(true);
    expect(interpretTopic("right to repair").parts.map((p) => p.key)).toEqual(["right-to-repair"]);
    expect(interpretTopic("vote by mail").parts.map((p) => p.key)).toEqual(["vote-by-mail"]);
    expect(interpretTopic("zoning").parts[0]).toMatchObject({ key: "zoning", local: true });
    expect(interpretTopic("gun control vs. gun rights").parts.map((p) => p.key)).toEqual(["guns"]);
  });

  it("handles quoted phrases, OR groups, empty input, and places carefully", () => {
    const quote = interpretTopic('"public option" health');
    expect(quote.parts.map((p) => p.terms)).toEqual([["public option"], ["health"]]);
    expect(quote.bills).toBe('"public option" health');
    expect(quote.headings).toContain("public");

    const or = interpretTopic("cats or dogs");
    expect(or.parts).toHaveLength(1);
    expect(or.parts[0]).toMatchObject({ terms: ["cats", "dogs"], curated: false });
    expect(or.bills).toBe("cats or dogs");

    for (const empty of ["or", "???", "the", ""]) {
      const t = interpretTopic(empty);
      expect(t.parts).toEqual([]);
      expect(t.bills).toBe("");
      expect(t.headings).toBe("");
    }

    const dropped = interpretTopic("'; drop table");
    expect(dropped.parts).toHaveLength(1);
    expect(dropped.bills).not.toMatch(/[';]/);

    const long = interpretTopic(`${"word ".repeat(60)}`);
    expect(long.raw.length).toBeLessThanOrEqual(200);
    expect(long.raw.length).toBeGreaterThan(190);

    expect(interpretTopic("Washington state data privacy")).toMatchObject({ abbrs: ["wa"] });
    expect(interpretTopic("Washington state data privacy").parts.map((p) => p.key)).toEqual(["data-privacy"]);
    expect(interpretTopic("West Virginia opioids")).toMatchObject({ abbrs: ["wv"] });
    expect(interpretTopic("West Virginia opioids").parts.map((p) => p.key)).toEqual(["opioids"]);
    expect(interpretTopic("OR psilocybin")).toMatchObject({ abbrs: [] });
    expect(interpretTopic("OR psilocybin").parts.map((p) => p.key)).toEqual(["psychedelics"]);
    expect(interpretTopic("West Virginia and Virginia hemp").abbrs).toEqual(["va", "wv"]);
  });

  it("never widens a narrower word to its whole concept", () => {
    for (const word of ["solar", "asylum", "casino", "tuition grants", "chatbot"]) {
      expect(interpretTopic(word).bills).not.toMatch(/ or /);
    }
    expect(interpretTopic("deepfakes").parts.map((p) => p.key)).toEqual(["deepfakes"]);
    expect(interpretTopic("credit unions").parts.map((p) => p.key)).toEqual(["credit-unions"]);
  });

  it("needs all of the reader's own words in any order, and a phrase only in quotes", () => {
    expect(interpretTopic("cat declawing").bills).toBe("cat declawing");
    expect(interpretTopic("cat declawing").headings).toContain(" & ");
    expect(interpretTopic('"cat declawing"').bills).toBe('"cat declawing"');
    expect(interpretTopic("cell phones in schools").parts.map((p) => p.label)).toEqual(["cell phones", "schools"]);
    expect(interpretTopic("leaf blowers in parks").parts.map((p) => p.label)).toEqual(["leaf blowers", "parks"]);
  });

  it("searches a word that shares a stem with another only by its phrases when alone", () => {
    expect(interpretTopic("zoning").bills).not.toMatch(/(^| )zoning( |$)/);
    expect(interpretTopic("zoning").headings).toContain("zoning");
    expect(interpretTopic("ice cream shop zoning laws").bills).toContain('"ice cream" zoning');
    expect(interpretTopic("parking").bills).not.toMatch(/(^| )parking( |$)/);
  });

  it("offers wider topics as topics of their own", () => {
    const wider = widerTopics(interpretTopic("ice cream shop zoning laws").parts);
    expect(wider.map((p) => p.key)).toEqual(["ice-cream", "zoning", "dairy", "food-service"]);
    // Each reads back as itself from its label, so a link can carry the label.
    for (const p of wider) expect(interpretTopic(p.label).parts.map((x) => x.key)).toEqual([p.key]);
    expect(widerTopics(interpretTopic("abortion").parts)).toEqual([]);
    const keys = new Set(CONCEPTS.map((c) => c.key));
    for (const c of CONCEPTS) {
      expect(interpretTopic(c.label).parts.map((x) => x.key), c.label).toEqual([c.key]);
      for (const k of c.wider ?? []) expect(keys.has(k)).toBe(true);
    }
  });

  it("never lets quotes or starting dashes negate words", () => {
    const t = interpretTopic('-abortion "public option" -or');
    expect(t.parts.map((p) => p.key)).toContain("abortion");
    expect(t.parts.some((p) => p.terms.includes("public option"))).toBe(true);
    expect(t.bills).not.toMatch(/(^| )-/);
    expect(t.parts.some((p) => p.terms.some((x) => x.toLowerCase() === "or"))).toBe(false);

    const cats = interpretTopic("cats -dogs");
    expect(cats.bills).not.toMatch(/(^| )-/);
    expect(cats.bills).toContain("cats");
    expect(cats.bills).toContain("dogs");
  });

  it("keeps every concept small, safe, and reachable by its own words", () => {
    const keys = new Set<string>();
    for (const concept of CONCEPTS) {
      expect(keys.has(concept.key)).toBe(false);
      keys.add(concept.key);
      expect(concept.terms.length).toBeGreaterThanOrEqual(1);
      expect(concept.terms.length).toBeLessThanOrEqual(6);
      for (const ask of concept.ask) expect(ask).toBe(ask.toLowerCase());
      const part: TopicPart = {
        key: concept.key,
        label: concept.label,
        terms: concept.terms,
        headings: concept.headings ?? concept.terms,
        local: concept.local === true,
        curated: true,
      };
      const q = billsQuery([part]);
      expect(q.length).toBeGreaterThan(0);
      expect(q.length).toBeLessThanOrEqual(200);
      const h = headingsQuery([part]);
      expect(h).toMatch(/^[a-z0-9 ()|&<>-]*$/);
      const asked: Topic = interpretTopic(concept.ask[0]!);
      expect(asked.parts.map((p) => p.key)).toContain(concept.key);
      expect(asked.bills.length).toBeLessThanOrEqual(200);
    }
  });

  it("builds to_tsquery simple expressions with variants and phrases", () => {
    const part: TopicPart = {
      key: "z",
      label: "z",
      terms: ["short-term rental policy"],
      headings: ["short-term rental policy"],
      local: false,
      curated: false,
    };
    const h = headingsQuery([part]);
    expect(h).toMatch(/^[a-z0-9 ()|&<>-]*$/);
    expect(h).toContain("<->");
    expect(h).toContain("policies");
    expect(h).toContain("short");
    expect(h).toContain("rental");
  });
});
