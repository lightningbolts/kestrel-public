// Law hub (K-585, building on K-168 / decision 0599): unified overview of Bills, Floor votes (K-858),
// Executive Orders, Hearings, Statutes, Rules and Lobbying (K-956) across all covered jurisdictions, with live counts and direct deep links.
import Link from "next/link";
import { permanentRedirect } from "next/navigation";
import * as route from "@/lib/route";
import { sharedRead } from "@/lib/cache";
import { PageShell } from "@/components/PageShell";
import { loadLawHub } from "@/lib/data/lawHub";
import { statutesHref } from "@/lib/statutes/feed";
import { formatCount, formatDate } from "@/lib/format";

export const dynamic = "force-dynamic";

export const metadata = {
  title: "Law",
  description:
    "Bills, floor votes, executive orders, committee hearings, and statutes across all 50 states, D.C., Puerto Rico, and Congress, with the agency rules and lobbying disclosures loaded so far.",
};

export default route.public(async function LawIndexPage({ searchParams }: { searchParams?: Promise<{ q?: string | string[] }> } = {}) {
  // The statute search lived here until K-1232; its addresses keep working.
  const asked = (await searchParams)?.q;
  if (asked) permanentRedirect(statutesHref({ state: null, session: null, q: Array.isArray(asked) ? (asked[0] ?? "") : asked }));
  const hub = await sharedRead(["law", "hub-v3"], (client) => loadLawHub(client));
  const totalSections = hub.codes.reduce((sum, c) => sum + c.sections, 0);

  return (
    <PageShell
      crumbs={
        <>
          <Link href="/">Kestrel</Link> / Law
        </>
      }
      title="Law"
      meta="Legislation, floor votes, executive orders, committee hearings, statutes, agency rules, and lobbying disclosures from official public sources."
    >
      <div className="dash">
        <section className="section" aria-labelledby="law-pillars">
          <div className="section-head k-head">
            <h2 id="law-pillars">Explore by type of law</h2>
          </div>
          <div className="law-kinds">
            <article className="law-kind">
              <h3>
                <Link href="/bills">Bills</Link>
              </h3>
              <p>
                Track active and historical bills, full text, roll-call votes, sponsors, and fiscal notes.
              </p>
              <div className="law-figures">
                <div>
                  <b>
                    <Link href="/bills">{formatCount(hub.bills.total)}</Link>
                  </b>
                  <span>Bills tracked</span>
                </div>
                <div>
                  <b>{formatCount(hub.bills.enacted)}</b>
                  <span>Enacted</span>
                </div>
                <div>
                  <b>{formatCount(hub.bills.jurisdictions)}</b>
                  <span>Jurisdictions</span>
                </div>
              </div>
            </article>

            <article className="law-kind">
              <h3>
                <Link href="/votes">Floor votes</Link>
              </h3>
              <p>Every floor roll call, with its result and its Aye and Nay count, filtered by chamber, result, date, or bill.</p>
              <div className="law-figures">
                <div>
                  <b>
                    <Link href="/votes">{formatCount(hub.votes.legislatures)}</Link>
                  </b>
                  <span>Legislatures</span>
                </div>
                <div>
                  <b>{hub.votes.latestVotedOn ? formatDate(hub.votes.latestVotedOn) : "—"}</b>
                  <span>Latest roll call</span>
                </div>
              </div>
            </article>

            <article className="law-kind">
              <h3>
                <Link href="/executive-orders">Executive orders</Link>
              </h3>
              <p>Presidential and gubernatorial executive orders with signed dates, status, and full text.</p>
              <div className="law-figures">
                <div>
                  <b>
                    <Link href="/executive-orders">{formatCount(hub.orders.total)}</Link>
                  </b>
                  <span>Orders stored</span>
                </div>
                <div>
                  <b>{formatCount(hub.orders.jurisdictions)}</b>
                  <span>Jurisdictions</span>
                </div>
                <div>
                  <b>{hub.orders.latestSignedOn ? formatDate(hub.orders.latestSignedOn) : "—"}</b>
                  <span>Latest signed</span>
                </div>
              </div>
            </article>

            <article className="law-kind">
              <h3>
                <Link href="/hearings">Hearings</Link>
              </h3>
              <p>Upcoming and past committee hearings, bill agendas, rooms, and public testimony counts.</p>
              <div className="law-figures">
                <div>
                  <b>
                    <Link href="/hearings">{formatCount(hub.hearings.upcoming)}</Link>
                  </b>
                  <span>Upcoming</span>
                </div>
                <div>
                  <b>{formatCount(hub.hearings.past)}</b>
                  <span>Past</span>
                </div>
                <div>
                  <b>{formatCount(hub.hearings.jurisdictions)}</b>
                  <span>Jurisdictions</span>
                </div>
              </div>
            </article>

            <article className="law-kind" id="statutes">
              <h3>
                <Link href="/statutes">Statutes</Link>
              </h3>
              <p>Current state codes and the U.S. Code with tree maps, icicles, outlines, and bill links.</p>
              <div className="law-figures">
                <div>
                  <b>{formatCount(hub.codes.length)}</b>
                  <span>Codes</span>
                </div>
                <div>
                  <b>{formatCount(totalSections)}</b>
                  <span>Sections</span>
                </div>
              </div>
            </article>

            <article className="law-kind">
              <h3>
                <Link href="/rules">Rules</Link>
              </h3>
              <p>Agency rulemaking, open comment periods, rule hearings, and the administrative codes.</p>
              {hub.rules.codes > 0 && (
                <div className="law-figures">
                  <div>
                    <b>{formatCount(hub.rules.codes)}</b>
                    <span>{hub.rules.codes === 1 ? "Code" : "Codes"}</span>
                  </div>
                  <div>
                    <b>{formatCount(hub.rules.sections)}</b>
                    <span>Sections</span>
                  </div>
                </div>
              )}
            </article>

            <article className="law-kind">
              <h3>
                <Link href="/lobbying">Lobbying</Link>
              </h3>
              <p>Who lobbies, what they report spending, and the bills their reports name.</p>
              {hub.lobbying.jurisdictions > 0 && (
                <div className="law-figures">
                  <div>
                    <b>{formatCount(hub.lobbying.jurisdictions)}</b>
                    <span>{hub.lobbying.jurisdictions === 1 ? "Jurisdiction" : "Jurisdictions"}</span>
                  </div>
                </div>
              )}
            </article>
          </div>
        </section>
      </div>
    </PageShell>
  );
});
