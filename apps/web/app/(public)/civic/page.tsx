// Civic tools (spec sections 8 and 17): contact your legislators, testify or comment, voting
// information, and how a bill becomes law in this legislature. Every outside link comes from
// core.civic_links, which the owner enters by hand; a missing link says so instead of guessing.
// Each part is a section under a 36 px head, every other one on a white band, with no boxes (the
// Civic board, K-380; decision 0447).
import type { Metadata } from "next";
import Link from "next/link";
import * as route from "@/lib/route";
import { safeExternalUrl } from "@/lib/url";
import { OutLink } from "@/components/OutLink";
import { sharedRead } from "@/lib/cache";
import { SourceLine } from "@/components/SourceLine";
import { LegislatureSwitch } from "@/components/LegislatureSwitch";
import type { ReactNode } from "react";
import { PageShell } from "@/components/PageShell";
import { knownLegislature } from "@/lib/data/known";
import {
  civicLinks,
  currentSession,
  fillLink,
  jurisdiction,
  jurisdictionsWithBills,
  latestRead,
  latestCutoffSession,
  sessionCutoffs,
  takesTestimony,
  upcomingHearings,
} from "@/lib/data/public";
import { chambersFor } from "@/lib/data/bills";
import { legislatureLabel } from "@/lib/data/bill-filters";
import { readDistrictCookie } from "@/lib/data/reps";
import { dashboard } from "@/lib/data/dashboards";
import { formatDate } from "@/lib/format";
import { soleChamber, stageLabel, stagesFor } from "@/lib/stages";
import { legislatureName, placeName } from "@/lib/congress";

export const dynamic = "force-dynamic";

type SP = Record<string, string | string[] | undefined>;

/** The legislature the reader asked for, then the one the district cookie saved, else null. A
 * national page never picks Washington for a reader who has not chosen (audit finding 18). */
async function chosenState(sp: SP): Promise<string | null> {
  const choice = await readDistrictCookie();
  return (await knownLegislature(sp.state)) ?? (await knownLegislature(choice?.stateAbbr)) ?? null;
}

/** "Civic tools: Washington State Legislature" in the tab (decision 0406). */
export async function generateMetadata({ searchParams }: { searchParams: Promise<SP> }): Promise<Metadata> {
  const wanted = await chosenState(await searchParams);
  if (!wanted) return { title: "Civic tools" };
  const state = await sharedRead(["jurisdiction", wanted], (client) => jurisdiction(client, wanted));
  return { title: state ? `Civic tools: ${legislatureName({ abbr: state.abbr, name: state.legislatureName })}` : "Civic tools" };
}

const VOTING_KINDS: [string, string][] = [
  ["voter_registration", "Register to vote or check your registration"],
  ["ballot_lookup", "Find your ballot and voters' guide"],
  ["election_office", "Your election office"],
];

