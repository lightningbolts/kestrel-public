import { Notes } from "../components/Section";

export function Hero() {
  return (
    <section id="top">
      <h1>Kestrel: how it works inside</h1>
      <p class="lead">
        Kestrel tracks bills in 50 state legislatures and Congress for lobby firms, advocacy groups, and campaigns. The public site is
        free. Paid workspaces add shared lists, positions per client, alerts, amendment drafting, and client reports. It is a{" "}
        <b>write-heavy pipeline behind a read-heavy website</b>.
      </p>
      <div class="cards">
        <div class="card accent" style={{ "--c": "#0f766e" }}>
          <h4>Write side: Python on one VM</h4>
          <p>About 145 cron entries start pollers that read 50+ legislatures, store every raw payload, diff each bill, and record events.</p>
        </div>
        <div class="card accent" style={{ "--c": "#4f46e5" }}>
          <h4>One Postgres database</h4>
          <p>Postgres 17 on Supabase, six schemas, 198 tables. Each schema has exactly one writer.</p>
        </div>
        <div class="card accent" style={{ "--c": "#d97706" }}>
          <h4>A Postgres job queue</h4>
          <p>
            <code>ingest.jobs</code> with <code>FOR UPDATE SKIP LOCKED</code>: alerts, bill text, AI summaries, similarity, and reports.
          </p>
        </div>
        <div class="card accent" style={{ "--c": "#7c3aed" }}>
          <h4>Read side: Next.js on Cloudflare</h4>
          <p>Reads precomputed tables through Hyperdrive. Writes only the app schema, under row-level security.</p>
        </div>
      </div>
      <p class="small muted">
        How to use this page: click boxes in the diagrams, use the flow buttons to light up one path, and step through the sequence players with
        Play or Next. The simulators in sections 4, 6, 7, and 9 let you show a mechanism live. Turn speaker notes off in the side menu when
        you share your screen.
      </p>
      <Notes>
        <p>The 30-second pitch:</p>
        <ul>
          <li>"Kestrel tells a lobbyist within a minute when a bill they care about moves, in any state or Congress, using only free data."</li>
          <li>
            "Inside, it is a polling pipeline that turns messy legislature websites into one normalized bill model, detects real changes by
            hashing, and fans those changes out as alerts and fresh pages."
          </li>
          <li>"The hard parts were correctness (no false or duplicate alerts), politeness to government servers, and safe multi-tenancy."</li>
        </ul>
        <p>It replaced an older product, StatePulse, which relied on paid keyed APIs, sent false alerts from a timestamp bug, and showed mock data. Each of those became a hard rule here.</p>
      </Notes>
    </section>
  );
}
