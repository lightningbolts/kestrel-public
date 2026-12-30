// K-638: three faults the owner's full topic alert test found live on 2026-12-07.
// 1. Typing "Wis" in the native jurisdiction select added Washington and Wisconsin: a select that
//    adds on every change adds each state that type-ahead or an arrow key passes.
// 2. After an edit to the places, the row still read "...in Michigan or Minnesota" above a summary
//    that named Wisconsin too: the sentence stayed the headline after it stopped fitting.
// 3. After Save, the window was left far below the section, with focus on the page.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { TopicAlerts } from "@/app/w/[ws]/settings/alerts/TopicAlerts";
import type { TopicAlert } from "@/lib/data/topicAlerts";
import { readTopicSentence, saidStillFits, topicHeadline } from "@/lib/topicAlertKinds";

const src = readFileSync(join(__dirname, "../app/w/[ws]/settings/alerts/TopicAlerts.tsx"), "utf8");
const none = async () => ({ ok: false as const, message: "" });
const actions = { preview: none, save: none, setOn: none, remove: none };
const pfas = 'Any bill that mentions "PFAS" in Michigan or Minnesota';

describe("the jurisdiction picker", () => {
  it("is the themed menu that ticks on Enter or a click, never a select that adds on change", () => {
    expect(src).toContain("<MultiMenuSelect");
    expect(src).not.toMatch(/<select\b/);
  });
});

describe("a saved alert's headline", () => {
  const read = { ...readTopicSentence(pfas), channels: ["in_app" as const] };

  it("is the member's sentence while it still reads as the saved fields", () => {
    expect(saidStillFits(read)).toBe(true);
    expect(topicHeadline(read)).toBe(pfas);
  });

  it("falls back to the keywords once an edit contradicts the sentence", () => {
    expect(topicHeadline({ ...read, places: [...read.places, "wi"] })).toBe('"pfas"');
    const hearing = readTopicSentence("Tell me when a bill about short-term rentals gets a hearing in Washington");
    expect(saidStillFits(hearing)).toBe(true);
    expect(saidStillFits({ ...hearing, types: [...hearing.types, "fiscal_note.added"] })).toBe(false);
    const email = readTopicSentence("Email me when a bill on prior authorization is signed or vetoed");
    expect(saidStillFits(email)).toBe(true);
    expect(saidStillFits({ ...email, channels: ["in_app"] })).toBe(false);
  });

  it("stays the headline when the sentence was silent on what the member changed", () => {
    // "Any bill that mentions..." names no activity and no channel.
    expect(saidStillFits({ ...read, types: [...read.types, "fiscal_note.added"] })).toBe(true);
    expect(saidStillFits({ ...read, channels: ["in_app", "email"] })).toBe(true);
  });

  it("names the places when there are no keywords and no sentence", () => {
    expect(topicHeadline({ ...read, said: "", q: "", places: ["mi", "wi"] })).toBe("Michigan and Wisconsin");
  });

  it("shows on the row, and the row can take focus when the editor closes", () => {
    const a: TopicAlert = { key: "00000000-0000-4000-8000-000000000009", on: true, ...read, places: ["mi", "mn", "wi"] };
    const out = renderToStaticMarkup(<TopicAlerts alerts={[a]} freePlan={false} actions={actions} />);
    expect(out).not.toContain(pfas);
    expect(out).toContain('data-topic-key="00000000-0000-4000-8000-000000000009"');
    expect(out).toMatch(/<p class="topic-said" tabindex="-1"><span class="topic-q">&quot;pfas&quot;<\/span><\/p>/);
    expect(out).toContain("Michigan, Minnesota, and Wisconsin");
  });
});

describe("closing the editor", () => {
  it("brings the saved row, or the sentence box, back into view and moves focus there", () => {
    expect(src).toMatch(/scrollIntoView\(\{ block: "nearest" \}\)/);
    expect(src).toMatch(/focus\(\{ preventScroll: true \}\)/);
    expect(src).toContain("setSettle(");
  });
});
