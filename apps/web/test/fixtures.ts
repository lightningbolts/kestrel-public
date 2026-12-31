// Test fixtures against the local database (KESTREL_DB_NAME). Core rows are written as the
// `kestrel` superuser, because only the normalizer writes core in production (AGENTS.md rule 2).
// Users, workspaces, lists, and invitations are made through the web app's own code as
// kestrel_web, so the fixtures exercise the real paths. Every name carries a random tag, so test
// files can run at the same time, and `cleanup` removes what a file made. A file deletes only
// rows it created. Rows several files share (the Washington jurisdiction) come from
// shared-fixtures-setup.ts, and no test file creates or deletes them.
import { randomBytes } from "node:crypto";
import type { Client } from "pg";
import { asUser, inWorkspace, newClient, signIn } from "@/lib/db";
import { resolveConnection } from "@/lib/db/connection";

const db = process.env.KESTREL_DB_NAME ?? "kestrel";
const host = process.env.KESTREL_DB_HOST ?? "localhost";
const ADMIN_URL = `postgres://kestrel:kestrel@${host}:5432/${db}`;

export function tag(): string {
  return randomBytes(4).toString("hex");
}

export async function admin(): Promise<Client> {
  const c = newClient(ADMIN_URL);
  await c.connect();
  return c;
}

export type Core = {
  jurisdictionId: string;
  abbr: string;
  lower: string;
  upper: string;
  bills: { id: string; identifier: string }[];
  versionId: string;
  voteId: string;
};

/** A jurisdiction with two chambers, three bills, actions, a stage change, and one roll call. */
export async function makeCore(t: string): Promise<Core> {
  const c = await admin();
  try {
    const jurisdictionId = `ocd-jurisdiction/test:k09-${t}/government`;
    const abbr = `t${t}`;
    // kind 'city' keeps the test abbreviation out of the unique index for states.
    await c.query(
      `insert into core.jurisdictions (id, kind, name, abbr, timezone, legislature_name)
       values ($1, 'city', $2, $3, 'America/Los_Angeles', 'Test Legislature')`,
      [jurisdictionId, `Test ${t}`, abbr],
    );
    const lower = `k09-${t}-lower`;
    const upper = `k09-${t}-upper`;
    await c.query(
      `insert into core.chambers (id, jurisdiction_id, kind, name, member_title, seats) values
       ($1, $3, 'lower', 'House of Representatives', 'Representative', 98),
       ($2, $3, 'upper', 'Senate', 'Senator', 49)`,
      [lower, upper, jurisdictionId],
    );
    const session = await c.query<{ id: string }>(
      `insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering, start_date)
       values ($1, '2027-2028', '2027-28 session', 'biennium', true, '2027-01-11') returning id`,
      [jurisdictionId],
    );
    const sessionId = session.rows[0]!.id;
    const bills: Core["bills"] = [];
    for (const [n, title] of [
      [1, "Concerning tenant protections"],
      [2, "Concerning water rights"],
      [3, "Concerning school levies"],
    ] as const) {
      const r = await c.query<{ id: string }>(
        `insert into core.bills (jurisdiction_id, session_id, origin_chamber_id, bill_type, base_number,
                                 identifier, title, stage, introduced_on, last_action_on, content_hash, changed_at)
         values ($1, $2, $3, 'HB', $4, $5, $6, 'passed_origin', '2027-01-12', '2027-02-20', '\\x00', now())
         returning id`,
        [jurisdictionId, sessionId, lower, n, `HB ${n}`, title],
      );
      bills.push({ id: r.rows[0]!.id, identifier: `HB ${n}` });
    }
    const b1 = bills[0]!.id;
    await c.query(
      `insert into core.bill_actions (bill_id, ordinal, acted_on, chamber_id, actor, description, action_hash) values
       ($1, 1, '2027-01-12', $2, 'chamber', 'First reading, referred to Housing.', '\\x01'),
       ($1, 2, '2027-02-03', $2, 'committee', 'Executive action taken; do pass.', '\\x02'),
       ($1, 3, '2027-02-20', $2, 'chamber', 'Third reading, passed; yeas, 57; nays, 40.', '\\x03'),
       ($1, 4, '2027-02-22', $3, 'chamber', 'First reading, referred to Housing.', '\\x04')`,
      [b1, lower, upper],
    );
    await c.query(
      `insert into core.event_keys (bill_id, type, dedupe_key) values ($1, 'stage.changed', 'in_committee>passed_origin')`,
      [b1],
    );
    const version = await c.query<{ id: string }>(
      `insert into core.bill_versions (bill_id, source_version_key, version_label, ordinal, url)
       values ($1, 'v1', 'Original', 1, 'https://example.test/hb1.pdf') returning id`,
      [b1],
    );
    const vote = await c.query<{ id: string }>(
      `insert into core.votes (session_id, chamber_id, bill_id, voted_on, motion, motion_kind, threshold,
                               record_kind, result, reported_counts, counts_match, source_key)
       values ($1, $2, $3, '2027-02-20', 'Final passage', 'passage', 'majority_elected', 'roll_call',
               'pass', '{"aye": 3, "nay": 2}', true, $4) returning id`,
      [sessionId, lower, b1, `k09-${t}-vote`],
    );
    const voteId = vote.rows[0]!.id;
    await c.query(
      `insert into core.vote_casts (vote_id, name_raw, position, party_at_vote, district_at_vote) values
       ($1, 'Moreno', 'aye', 'Democratic', '15'), ($1, 'Lee', 'aye', 'Democratic', '3'),
       ($1, 'Park', 'aye', 'Republican', '9'), ($1, 'Diaz', 'nay', 'Republican', '12'),
       ($1, 'Fox', 'nay', 'Republican', '7'), ($1, 'Kim', 'excused', 'Democratic', '1')`,
      [voteId],
    );
    return { jurisdictionId, abbr, lower, upper, bills, versionId: version.rows[0]!.id, voteId };
  } finally {
    await c.end();
  }
}

