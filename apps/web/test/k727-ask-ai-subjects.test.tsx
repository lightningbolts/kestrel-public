// K-727: Ask AI about people, committees, and roll calls. The bill mounts keep their exact markup
// (the snapshot in k727-bill-snapshots.test.tsx, recorded from main); the new mounts draw the same
// fixed-height reserve, the subject registry's tasks and formats, the facts list with links, and the
// line that says the data changed. No page loader reads anything for AI.
import { readFileSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { AskAiReserve } from "@/components/ai/panel/AskAiReserve";
import { AskAiSection } from "@/components/ai/panel/AskAiSection";
import { COPY } from "@/components/ai/panel/copy";
import { SubjectPanelView, SUBJECT_PICKERS, type SubjectPanelProps } from "@/components/ai/panel/SubjectPanelView";
import { subjectChoices } from "@/components/ai/panel/AskAiSubjectPanel";
import { SUBJECT_COPY, SUBJECT_TASK_HELP } from "@/components/ai/panel/subject-copy";
import { shownOutput } from "@/components/ai/panel/subject-state";
import { initialState, reduce, type PanelState, type SubjectOutputView, type Viewer } from "@/components/ai/panel/subject-state";
import {
  subjectFormatAllowed,
  subjectOutputsUrl,
  subjectPresetParam,
  subjectParam,
  type SubjectMount,
} from "@/lib/ai/subjects/panel";
import { tasksFor, type SubjectFact, type SubjectPreset } from "@/lib/ai/subjects/presets";
import { committeePanelAsOf, personPanelAsOf } from "@/lib/ai/subjects/page-as-of";
import { subjectKindOf, subjectKindLabel, subjectPageHref, UsageTable } from "@/components/ai/account/UsageTable";
import type { UsageRow } from "@/lib/ai/server/store";

const WEB = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const PERSON = "11111111-1111-4111-8111-111111111111";
const COMMITTEE = "22222222-2222-4222-8222-222222222222";
const VOTE = "33333333-3333-4333-8333-333333333333";
const PAGE_AS_OF = "2026-12-09T12:00:00.000Z";
const OLD_AS_OF = "2026-11-01T08:00:00.000Z";

const SIGNED_OUT: Viewer = { signedIn: false, model: { kind: "none" } };
const WITH_KEY: Viewer = { signedIn: true, model: { kind: "key", provider: "openai", model: "gpt-5-mini" } };

const PERSON_PRESET: SubjectPreset = { task: "person_profile", audience: "public", length: "words_100", format: "paragraph", language: "en" };
const COMMITTEE_PRESET: SubjectPreset = { task: "committee_profile", audience: "public", length: "words_100", format: "paragraph", language: "en" };
const VOTE_PRESET: SubjectPreset = { task: "vote_explain", audience: "public", length: "words_100", format: "paragraph", language: "en" };

const FACT_LINKS: SubjectFact[] = [
  { kind: "profile", text: "Party: Democratic", href: `/people/${PERSON}` },
  { kind: "votes", text: "Voting record, 2027-28 session: voted on 412 roll calls", href: `/people/${PERSON}?vsession=s1#votes` },
];

function subjectOutput(over: Partial<SubjectOutputView> = {}): SubjectOutputView {
  return {
    id: "sub-1",
    subjectKind: "person",
    subjectId: PERSON,
    ...PERSON_PRESET,
    presetVersion: "s1.person.t1.a1.l1.f1.g1",
    provider: "anthropic",
    mode: "byok",
    model: "claude-haiku-5-5",
    params: { temperature: 0.2, max_tokens: 500 },
    promptTemplate: `<facts as_of="${OLD_AS_OF}">\n- Party: Democratic\n- Voting record, 2027-28 session: voted on 412 roll calls\n</facts>`,
    facts: FACT_LINKS,
    textSha256: "ab".repeat(32),
    factsSha256: "cd".repeat(32),
    factsAsOf: OLD_AS_OF,
    inputChars: 900,
    textChars: 900,
    truncated: false,
    inputTokens: 4000,
    outputTokens: 300,
    msFirstToken: 700,
    msTotal: 3000,
    finishReason: "stop",
    checks: {},
    body: "This legislator voted on 412 roll calls.",
    visibility: "public",
    clientScoped: false,
    servedCount: 3,
    lastServedAt: null,
    createdAt: "2026-12-08T19:44:00.000Z",
    ...over,
  };
}

function loaded(viewer: Viewer, preset: SubjectPreset, outputs: SubjectOutputView[] = []): PanelState {
  return reduce(initialState(preset, viewer), { type: "loaded", outputs });
}

type TestProps = SubjectPanelProps & { subject?: SubjectMount };

function props(state: PanelState, over: Partial<TestProps> = {}): SubjectPanelProps {
  const { subject = { kind: "person", id: PERSON, asOf: PAGE_AS_OF }, ...rest } = over;
  const preset = state.preset as SubjectPreset;
  const shown = shownOutput(state);
  const facts = rest.facts ?? (shown && "subjectKind" in shown ? shown.facts : null);
  return {
    state,
    choices: subjectChoices(subject, preset),
    taskHelp: SUBJECT_TASK_HELP[preset.task],
    facts,
    signInHref: "/sign-in",
    timeZone: "America/Los_Angeles",
    pageAsOf: subject.asOf,
    hrefFor: () => "#ask-ai",
    onChoose: () => {},
    onPick: () => {},
    onGenerate: () => {},
    onStop: () => {},
    onRetryLoad: () => {},
    now: 0,
    ...rest,
  };
}

const draw = (state: PanelState, over: Partial<TestProps> = {}) =>
  renderToStaticMarkup(<SubjectPanelView {...props(state, over)} />);

/** The five picker labels and control kinds, as the reserve and the panel draw them. */
function frame(markup: string): string[] {
  return [...markup.matchAll(/class="(ask-ai-(?:body|pickers|field|label|control|help|status))"|<span class="ask-ai-label"[^>]*>([^<]+)</g)].map(
    (m) => m[1] ?? m[2] ?? "",
  );
}

describe("the page's as-of matches the facts builder's", () => {
  it("uses the profile's own time, never the last read or the scores' trained time", () => {
    const m = { asOf: "2026-12-08T12:00:00.000Z" };
    // The builder's as-of is the newest of m.asOf and an older votesComputedAt.
    const builderAsOf = new Date(Math.max(Date.parse(m.asOf), Date.parse("2026-11-30T12:00:00.000Z"))).toISOString();
    const pageAsOf = personPanelAsOf(m);
    expect(pageAsOf).toBe(builderAsOf);
    const out = draw(loaded(SIGNED_OUT, PERSON_PRESET, [subjectOutput({ factsAsOf: builderAsOf })]), {
      subject: { kind: "person", id: PERSON, asOf: pageAsOf },
    });
    expect(out).not.toContain(SUBJECT_COPY.stale_after);
  });

  it("uses the committee's own time and the hearings in the builder's windows, not the makeup", () => {
    const c = { asOf: "2026-12-01T12:00:00.000Z" };
    const hearings = [{ asOf: "2026-12-02T12:00:00.000Z" }];
    const recent = [{ asOf: "2026-11-30T12:00:00.000Z" }];
    const builderAsOf = "2026-12-02T12:00:00.000Z";
    const pageAsOf = committeePanelAsOf(c, hearings, recent);
    expect(pageAsOf).toBe(builderAsOf);
    const out = draw(loaded(SIGNED_OUT, COMMITTEE_PRESET, [subjectOutput({ subjectKind: "committee", subjectId: COMMITTEE, factsAsOf: builderAsOf })]), {
      subject: { kind: "committee", id: COMMITTEE, asOf: pageAsOf },
    });
    expect(out).not.toContain(SUBJECT_COPY.stale_after);
    // The chamber makeup's read time (if newer) is not a fact input and never enters the as-of.
    expect(pageAsOf).not.toBe("2026-12-09T12:00:00.000Z");
  });
});

const css = readFileSync(join(WEB, "app/styles/bill-page.css"), "utf8");
function rule(sel: string, from = css): string {
  return new RegExp(`${sel.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")} \\{([^}]*)\\}`).exec(from)?.[1] ?? "";
}

describe("each new mount", () => {
  const mounts: { name: string; mount: SubjectMount; task: string }[] = [
    { name: "person", mount: { kind: "person", id: PERSON, asOf: PAGE_AS_OF }, task: "Profile" },
    { name: "committee", mount: { kind: "committee", id: COMMITTEE, asOf: PAGE_AS_OF }, task: "Upcoming agenda" },
    { name: "vote", mount: { kind: "vote", id: VOTE, asOf: PAGE_AS_OF }, task: "Explain this roll call" },
  ];

  it("draws the heading, the intro, and only the fixed-height reserve, reading nothing", () => {
    for (const { name, mount } of mounts) {
      const out = renderToStaticMarkup(<AskAiSection subject={mount} timeZone="America/Los_Angeles" />);
      // The heading takes programmatic focus when a map link scrolls here (K-728, review finding 4).
      expect(out, name).toContain('<section class="section ask-ai" id="ask-ai" aria-labelledby="ask-ai-h"><h2 id="ask-ai-h" tabindex="-1">Ask AI</h2>');
      expect(out, name).toContain(SUBJECT_COPY.subject_intro);
      expect(out, name).toContain('data-ask-ai="reserve"');
      expect(out, name).not.toContain('data-ask-ai="panel"');
      expect(out, name).not.toMatch(/<select|<button/);
      // The reserve is the bill reserve: five 72 px fields, two 40 px help lines, a 44 px status row.
      expect(frame(out), name).toEqual(frame(renderToStaticMarkup(<AskAiReserve />)));
    }
  });

  it("holds those parts at fixed heights at every width, and the same phone heights", () => {
    expect(rule(".ask-ai-field")).toMatch(/(^|;)\s*height: 72px/);
    expect(rule(".ask-ai-label")).toMatch(/height: 22px/);
    expect(rule(".ask-ai-control")).toMatch(/height: 44px/);
    expect(rule(".ask-ai-help p")).toMatch(/min-height: 40px/);
    expect(rule(".ask-ai-status")).toMatch(/min-height: 44px/);
    const phone = css.slice(css.indexOf("@media (max-width: 640px) {\n  .ask-ai-pickers"));
    expect(rule(".ask-ai-help p", phone)).toMatch(/min-height: 60px/);
    expect(rule(".ask-ai-status", phone)).toMatch(/min-height: 64px/);
  });
});

describe("the task menus come from the subject registry", () => {
  it("a person offers Profile, Voting record, and Legislative priorities, and prose only on Profile", () => {
    const out = draw(loaded(SIGNED_OUT, PERSON_PRESET), { subject: { kind: "person", id: PERSON, asOf: PAGE_AS_OF } });
    for (const t of tasksFor("person")) expect(out).toContain(`value="${t}"`);
    expect(out).toContain(">Profile<");
    expect(out).toContain(">Voting record<");
    expect(out).toContain(">Legislative priorities<");
    expect(out).not.toContain(">Summary<");
    expect(out).toContain(`<option value="paragraph" selected="">Paragraph</option>`);
    expect(out).toContain(`<option value="bullets">Bullets</option>`);
    expect(out).toContain(`<option value="qa">Q&amp;A</option>`);
    expect(out).not.toContain('value="table"');
    // No "Section by section": a subject has no sections.
    expect(out).not.toContain('value="sections"');
    // The help line is the subject task's own words.
    expect(out).toContain(
      "Summarizes this legislator&#x27;s seat, party, committee assignments, and recorded activity.",
    );
  });

  it("Voting record allows the table; a committee and a roll call offer only their own tasks", () => {
    const votes: SubjectPreset = { ...PERSON_PRESET, task: "person_votes", format: "table" };
    const table = draw(loaded(SIGNED_OUT, votes), { subject: { kind: "person", id: PERSON, asOf: PAGE_AS_OF } });
    expect(table).toContain('<option value="table" selected="">Table of changes</option>');
    expect(subjectFormatAllowed("person_profile", "table")).toBe(false);
    expect(subjectFormatAllowed("person_votes", "table")).toBe(true);

    const committee = draw(loaded(SIGNED_OUT, COMMITTEE_PRESET), { subject: { kind: "committee", id: COMMITTEE, asOf: PAGE_AS_OF } });
    expect(committee).toContain(">Profile<");
    expect(committee).toContain(">Upcoming agenda<");
    expect(committee).not.toContain(">Voting record<");

    const vote = draw(loaded(SIGNED_OUT, VOTE_PRESET), { subject: { kind: "vote", id: VOTE, asOf: PAGE_AS_OF } });
    expect(vote).toContain(">Explain this roll call<");
    expect(vote).not.toContain(">Profile<");
  });

  it("keeps the five pickers, Task through Format as menus and Language segmented", () => {
    expect(SUBJECT_PICKERS.map((p) => [p.label, p.kind])).toEqual([
      ["Task", "menu"],
      ["Audience", "menu"],
      ["Length", "menu"],
      ["Format", "menu"],
      ["Language", "segmented"],
    ]);
    expect(draw(loaded(SIGNED_OUT, PERSON_PRESET), { subject: { kind: "person", id: PERSON, asOf: PAGE_AS_OF } })).toContain('<nav class="seg" aria-label="Language">');
  });
});

describe("a subject answer", () => {
  it("keeps sign-in available during a pending or failed public lookup", () => {
    const waiting = initialState(PERSON_PRESET, SIGNED_OUT);
    for (const state of [waiting, reduce(waiting, { type: "loading" }), reduce(waiting, { type: "load_failed" })]) {
      expect(draw(state)).toContain('href="/sign-in">sign in</a>');
      expect(draw(state)).not.toContain(COPY.lookup_loading);
    }
  });

  it("shows Written from these facts, each fact linked through its page", () => {
    const state = loaded(SIGNED_OUT, PERSON_PRESET, [subjectOutput()]);
    const out = draw(state, { subject: { kind: "person", id: PERSON, asOf: PAGE_AS_OF } });
    // A section heading sits under the panel's h2, never a skipped h4.
    expect(out).toContain(`<h3 class="m-0">${SUBJECT_COPY.written_from_facts}</h3>`);
    expect(out).toContain(`<a href="/people/${PERSON}">Party: Democratic</a>`);
    expect(out).toContain(`<a href="/people/${PERSON}?vsession=s1#votes">Voting record, 2027-28 session: voted on 412 roll calls</a>`);
    // A subject has no bill text version row.
    expect(out).not.toContain(`<dt>${COPY.details_text_version}</dt>`);
    // One source line, at the facts' as-of time, naming stored records.
    expect(out).toContain(`As of <time dateTime="${OLD_AS_OF}">`);
    expect(out).toContain("Kestrel&#x27;s stored records");
  });

  it("shows the facts saved with the answer, not a line matched from the prompt", () => {
    // The stored prompt has a line the saved facts do not, and a saved fact the prompt lacks; only
    // the answer's own facts list shows (K-727 finding 1).
    const output = subjectOutput({ promptTemplate: `<facts as_of="${OLD_AS_OF}">\n- A prompt line with no link\n</facts>` });
    const out = draw(loaded(SIGNED_OUT, PERSON_PRESET, [output]), { subject: { kind: "person", id: PERSON, asOf: PAGE_AS_OF } });
    const facts = out.slice(out.indexOf('class="ask-ai-subject-facts"'), out.indexOf('class="ask-ai-stale"'));
    expect(facts).toContain("Party: Democratic");
    expect(facts).not.toContain("A prompt line with no link");
  });

  it("collapses a long facts list behind details", () => {
    const many = Array.from({ length: 9 }, (_, i) => ({ text: `Fact ${i + 1}`, href: `/people/${PERSON}` }));
    const out = draw(loaded(SIGNED_OUT, PERSON_PRESET, [subjectOutput({ facts: many })]), {
      subject: { kind: "person", id: PERSON, asOf: PAGE_AS_OF },
    });
    expect(out).toContain(`<summary>${SUBJECT_COPY.show_facts}</summary>`);
    expect(out).toContain("Fact 9");
    const short = draw(loaded(SIGNED_OUT, PERSON_PRESET, [subjectOutput()]), {
      subject: { kind: "person", id: PERSON, asOf: PAGE_AS_OF },
    });
    expect(short).not.toContain(SUBJECT_COPY.show_facts);
  });

  it("says when the answer's facts are older than the page, with Run again", () => {
    const state = loaded(WITH_KEY, PERSON_PRESET, [subjectOutput()]);
    const out = draw(state, { subject: { kind: "person", id: PERSON, asOf: PAGE_AS_OF } });
    expect(out).toContain(`>${SUBJECT_COPY.stale_before}<time dateTime="${OLD_AS_OF}">`);
    expect(out).toContain(SUBJECT_COPY.stale_after);
    expect(out).toContain(`>${SUBJECT_COPY.button_run_again}</button>`);
    // A newer answer, or no page as-of, says nothing.
    const fresh = draw(loaded(WITH_KEY, PERSON_PRESET, [subjectOutput({ factsAsOf: PAGE_AS_OF })]), {
      subject: { kind: "person", id: PERSON, asOf: PAGE_AS_OF },
    });
    expect(fresh).not.toContain(SUBJECT_COPY.stale_after);
  });
});

describe("the subject addresses", () => {
  it("puts subject=<kind>:<id> in outputs and requests, and the same five-part preset", () => {
    const mount: SubjectMount = { kind: "person", id: PERSON, asOf: PAGE_AS_OF };
    expect(subjectPresetParam(PERSON_PRESET)).toBe("person_profile.public.words_100.paragraph.en");
    const outputs = new URL(subjectOutputsUrl(mount, PERSON_PRESET), "https://kestrel.test");
    expect(outputs.pathname).toBe("/api/ai/outputs");
    expect(outputs.searchParams.get("subject")).toBe(`person:${PERSON}`);
    expect(outputs.searchParams.get("task")).toBe("person_profile");
    expect(subjectParam(mount)).toEqual({ subject: `person:${PERSON}` });
  });

  it("the bill subject renders exactly the legacy bill section on all three mounts", () => {
    const version = { id: "00000000-0000-4000-8000-000000000002", label: "Substitute bill", hasText: true };
    const compare = { version, earlier: { id: "00000000-0000-4000-8000-000000000001", label: "Original bill", hasText: true } };
    const cases: { legacy: Parameters<typeof AskAiSection>[0]; bill: Parameters<typeof AskAiSection>[0] }[] = [
      {
        legacy: { version, compare, textSource: "the bill text on the Legislature's website", votesHref: "#votes", timeZone: "America/Los_Angeles" },
        bill: {
          subject: { kind: "bill_version", version, compare, textSource: "the bill text on the Legislature's website", votesHref: "#votes" },
          timeZone: "America/Los_Angeles",
        },
      },
      {
        legacy: { className: "", level: 3, version, compare, textSource: "x", votesHref: "/bills/wa#votes" },
        bill: { className: "", level: 3, subject: { kind: "bill_version", version, compare, textSource: "x", votesHref: "/bills/wa#votes" } },
      },
      {
        legacy: { version, compare, textSource: "x", votesHref: "/w/acme/bills/b?tab=votes" },
        bill: { subject: { kind: "bill_version", version, compare, textSource: "x", votesHref: "/w/acme/bills/b?tab=votes" } },
      },
    ];
    for (const c of cases) expect(renderToStaticMarkup(<AskAiSection {...c.bill} />)).toBe(renderToStaticMarkup(<AskAiSection {...c.legacy} />));
  });
});

describe("the account usage table", () => {
  function row(over: Partial<UsageRow> = {}): UsageRow {
    return {
      id: "00000000-0000-4000-8000-000000000001",
      outputId: null,
      provider: "openai",
      model: "gpt-5-mini",
      task: "summary",
      status: "done",
      errorKind: null,
      msTotal: 4200,
      inputTokens: 100,
      outputTokens: 20,
      createdAt: "2026-12-08T19:44:00.000Z",
      subjectId: null,
      ...over,
    };
  }

  it("adds a Subject column that links to the subject's own page, and blank for a key test", () => {
    const out = renderToStaticMarkup(
      <UsageTable
        rows={[
          row(),
          row({ id: "00000000-0000-4000-8000-000000000002", task: "person_profile", subjectKind: "person", subjectId: PERSON, provider: "gemini" }),
          row({ id: "00000000-0000-4000-8000-000000000003", task: "committee_profile", subjectKind: "committee", subjectId: COMMITTEE }),
          row({ id: "00000000-0000-4000-8000-000000000004", task: "vote_explain", subjectKind: "vote", subjectId: VOTE }),
          row({ id: "00000000-0000-4000-8000-000000000005", task: "key_test" }),
        ]}
        next={null}
        paged={false}
      />,
    );
    expect(out).toContain("<th>Subject</th>");
    // A bill row has no subject page, so its kind is plain words, never the old filtered log.
    expect(out).toContain('<td data-label="Subject">Bill version</td>');
    expect(out).not.toContain("/account/ai?subject=");
    expect(out).toContain(`<a href="/people/${PERSON}">Legislator</a>`);
    expect(out).toContain(`<a href="/committees/${COMMITTEE}">Committee</a>`);
    expect(out).toContain(`<a href="/votes/${VOTE}">Roll call</a>`);
    expect(out).toContain('<td data-label="Subject">–</td>');
    expect(subjectKindOf(row())).toBe("bill_version");
    expect(subjectKindOf(row({ task: "key_test" }))).toBeNull();
    expect(subjectKindLabel("person")).toBe("Legislator");
    expect(subjectPageHref({ subjectKind: "vote", subjectId: VOTE })).toBe(`/votes/${VOTE}`);
    expect(subjectPageHref({ subjectKind: "bill_version", subjectId: null })).toBeNull();
    expect(subjectPageHref({ subjectKind: "dashboard", subjectId: "wa" })).toBeNull();
  });

  it("keeps the keyset pager on the plain usage list", () => {
    const out = renderToStaticMarkup(
      <UsageTable rows={[row({ subjectKind: "person", subjectId: PERSON })]} next="abc_123" paged={false} />,
    );
    expect(out).toContain('href="/account/ai?after=abc_123"');
    expect(out).not.toContain("?subject=");
  });
});

describe("no page loader reads the AI tables", () => {
  const source = readFileSync(join(WEB, "lib/data/pageLoads.ts"), "utf8");
  /** One loader's source, from its export to the next top-level export. */
  function loader(name: string): string {
    const at = source.indexOf(`export const ${name} `);
    expect(at, name).toBeGreaterThan(-1);
    const rest = source.slice(at);
    const next = rest.slice(1).search(/\nexport (?:const|async function|function) /);
    return next < 0 ? rest : rest.slice(0, next + 1);
  }

  it("leaves loadPerson, loadCommittee, and loadVotePage without an AI read", () => {
    for (const name of ["loadPerson", "loadCommittee", "loadVotePage"]) {
      const body = loader(name);
      expect(body, name).not.toMatch(/ai\/|aiFacts|factsBuilder|readOutputs|readSubject/);
      expect(body, name).not.toMatch(/\bai_/);
    }
  });

  it("mounts the panel from the page with the subject and the page's as-of, not from the loader", () => {
    for (const file of [
      "app/(public)/people/[id]/page.tsx",
      "app/(public)/committees/[id]/page.tsx",
      "app/(public)/votes/[id]/page.tsx",
      "app/w/[ws]/votes/[id]/page.tsx",
    ]) {
      const page = readFileSync(join(WEB, file), "utf8");
      expect(page, file).toContain("<AskAiSection");
      expect(page, file).toMatch(/subject=\{\{ kind: "(?:person|committee|vote)", id: .*asOf:/);
      // A page render reads nothing for AI: no builder, no facts route, no outputs read.
      expect(page, file).not.toMatch(/factsBuilder|readSubjectOutputs|readOutputs|api\/ai\/(?:facts|outputs)/);
    }
  });

  it("never fetches facts when a page or the panel renders", () => {
    // The facts now come with the saved answer (K-727 finding 1); the route is gone.
    for (const file of [
      "components/ai/panel/AskAiPanel.tsx",
      "components/ai/panel/AskAiSubjectPanel.tsx",
      "lib/ai/subjects/panel.ts",
      "lib/ai/client/onDeviceSubject.ts",
      "lib/route.ts",
    ]) {
      expect(readFileSync(join(WEB, file), "utf8"), file).not.toContain("/api/ai/facts");
    }
  });
});
