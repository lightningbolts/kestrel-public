// K-1046: the one list of pages the site check opens, and the short list of pages it does not, each
// with its reason. Every page in the app's route list (app/**/page.tsx) must be in one of the two;
// k1046-site.test.ts fails on a new page that is in neither, and on an exception that names no page.
import { readdirSync, statSync } from "node:fs";
import { join, relative, sep } from "node:path";

/** What the seed gives the paths: ids and slugs made for this run. */
export type Seed = {
  abbr: string;
  session: string;
  bill: string;
  personId: string;
  committeeId: string;
  voteId: string;
  slug: string;
  billId: string;
  listId: string;
  clientId: string;
  chamberId: string;
};

export type Page = {
  /** The route as app/ names it, without route groups: "/bills/[state]/[session]/[id]". */
  route: string;
  path: (s: Seed) => string;
  signedIn: boolean;
  /** A list or feed: its legislature menu must offer "All legislatures" (rule 4). */
  feed?: boolean;
};

export const PAGES: Page[] = [
  // Public pages, signed out. The three lists with a state name the seed's own legislature: with every
  // legislature they also list what other test files add at the same time, whose codes are ten letters
  // long, as no real one is, and run over the title.
  { route: "/", path: () => "/", signedIn: false },
  { route: "/bills", path: (s) => `/bills?state=${s.abbr}`, signedIn: false, feed: true },
  { route: "/bills/[state]/[session]/[id]", path: (s) => `/bills/${s.abbr}/${s.session}/${s.bill}`, signedIn: false },
  { route: "/bills/[state]/[session]/[id]/text", path: (s) => `/bills/${s.abbr}/${s.session}/${s.bill}/text`, signedIn: false },
  { route: "/embed/bills/[state]/[session]/[id]", path: (s) => `/embed/bills/${s.abbr}/${s.session}/${s.bill}`, signedIn: false },
  { route: "/bot", path: () => "/bot", signedIn: false },
  { route: "/civic", path: () => "/civic", signedIn: false },
  { route: "/committees/[id]", path: (s) => `/committees/${s.committeeId}`, signedIn: false },
  { route: "/compare", path: () => "/compare", signedIn: false },
  { route: "/connections", path: () => "/connections", signedIn: false },
  { route: "/dashboards", path: () => "/dashboards", signedIn: false },
  { route: "/dashboards/[scope]", path: (s) => `/dashboards/${s.abbr}`, signedIn: false },
  { route: "/dashboards/topics", path: () => "/dashboards/topics", signedIn: false },
  { route: "/executive-orders", path: () => "/executive-orders", signedIn: false },
  { route: "/for-organizations", path: () => "/for-organizations", signedIn: false },
  { route: "/hearings", path: (s) => `/hearings?state=${s.abbr}`, signedIn: false, feed: true },
  { route: "/law", path: () => "/law", signedIn: false },
  { route: "/law/[state]", path: () => "/law/wa", signedIn: false },
  { route: "/lobbying", path: () => "/lobbying", signedIn: false, feed: true },
  { route: "/people", path: () => "/people", signedIn: false, feed: true },
  { route: "/people/[id]", path: (s) => `/people/${s.personId}`, signedIn: false },
  { route: "/privacy", path: () => "/privacy", signedIn: false },
  { route: "/statutes", path: () => "/statutes", signedIn: false, feed: true },
  { route: "/terms", path: () => "/terms", signedIn: false },
  { route: "/reps", path: () => "/reps", signedIn: false },
  { route: "/rules", path: () => "/rules", signedIn: false, feed: true },
  { route: "/rules/[state]", path: () => "/rules/wa", signedIn: false },
  { route: "/votes", path: (s) => `/votes?state=${s.abbr}`, signedIn: false, feed: true },
  { route: "/votes/[id]", path: (s) => `/votes/${s.voteId}`, signedIn: false },
  { route: "/sign-in", path: () => "/sign-in", signedIn: false },
  { route: "/sign-up", path: () => "/sign-up", signedIn: false },
  { route: "/health", path: () => "/health", signedIn: false },
  { route: "/invite/[token]", path: () => "/invite/k1046-no-such-invite", signedIn: false },
  { route: "/unsubscribe/[token]", path: () => "/unsubscribe/k1046-no-such-token", signedIn: false },
  // Signed in.
  { route: "/account", path: () => "/account", signedIn: true },
  { route: "/account/ai", path: () => "/account/ai", signedIn: true },
  { route: "/account/follow", path: () => "/account/follow", signedIn: true },
  { route: "/assistant", path: () => "/assistant", signedIn: true },
  { route: "/w", path: () => "/w", signedIn: true },
  { route: "/w/[ws]", path: (s) => `/w/${s.slug}`, signedIn: true, feed: true },
  { route: "/w/[ws]/alerts", path: (s) => `/w/${s.slug}/alerts`, signedIn: true },
  { route: "/w/[ws]/alerts/coverage", path: (s) => `/w/${s.slug}/alerts/coverage`, signedIn: true },
  { route: "/w/[ws]/attention", path: (s) => `/w/${s.slug}/attention`, signedIn: true, feed: true },
  { route: "/w/[ws]/bills/[id]", path: (s) => `/w/${s.slug}/bills/${s.billId}`, signedIn: true },
  { route: "/w/[ws]/chambers/[id]", path: (s) => `/w/${s.slug}/chambers/${s.chamberId}`, signedIn: true },
  { route: "/w/[ws]/clients/[id]", path: (s) => `/w/${s.slug}/clients/${s.clientId}`, signedIn: true, feed: true },
  { route: "/w/[ws]/conflicts", path: (s) => `/w/${s.slug}/conflicts`, signedIn: true },
  { route: "/w/[ws]/drafts", path: (s) => `/w/${s.slug}/drafts`, signedIn: true },
  { route: "/w/[ws]/history", path: (s) => `/w/${s.slug}/history`, signedIn: true, feed: true },
  { route: "/w/[ws]/insights", path: (s) => `/w/${s.slug}/insights`, signedIn: true },
  { route: "/w/[ws]/insights/bills", path: (s) => `/w/${s.slug}/insights/bills`, signedIn: true },
  { route: "/w/[ws]/insights/fiscal", path: (s) => `/w/${s.slug}/insights/fiscal`, signedIn: true },
  { route: "/w/[ws]/insights/fiscal/notes", path: (s) => `/w/${s.slug}/insights/fiscal/notes`, signedIn: true },
  { route: "/w/[ws]/insights/topics", path: (s) => `/w/${s.slug}/insights/topics`, signedIn: true },
  { route: "/w/[ws]/lists/[id]", path: (s) => `/w/${s.slug}/lists/${s.listId}`, signedIn: true, feed: true },
  { route: "/w/[ws]/lobbying", path: (s) => `/w/${s.slug}/lobbying`, signedIn: true },
  { route: "/w/[ws]/lobbying/firm", path: (s) => `/w/${s.slug}/lobbying/firm`, signedIn: true },
  { route: "/w/[ws]/[...missing]", path: (s) => `/w/${s.slug}/no-such-page`, signedIn: true },
  { route: "/w/[ws]/new", path: (s) => `/w/${s.slug}/new`, signedIn: true, feed: true },
  { route: "/w/[ws]/people", path: (s) => `/w/${s.slug}/people`, signedIn: true, feed: true },
  { route: "/w/[ws]/reports", path: (s) => `/w/${s.slug}/reports`, signedIn: true },
  { route: "/w/[ws]/settings", path: (s) => `/w/${s.slug}/settings`, signedIn: true },
  { route: "/w/[ws]/settings/alerts", path: (s) => `/w/${s.slug}/settings/alerts`, signedIn: true },
  { route: "/w/[ws]/settings/billing", path: (s) => `/w/${s.slug}/settings/billing`, signedIn: true },
  { route: "/w/[ws]/settings/clients", path: (s) => `/w/${s.slug}/settings/clients`, signedIn: true },
  { route: "/w/[ws]/settings/slack", path: (s) => `/w/${s.slug}/settings/slack`, signedIn: true },
  { route: "/w/[ws]/votes/[id]", path: (s) => `/w/${s.slug}/votes/${s.voteId}`, signedIn: true },
];