export default route.public(async function CivicPage({
  searchParams,
}: {
  searchParams: Promise<SP>;
}) {
  const sp = await searchParams;
  const choice = await readDistrictCookie();
  const wanted = await chosenState(sp);
  if (!wanted) {
    // No state chosen: ask for one, with no tools until the reader picks (audit finding 18).
    const states = await sharedRead(["civic", "states"], (client) => jurisdictionsWithBills(client));
    return (
      <PageShell
        crumbs="Kestrel / Civic tools"
        title="Civic tools"
        meta="Choose a legislature to see how to contact your legislators, testify, vote, and follow a bill."
        actions={
          <LegislatureSwitch
            action="/civic"
            current=""
            legislatures={[
              { abbr: "", label: "Choose a legislature" },
              ...states.map((s) => ({ abbr: s.abbr, label: legislatureLabel(s) })),
            ]}
          />
        }
      >
        <nav className="civic-picks" aria-label="Legislatures">
          {states.map((s) => (
            <Link key={s.abbr} href={`/civic?state=${s.abbr}`} prefetch={false}>{legislatureLabel(s)}</Link>
          ))}
        </nav>
      </PageShell>
    );
  }
  // The same for every reader of this state, so it comes from the shared cache (decision 0037).
  const data = await sharedRead(["civic", wanted], async (client) => {
    const state = await jurisdiction(client, wanted);
    if (!state) return null;
    const links = await civicLinks(client, state.abbr);
    const chambers = await chambersFor({ client }, state.id);
    const dash = await dashboard(client, state.abbr);
    const summary = dash?.panels.find((p) => p.name === "summary")?.panel ?? null;
    const cutoffSession = await latestCutoffSession(client, state.id);
    const session = cutoffSession ?? await currentSession(client, state.id);
    const sessionId = cutoffSession?.id ?? summary?.sessionId ?? session?.id ?? null;
    const sessionName = cutoffSession?.name ?? summary?.sessionName ?? session?.name ?? null;
    const cutoffs = sessionId ? await sessionCutoffs(client, sessionId) : [];
    const hearings = await upcomingHearings(client, { abbr: state.abbr, days: 7, wholeDays: true });
    const read = await latestRead(client, state.id);
    const states = await jurisdictionsWithBills(client);
    return { state, links, chambers, sessionName, cutoffs, hearings, read, states };
  });
  if (!data) {
    return (
      <PageShell
        crumbs="Kestrel / Civic tools"
        title="Civic tools"
      >
        <p className="empty box">
          We do not cover that legislature. <Link href="/bills">Browse bills</Link>.
        </p>
      </PageShell>
    );
  }
  const { state, links, chambers, sessionName, cutoffs, hearings, read, states } = data;
  const link = (kind: string) => links.find((l) => l.kind === kind);
  const comment = link("comment_form");
  const signup = link("testimony_signup");
  const publicHearings = hearings.filter(takesTestimony);
  const voting = new Set(VOTING_KINDS.map(([kind]) => kind));
  const checkedOn =
    links
      .filter((l) => voting.has(l.kind) && safeExternalUrl(fillLink(l.urlPattern, {})))
      .map((l) => l.checkedOn)
      .filter((d): d is string => Boolean(d))
      .sort()
      .at(-1) ?? null;
  const legislative = chambers.filter((c) => c.kind !== "joint").sort((a, b) => (a.kind < b.kind ? 1 : -1));
  // One chamber (D.C., Nebraska): no second-chamber stages, and passage there is final (decision 0406).
  const sole = soleChamber(chambers);
  const place = placeName(state);
  const steps = stagesFor(sole);
  return (
    <PageShell
      crumbs="Kestrel / Civic tools"
      eyebrow={state.legislatureName}
      title="Civic tools"
      actions={
        states.length > 1 ? (
          <LegislatureSwitch
            action="/civic"
            current={state.abbr}
            legislatures={states.map((s) => ({ abbr: s.abbr, label: legislatureLabel(s) }))}
          />
        ) : null
      }
    >
      <Part id="contact" title="Contact your legislators" band>
        <p className="pp-p">
          {choice ? (
            <>
              <Link href="/reps">See your legislators</Link> with their phone numbers, email, and office addresses.
            </>
          ) : (
            <>
              <Link href="/reps#how-it-works">Type your address</Link> to find your legislators and how to reach them.
            </>
          )}
        </p>
      </Part>

      <Part
        id="testify"
        title="Testify or comment on a bill"
        aside={<Link href={`/hearings?state=${state.abbr}`}>All hearings in the next 7 days</Link>}
      >
        <p className="pp-p">
          {publicHearings.length === 0
            ? "No public hearings are scheduled in the next 7 days."
            : `${publicHearings.length} ${publicHearings.length === 1 ? "public hearing is" : "public hearings are"} scheduled in the next 7 days.`}
        </p>
        <dl className="pp-dl">
          <div>
            <dt>Sign up to testify</dt>
            <dd>
              {signup ? (
                (() => {
                  const url = safeExternalUrl(fillLink(signup.urlPattern, {}));
                  return url ? (
                    <a href={url} rel="noopener">
                      {signup.label}
                    </a>
                  ) : (
                    <>Each hearing on the <Link href={`/hearings?state=${state.abbr}`}>hearings page</Link> links to its sign-up form.</>
                  );
                })()
              ) : (
                <span className="note">We have no testimony sign-up link on file for {place} yet.</span>
              )}
            </dd>
          </div>
          <div>
            <dt>Comment on a bill</dt>
            <dd>
              {comment ? (
                <>Each bill page links to the Legislature&apos;s own comment form for that bill.</>
              ) : (
                <span className="note">We have no official comment form on file for {place} yet.</span>
              )}
            </dd>
          </div>
        </dl>
        <SourceLine sources={hearings} fallback={read} timeZone={state.timezone} />
      </Part>

      <Part id="voting" title="Voting" band>
        <dl className="pp-dl">
          {VOTING_KINDS.map(([kind, term]) => {
            const l = link(kind);
            const url = l ? safeExternalUrl(fillLink(l.urlPattern, {})) : null;
            return (
              <div key={kind}>
                <dt>{term}</dt>
                <dd>
                  {l && url ? (
                    <a href={url} rel="noopener">
                      {l.label}
                    </a>
                  ) : (
                    <span className="note">None on file for {place} yet.</span>
                  )}
                </dd>
              </div>
            );
          })}
        </dl>
        {/* One checked date under the group, not once per link (audit finding 33). */}
        {checkedOn ? <p className="note">Link checked {formatDate(checkedOn)}.</p> : null}
      </Part>

      <Part id="how" title={`How a bill becomes law in ${place}`}>
        <p className="pp-p">
          {legislative.length === 1
            ? `The ${legislative[0]!.name} is the only chamber. `
            : legislative.length > 1
              ? `A bill must pass both the ${legislative.map((c) => c.name).join(" and the ")} in the same form. `
              : ""}
          Each bill moves through these stages:
        </p>
        {/* Each stage over a stage bar filled to it, as on the bill pages (Civic board); the bar
            only repeats the step's place, so it is hidden from screen readers. */}
        <ol className="pp-steps">
          {steps.map((s, i) => (
            <li key={s}>
              <span className="pips" aria-hidden="true">
                {steps.map((p, j) => (
                  <span key={p} className={j <= i ? "pip on" : "pip"} />
                ))}
              </span>
              {stageLabel(s, state.abbr, sole)}
            </li>
          ))}
        </ol>
      </Part>

      <Part id="deadlines" title={`Deadlines${sessionName ? `, ${sessionName}` : ""}`} band>
        <p className="pp-p">A session cutoff is the date a bill must clear a stage to stay alive for the session.</p>
        {cutoffs.length === 0 ? (
          <p className="empty pp-empty">The cutoff dates for this session are not entered yet.</p>
        ) : (
          <div className="scroll-x pp-flat">
            <table className="t">
              <thead>
                <tr>
                  <th>Date</th>
                  <th>Cutoff</th>
                  <th>Chamber</th>
                </tr>
              </thead>
              <tbody>
                {cutoffs.map((c) => (
                  <tr key={`${c.kind}-${c.chamberName ?? "both"}-${c.cutoffOn}`}>
                    <td className="nowrap">{formatDate(c.cutoffOn)}</td>
                    <td>
                      <OutLink href={c.sourceUrl} fallback={c.label}>
                        {c.label}
                      </OutLink>
                      {c.exemptNote ? <div className="note">{c.exemptNote}</div> : null}
                    </td>
                    <td>{c.chamberName ?? sole ?? "Both"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        {/* The cutoffs come from the legislature's own feed: its newest read (decision 0393). */}
        <SourceLine sources={[]} fallback={read} timeZone={state.timezone} />
      </Part>
    </PageShell>
  );
});

/** One part of the page: a section head and its content, on a white band when `band` is set. */
function Part({
  id,
  title,
  aside,
  band = false,
  children,
}: {
  id: string;
  title: ReactNode;
  aside?: ReactNode;
  band?: boolean;
  children: ReactNode;
}) {
  return (
    <section id={id} className={band ? "pp-sec pp-band" : "pp-sec"} aria-labelledby={`${id}-h`}>
      <div className="section-head">
        <h2 id={`${id}-h`}>{title}</h2>
        {aside ? <div className="note">{aside}</div> : null}
      </div>
      {children}
    </section>
  );
}