export async function makeUser(t: string, name: string): Promise<{ id: string; email: string }> {
  const email = `${name.toLowerCase()}-${t}@k09.test`;
  const id = await signIn(`user_${name}_${t}`, { email, name: `${name} ${t}` });
  return { id: id!, email };
}

export async function makeWorkspace(userId: string, slug: string, name: string): Promise<string> {
  return asUser(userId, async (_db, client) => {
    const r = await client.query<{ id: string }>("select app.create_workspace($1, $2) as id", [slug, name]);
    return r.rows[0]!.id;
  });
}

export { inWorkspace };

/** Every app table with a workspace_id column. */
export async function workspaceTables(c: Client): Promise<string[]> {
  const r = await c.query<{ table_name: string }>(
    `select c.table_name from information_schema.columns c
       join information_schema.tables t using (table_schema, table_name)
      where c.table_schema = 'app' and c.column_name = 'workspace_id' and t.table_type = 'BASE TABLE'
      order by 1`,
  );
  return r.rows.map((row) => row.table_name);
}

/** Add a membership directly, as the superuser (an accepted invitation in real use). */
export async function addMember(
  userId: string,
  workspaceId: string,
  role: string,
  clientId: string | null = null,
): Promise<void> {
  const c = await admin();
  try {
    await c.query(
      "insert into app.memberships (user_id, workspace_id, role, client_id) values ($1, $2, $3, $4)",
      [userId, workspaceId, role, clientId],
    );
  } finally {
    await c.end();
  }
}

/** Remove everything a test file made, as the superuser. Workspace slugs end in `-<tag>`. */
export async function cleanup(t: string): Promise<void> {
  const c = await admin();
  try {
    await c.query("begin");
    const hasApp = (await c.query<{ ok: boolean }>("select to_regclass('app.workspaces') is not null as ok")).rows[0]?.ok;
    if (hasApp) {
      const ws = `(select id from app.workspaces where slug like '%-${t}')`;
      // Delete child tables before parents: retry the tables a foreign key held back.
      let pending = (await workspaceTables(c)).filter((name) => name !== "workspaces");
      for (let pass = 0; pending.length && pass < 10; pass++) {
        const held: string[] = [];
        for (const table of pending) {
          await c.query("savepoint s");
          try {
            await c.query(`delete from app.${table} where workspace_id in ${ws}`);
            await c.query("release savepoint s");
          } catch {
            await c.query("rollback to savepoint s");
            held.push(table);
          }
        }
        pending = held;
      }
      await c.query(`delete from app.workspaces where slug like '%-${t}'`);
      await c.query(`delete from app.users where email like '%-${t}@k09.test'`);
    }
    const j = `ocd-jurisdiction/test:k09-${t}/government`;
    const bills = "(select id from core.bills where jurisdiction_id = $1)";
    await c.query(`delete from core.votes where bill_id in ${bills}`, [j]);
    await c.query(`delete from core.event_keys where bill_id in ${bills}`, [j]);
    await c.query("delete from core.bills where jurisdiction_id = $1", [j]);
    await c.query("delete from core.sessions where jurisdiction_id = $1", [j]);
    await c.query("delete from core.chambers where jurisdiction_id = $1", [j]);
    await c.query("delete from core.jurisdictions where id = $1", [j]);
    await c.query("commit");
  } finally {
    await c.end();
  }
}

/** A connected kestrel_web client, to share across "requests" like a pooled connection. */
export async function webClient(): Promise<Client> {
  const c = newClient(await resolveConnection("web"));
  await c.connect();
  return c;
}

/** The rules index lists the newest filings of every legislature, so two files that seed filings
 * push each other's off the page. A file that reads it holds this until its connection ends. */
export const RULES_INDEX_WAIT = 120_000;
export async function holdRulesIndex(c: Client): Promise<void> {
  await c.query("select pg_advisory_lock(hashtext('test: rules index'))");
}
