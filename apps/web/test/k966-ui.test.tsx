// K-966: the two starts in EmptyWorkspaceOnboarding, the GET form, visible progress, the fixed
// button and message rules, and the suggestions without a database (the loader is held open to
// prove the rest of the page streams).
import type { ReactElement } from "react";
import { Writable } from "node:stream";
import { renderToPipeableStream, renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";

vi.mock("next/link", () => ({
  default: ({ href, children, prefetch, ...rest }: { href: string; children: React.ReactNode; prefetch?: boolean }) => {
    void prefetch;
    return (
      <a href={href} {...rest}>
        {children}
      </a>
    );
  },
  useLinkStatus: () => ({ pending: false }),
}));
vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: () => undefined, refresh: () => undefined }),
  usePathname: () => "/w/acme",
  useSearchParams: () => new URLSearchParams(),
  redirect: (to: string) => {
    throw new Error(`redirect ${to}`);
  },
}));

import { EmptyWorkspaceOnboarding } from "@/components/EmptyWorkspaceOnboarding";
import { START_COPY, StartByTopic, StartSuggestionsView } from "@/components/StartByTopic";
import type { StartSuggestions } from "@/lib/data/startTopics";
import { interpretTopic } from "@/lib/topics/interpret";
import { siteCss } from "./k377-css";

const jurisdictions = [
  { id: "wa", name: "Washington", abbr: "wa" },
  { id: "or", name: "Oregon", abbr: "or" },
];

const suggestions: StartSuggestions = {
  rows: [
    {
      id: "bill-1",
      identifier: "HB 1001",
      title: "Prescription drug cost review",
      stage: "in_committee",
      session: "2025-2026",
      abbr: "wa",
      lastActionOn: "2026-02-01",
      lastAction: "Referred to Health Care",
    },
  ],
  totalOpen: 1,
  sources: [{ adapter: "wa-wslws", asOf: "2026-12-20T12:00:00Z" }],
  timeZone: "America/Los_Angeles",
};

function streamParts(el: ReactElement) {
  let html = "";
  let shell!: () => void;
  const shellReady = new Promise<void>((resolve) => (shell = resolve));
  const done = new Promise<string>((resolve, reject) => {
    const out = new Writable({
      write(chunk, _enc, cb) {
        html += String(chunk);
        cb();
      },
    });
    out.on("finish", () => resolve(html));
    out.on("error", reject);
    const stream = renderToPipeableStream(el, {
      onShellReady() {
        stream.pipe(out);
        shell();
      },
      onShellError: reject,
      onError: reject,
    });
  });
  return { shellReady, done, html: () => html };
}

function hrefIn(html: string, pattern: RegExp): string | null {
  for (const m of html.matchAll(/<a[^>]*href="([^"]+)"/g)) {
    const href = m[1]!.replace(/&amp;/g, "&");
    if (pattern.test(href)) return href;
  }
  return null;
}