/** Pages the check does not open, each with its reason. Keep it short. */
export const EXCEPTIONS: { route: string; reason: string }[] = [
  { route: "/reps/[id]", reason: "Only redirects to /people/[id], which the check opens." },
  { route: "/dashboards/figures/[id]", reason: "Opens one precomputed dashboard figure; the dashboard job writes figures, and the test database has none to open." },
  { route: "/dashboards/districts/[map]", reason: "Draws a district map from map tiles the test server does not serve." },
  { route: "/dashboards/range/[abbr]", reason: "Reads precomputed daily figures for a date range; the dashboard job writes them, and the test database has none." },
  { route: "/executive-orders/[state]/[number]", reason: "One governor's order: the orders adapters write them, and the check seeds no order text." },
  { route: "/law/[state]/[cite]", reason: "One statute section: the statute adapters write them, and the check seeds no statute text." },
  { route: "/lobbying/lobbyists/[id]", reason: "PR #1072 is rewriting the lobbying pages and their data (components/lobbying, lib/data/lobbying); its own check comes with it." },
  { route: "/lobbying/orgs/[id]", reason: "PR #1072 is rewriting the lobbying pages and their data (components/lobbying, lib/data/lobbying); its own check comes with it." },
  { route: "/rules/[state]/[cite]", reason: "One rule section: the rules adapters write them, and the check seeds no rule text." },
  { route: "/rules/agencies/[id]", reason: "One agency's rulemaking: the rules adapters write agencies, and the check seeds none." },
  { route: "/rules/filings/[id]", reason: "One rule filing: the rules adapters write filings, and the check seeds none." },
  { route: "/assistant/[chatId]", reason: "One saved chat: the same page as /assistant with a thread open, which needs a language model answer the test cannot make." },
  { route: "/w/[ws]/drafts/[id]", reason: "The amendment editor for one draft, which needs a bill version's text the check does not seed." },
  { route: "/w/[ws]/reports/runs/[id]", reason: "One report run's viewer, which reads a PDF the report job writes; the test makes none." },
];

/** Lists and feeds whose legislature menu cannot have "All legislatures" yet, each with its reason. */
export const NO_ALL_LEGISLATURES: { route: string; reason: string }[] = [];

/** Every page route in app/, as "/bills/[state]/[session]/[id]", route groups left out. */
export function appRoutes(appDir: string): string[] {
  const out: string[] = [];
  const walk = (dir: string) => {
    for (const name of readdirSync(dir)) {
      const p = join(dir, name);
      if (statSync(p).isDirectory()) walk(p);
      else if (name === "page.tsx") {
        const route = "/" + relative(appDir, dir).split(sep).filter((part) => part && !/^\(.*\)$/.test(part)).join("/");
        out.push(route === "/" ? "/" : route.replace(/\/$/, ""));
      }
    }
  };
  walk(appDir);
  return out.sort();
}