describe("EmptyWorkspaceOnboarding offers both starts", () => {
  it("puts Start with a topic first and keeps the paste form unchanged", () => {
    const html = renderToStaticMarkup(
      <EmptyWorkspaceOnboarding
        slug="acme"
        workspace="Acme"
        lists={[]}
        jurisdictions={jurisdictions}
      />,
    );
    expect(html).toContain("<h2>Track your first bills</h2>");
    // The two starts are h3 under the h2, in reading order, at the next smaller heading size.
    expect(html).toContain("<h3 id=\"start-topic-head\">Start with a topic</h3>");
    expect(html.indexOf("<h2>Track your first bills</h2>")).toBeLessThan(html.indexOf("<h3 id=\"start-topic-head\">"));
    expect(html.indexOf(START_COPY.heading)).toBeGreaterThan(-1);
    expect(html.indexOf(START_COPY.heading)).toBeLessThan(html.indexOf("<h3>Paste bill numbers</h3>"));
    const css = siteCss().replace(/\/\*[\s\S]*?\*\//g, "");
    const block = (selector: string) => new RegExp(`(?:^|\\n)\\s*${selector.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")}\\s*\\{([^}]*)\\}`).exec(css)?.[1] ?? "";
    expect(block(".ws-area .onboarding .section")).toContain("margin-top: var(--space-5)");
    expect(block(".ws-area .onboarding .section > h3")).toContain("font-size: var(--text-lede)");
    // The Legislatures disclosure wears the site's own caret disclosure, not the browser marker.
    expect(html).toMatch(/<details class="more start-legislatures mb-4">/);
    expect(html).toContain("<summary>Legislatures: Washington</summary>");
    expect(css).toContain("details.more > summary::before");
    // Its check boxes stay real inputs drawn by K-964's themed rules (themed.css).
    expect(html.match(/type="checkbox"/g)).toHaveLength(2);
    expect(css).toContain('input[type="checkbox"]:is(:checked, :indeterminate)');
    expect(html).toContain('method="get"');
    expect(html).toContain('name="start" value="topic"');
    expect(html).toContain('name="topic"');
    expect(html).toContain('name="legislature"');
    // Washington is the default, as the paste form does.
    expect(html).toContain('name="legislature" checked="" value="wa"');
    expect(html).toContain('name="legislature" value="or"');
    // Example topics are links carrying the topic in the address.
    expect(html).toContain("start=topic&amp;topic=prescription");
    // Find bills is the filled button until results load.
    expect(html).toMatch(/<button[^>]*class="btn primary"[^>]*>Find bills<\/button>/);
    expect(html.match(/class="btn primary"/g)?.length).toBe(2); // Add bills in the paste form, untouched
    // The paste form is untouched.
    expect(html).toContain('name="bills"');
    expect(html).toContain("Add bills");
    expect(html).toContain("Paste up to 200 bill numbers into Watchlist (Acme), separated by commas, semicolons or new lines.");
  });

  it("shows the GET choices from the address with scripts off", () => {
    const html = renderToStaticMarkup(
      <EmptyWorkspaceOnboarding
        slug="acme"
        workspace="Acme"
        lists={[]}
        jurisdictions={jurisdictions}
        path="/w/acme"
        query={{ start: "topic", topic: "prescription drugs", legislature: ["wa", "or"] }}
      />,
    );
    expect(html).toContain('value="prescription drugs"');
    expect(html).toContain('name="legislature" checked="" value="wa"');
    expect(html).toContain('name="legislature" checked="" value="or"');
  });

  it("asks for another topic when the words have no meaning", () => {
    const html = renderToStaticMarkup(
      <StartByTopic
        slug="acme"
        workspace="Acme"
        path="/w/acme"
        jurisdictions={jurisdictions}
        query={{ start: "topic", topic: "the of and", legislature: "wa" }}
      />,
    );
    expect(html).toContain(START_COPY.noTopic);
    expect(html).not.toContain("Save topic alert");
    expect(html).not.toContain('name="bill"');
  });

  it("caps the legislatures in the address at four with a clear message", () => {
    expect(START_COPY.maxLegislatures).toBe("Choose up to 4 legislatures.");
    const html = renderToStaticMarkup(
      <StartByTopic
        slug="acme"
        workspace="Acme"
        path="/w/acme"
        jurisdictions={jurisdictions}
        query={{
          start: "topic",
          topic: "prescription drugs",
          legislature: ["wa", "or", "ca", "tx", "ny"],
        }}
      />,
    );
    expect(html).toContain(START_COPY.maxLegislatures);
    expect(html).not.toContain('data-start-count');
  });

  it("shows the empty-open message as plain text, the ended-bill link, no check box and one Save topic alert button", () => {
    const topic = interpretTopic("prescription drugs");
    const html = renderToStaticMarkup(
      <StartSuggestionsView
        slug="acme"
        workspace="Acme"
        path="/w/acme"
        plan="firm"
        jurisdictions={jurisdictions}
        query={{ start: "topic", topic: "prescription drugs", legislature: "wa" }}
        listId={null}
        rawTopic="prescription drugs"
        topic={topic}
        abbrs={["wa"]}
        suggestions={{ ...suggestions, rows: [], totalOpen: 0 }}
      />,
    );
    expect(html).toContain("No open bills match this topic in Washington");
    expect(html).toContain("See ended bills for this topic");
    expect(html).toContain("/w/acme/insights/topics?");
    const ended = hrefIn(html, /status=ended/);
    expect(ended).toBeTruthy();
    expect(ended).toContain("state=wa");
    // At zero the count is plain text, never a link to an empty list.
    expect(html).not.toContain("status=open");
    expect(html).not.toMatch(/<a[^>]*>No open bills match this topic in Washington<\/a>/);
    expect(html).toMatch(/<p data-start-count="0"[^>]*>No open bills match this topic in Washington\.<\/p>/);
    expect(html).not.toContain('name="alert"');
    expect(html).not.toContain('type="checkbox"');
    expect(html).toContain("Save topic alert");
    expect(html).toMatch(/<button(?=[^>]*class="btn primary")(?=[^>]*name="intent")(?=[^>]*value="alert")[^>]*>Save topic alert<\/button>/);
    expect(html).not.toContain("Add selected bills");
  });

  it("shows open bills with every box unticked, terms, source and as-of", () => {
    const topic = interpretTopic("prescription drugs");
    const html = renderToStaticMarkup(
      <StartSuggestionsView
        slug="acme"
        workspace="Acme"
        path="/w/acme"
        plan="firm"
        jurisdictions={jurisdictions}
        query={{ start: "topic", topic: "prescription drugs", legislature: "wa" }}
        listId={null}
        rawTopic="prescription drugs"
        topic={topic}
        abbrs={["wa"]}
        suggestions={suggestions}
      />,
    );
    expect(html).toContain("1 open bill matches this topic in Washington");
    expect(html).toContain("Searched for:");
    expect(html).toContain("As of");
    expect(html).toContain("Washington Legislative Web Services");
    expect(html).toContain("HB 1001");
    expect(html).toContain("Prescription drug cost review");
    expect(html).toContain("Referred to Health Care");
    expect(html).toMatch(/name="bill" value="bill-1"/);
    expect(html).not.toMatch(/name="bill"[^>]*checked/);
    expect(html).not.toMatch(/name="alert"[^>]*checked/);
    // Both check boxes are Kestrel's own themed inputs.
    expect(html.match(/type="checkbox"/g)).toHaveLength(2);
    expect(html).toContain("Add selected bills");
    expect(html).not.toContain("Save topic alert");
    expect(html).toMatch(/<button(?=[^>]*class="btn primary")(?=[^>]*name="intent")(?=[^>]*value="add")[^>]*>Add selected bills<\/button>/);
    expect(html).toContain("See ended bills for this topic");
    expect(html).toContain(START_COPY.alertChoice.replace("{places}", "Washington"));
    expect(html).toContain(START_COPY.destination);
    // The tick sits beside the bill number in one cell, and the alert line is spaced from the table.
    expect(html).toMatch(/<td[^>]*class="start-bill-td"[^>]*>[\s\S]*?name="bill"[\s\S]*?HB 1001[\s\S]*?<\/td>/);
    expect(html).toMatch(/<label class="check mt-4">/);
    const open = hrefIn(html, /status=open/);
    expect(open).toBeTruthy();
    expect(open).toContain("Washington");
  });

  it("never offers the alert for a chosen legislature that cannot take one", () => {
    const topic = interpretTopic("prescription drugs");
    const places = [...jurisdictions, { id: "zz", name: "Test Territory", abbr: "zz" }];
    const html = renderToStaticMarkup(
      <StartSuggestionsView
        slug="acme"
        workspace="Acme"
        path="/w/acme"
        plan="firm"
        jurisdictions={places}
        query={{ start: "topic", topic: "prescription drugs", legislature: ["wa", "zz"] }}
        listId={null}
        rawTopic="prescription drugs"
        topic={topic}
        abbrs={["wa", "zz"]}
        suggestions={suggestions}
      />,
    );
    expect(html).toContain("Add selected bills");
    expect(html).not.toContain('name="alert"');
    expect(html).not.toContain("Alert me when a new bill");
    expect(html).not.toContain("Save topic alert");
  });

  it("confirms what an alert will send and when only when the page verified it", () => {
    const query = { start: "topic", topic: "prescription drugs", legislature: "wa", startSaved: "alert" };
    const forged = renderToStaticMarkup(
      <StartByTopic slug="acme" workspace="Acme" path="/w/acme" jurisdictions={jurisdictions} plan="firm" query={query} />,
    );
    expect(forged).not.toContain("Topic alert saved.");
    expect(forged).not.toContain("data-start-saved");
    const html = renderToStaticMarkup(
      <StartByTopic
        slug="acme"
        workspace="Acme"
        path="/w/acme"
        jurisdictions={jurisdictions}
        plan="firm"
        query={query}
        alertSaved
      />,
    );
    expect(html).toContain("Topic alert saved.");
    expect(html).toContain("bell alert and an email");
    expect(html).toContain("as soon as a new bill on this topic is filed in Washington");
    const free = renderToStaticMarkup(
      <StartByTopic
        slug="acme"
        workspace="Acme"
        path="/w/acme"
        jurisdictions={jurisdictions}
        plan="public"
        query={query}
        alertSaved
      />,
    );
    expect(free).toContain("bell alert as soon as a new bill");
    expect(free).not.toContain("and an email");
  });

  it("uses fixed codes for errors and notes, never free text from the address", () => {
    const base = { start: "topic", topic: "prescription drugs", legislature: "wa" };
    const forged = renderToStaticMarkup(
      <StartByTopic
        slug="acme"
        workspace="Acme"
        path="/w/acme"
        jurisdictions={jurisdictions}
        query={{ ...base, startError: "Topic alert saved. forged", startNote: "Every selected bill is already on that list. forged" }}
      />,
    );
    expect(forged).not.toContain("Topic alert saved. forged");
    expect(forged).not.toContain("forged");
    const known = renderToStaticMarkup(
      <StartByTopic
        slug="acme"
        workspace="Acme"
        path="/w/acme"
        jurisdictions={jurisdictions}
        query={{ ...base, startError: "noTopic", startNote: "already" }}
      />,
    );
    expect(known).toContain(START_COPY.noTopic);
    expect(known).toContain(START_COPY.already);
  });

  it("streams visible progress and never blocks the rest of the page", async () => {
    let release!: (value: StartSuggestions) => void;
    const load = () => new Promise<StartSuggestions>((resolve) => (release = resolve));
    const tree = (
      <div>
        <p data-rest="">Rest of the page</p>
        <StartByTopic
          slug="acme"
          workspace="Acme"
          path="/w/acme"
          jurisdictions={jurisdictions}
          query={{ start: "topic", topic: "prescription drugs", legislature: "wa" }}
          loadSuggestions={load}
        />
      </div>
    );
    const parts = streamParts(tree);
    await parts.shellReady;
    expect(parts.html()).toContain("Rest of the page");
    expect(parts.html()).toContain(START_COPY.loadingIn.replace("{places}", "Washington"));
    expect(parts.html()).toContain('aria-busy="true"');
    expect(parts.html()).not.toContain("HB 1001");
    release(suggestions);
    const html = await parts.done;
    expect(html).toContain("HB 1001");
    expect(html).toContain("1 open bill matches this topic in Washington");
    expect(html).toMatch(/<button[^>]*class="btn"[^>]*>Find bills<\/button>/);
    expect(html.match(/class="btn primary"/g)?.length).toBe(1);
  });
});
