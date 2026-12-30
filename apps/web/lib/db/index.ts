// The one database entry point for the web app (AGENTS.md rules 15 and 16).
//
// Every query runs inside a transaction that first sets app.user_id with
// set_config('app.user_id', ..., true). The `true` makes the setting local to the transaction,
// so a pooled connection (Hyperdrive) never carries one user's id into the next request.
// Row-level security reads that id. App code also filters by workspace_id through `inWorkspace`,
// so a missing filter and a missing policy would both have to fail before a row leaks.
import { and, eq, sql, type SQL } from "drizzle-orm";
import { drizzle, type NodePgDatabase } from "drizzle-orm/node-postgres";
import type { PgColumn } from "drizzle-orm/pg-core";
import { auditLog, memberships, workspaces, type Plan, type Role } from "@kestrel/schema/app";
import { Client, escapeLiteral, types as pgTypes, type ClientBase } from "pg";
import { resolveConnection } from "./connection";

export type Db = NodePgDatabase<Record<string, never>>;

/**
 * The default ceiling on each statement of a web transaction (decisions 0500 and 0773): 5 s, so
 * brief background I/O spikes slow down gracefully instead of returning HTTP 500s.
 * search.ts (3 s), textSearch.ts (5 s), and the national district layer reads (10 s, decision
 * 0655) and the followed legislators' reads (10 s, decision 0929) set their own local ceilings.
 */
export const STATEMENT_TIMEOUT = "5s";


const DATE_OID = 1082;

/**
 * A new, unconnected client. Legislative dates (`date`) stay strings such as "2027-01-30":
 * turning them into a JS Date would shift them by the server's time zone (AGENTS.md rule 7).
 */
export function newClient(connection: string, options: { pipeline?: boolean } = {}): Client {
  const client = new Client({
    connectionString: connection,
    pipeline: options.pipeline ?? false,
    types: {
      getTypeParser: ((oid: number, format?: "text" | "binary") =>
        oid === DATE_OID
          ? (v: string) => v
          : pgTypes.getTypeParser(oid, format as "text")) as typeof pgTypes.getTypeParser,
    },
  });
  // A lost connection fails its pending queries on its own; the event would otherwise go
  // unheard and be thrown. Once endClient starts closing, Cloudflare's socket reports "This
  // socket has been closed", which pg passes on because it has no ECONNRESET code: expected.
  client.on("error", (error) => {
    if (!closing.has(client)) console.error("database connection lost", error);
  });
  return client;
}

const closing = new WeakSet<Client>();

/** Close a client from newClient, taking the socket's own close error quietly. */
export async function endClient(client: Client): Promise<void> {
  closing.add(client);
  await client.end();
}

/** A fresh kestrel_web connection. On Workers, Hyperdrive pools behind it. */
async function connect(pipeline = false): Promise<Client> {
  const client = newClient(await resolveConnection("web"), { pipeline });
  await client.connect();
  return client;
}

/** A new connected kestrel_web client the caller closes with endClient (see publicConnection in lib/cache). */
export const openClient = (pipeline = false): Promise<Client> => connect(pipeline);

export type TxOptions = {
  /** Run on this connection instead of a new one (tests use this to share one connection). */
  client?: ClientBase;
  readOnly?: boolean;
  /**
   * Send queries issued together (`Promise.all`) without waiting for each answer (decision 0824).
   * pg otherwise queues them, one round trip each. Postgres still runs them one at a time, in the
   * order issued. Never issue a savepoint (`optional()`) beside other queries. Ignored with `client`.
   */
  pipeline?: boolean;
  /**
   * With `readOnly`: every statement reads the database as it was at the first one (repeatable read),
   * for a page put together from several statements while a job may commit between them (K-978).
   */
  snapshot?: boolean;
};

/**
 * Run `fn` in one transaction as `userId` (null for a signed-out reader). The id is set with
 * set_config(..., true), so it ends with the transaction, on commit and on rollback alike.
 */
export async function asUser<T>(
  userId: string | null,
  fn: (db: Db, client: ClientBase) => Promise<T>,
  options: TxOptions = {},
): Promise<T> {
  const client = options.client ?? (await connect(options.pipeline));
  try {
    // One round trip for both statements (decision 0037): a parameter would need the extended
    // protocol, which takes one statement, so the id goes in as an escaped literal instead.
    // Every statement of the transaction also gets a ceiling (decision 0500): a slow read fails
    // as the page's error instead of holding a pooled connection for minutes. Like the id, the
    // setting is local and ends with the transaction; a read that needs longer sets its own.
    const id = escapeLiteral(userId ?? "");
    const begin = !options.readOnly ? "begin" : options.snapshot ? "begin isolation level repeatable read read only" : "begin read only";
    await client.query(
      `${begin}; ` +
        `select set_config('app.user_id', ${id}, true), set_config('statement_timeout', '${STATEMENT_TIMEOUT}', true)`,
    );
    const result = await fn(drizzle({ client: client as Client }) as Db, client);
    await client.query("commit");
    return result;
  } catch (error) {
    await client.query("rollback").catch(() => undefined);
    throw error;
  } finally {
    if (!options.client) await endClient(client as Client);
  }
}

/**
 * Run one read a page can do without, inside its own savepoint (K-720, decision 0699). A failed
 * statement aborts the whole transaction in Postgres, so a bare `.catch` on one read would make
 * every later read of the page fail too. On failure this rolls back to the savepoint, logs the
 * read's name, and returns `fallback`; the transaction stays usable.
 */
export async function optional<T>(
  client: ClientBase,
  name: string,
  read: () => Promise<T>,
  fallback: T,
): Promise<T> {
  await client.query("savepoint optional_read");
  try {
    const value = await read();
    await client.query("release savepoint optional_read");
    return value;
  } catch (error) {
    await client.query("rollback to savepoint optional_read").catch(() => undefined);
    console.error(`optional read failed: ${name}`, error);
    return fallback;
  }
}

/** Public reads of core, ingest, and ml, with no user. */
export async function readPublic<Row extends object>(
  text: string,
  params: unknown[] = [],
  options: TxOptions = {},
): Promise<Row[]> {
  return asUser(null, async (_db, client) => (await client.query<Row>(text, params)).rows, {
    ...options,
    readOnly: true,
  });
}

/**
 * The app.users id for a Click account, or null for an account not seen before or a deleted user.
 * Each signed-in request checks the account without a row lock (K-191). Only currentUserId
 * memoizes the result, for this request. signIn handles new and deleted accounts.
 */
export async function userFor(authUserId: string, options: TxOptions = {}): Promise<string | null> {
  return asUser(
    null,
    async (_db, client) => {
      const { rows } = await client.query<{ id: string | null }>("select app.user_for($1) as id", [authUserId]);
      return rows[0]?.id ?? null;
    },
    { ...options, readOnly: true },
  );
}

/**
 * Map a Click account to an app.users id. With an email, creates or updates the user; with none,
 * only looks the user up and returns null for someone not seen before.
 */
export async function signIn(
  authUserId: string,
  profile: { email: string; name: string | null } | null,
  options: TxOptions = {},
): Promise<string | null> {
  return asUser(
    null,
    async (_db, client) => {
      const { rows } = await client.query<{ id: string | null }>(
        "select app.sign_in($1, $2, $3) as id",
        [authUserId, profile?.email ?? null, profile?.name ?? null],
      );
      return rows[0]?.id ?? null;
    },
    options,
  );
}

export class NotFound extends Error {
  constructor(what = "not found") {
    super(what);
  }
}

export type Workspace = {
  id: string;
  slug: string;
  name: string;
  plan: Plan;
  role: Role;
  /** The client a guest is limited to; null for everyone else. */
  clientId: string | null;
  userId: string;
  canEdit: boolean;
  canManage: boolean;
};

type Scoped = { workspaceId: PgColumn };

export type WorkspaceTx = {
  db: Db;
  client: ClientBase;
  ws: Workspace;
  /** `workspace_id = <this workspace>` and any further conditions, for a WHERE clause. */
  where: (table: Scoped, ...conds: (SQL | undefined)[]) => SQL;
  /** Append one row to app.audit_log for this workspace. */
  audit: (entry: {
    action: string;
    targetType: string;
    targetId: string;
    before?: unknown;
    after?: unknown;
  }) => Promise<void>;
};

/**
 * The WorkspaceTx for the workspace with this slug, on a transaction asUser already opened as
 * `userId`. Throws NotFound when the user has no membership there: an outsider cannot tell a
 * private workspace from a missing one. inWorkspace uses it, and so does the first Track or
 * Follow (lib/data/personal.ts), which makes the workspace earlier in the same transaction.
 */
export async function bindWorkspace(db: Db, client: ClientBase, userId: string, slug: string): Promise<WorkspaceTx> {
  const [row] = await db
    .select({
      id: workspaces.id,
      slug: workspaces.slug,
      name: workspaces.name,
      plan: workspaces.plan,
      role: memberships.role,
      clientId: memberships.clientId,
    })
    .from(workspaces)
    .innerJoin(memberships, and(eq(memberships.workspaceId, workspaces.id), eq(memberships.userId, userId)))
    .where(and(eq(workspaces.slug, slug), sql`${workspaces.deletedAt} is null`));
  if (!row) throw new NotFound("workspace");
  const ws: Workspace = {
    ...row,
    userId,
    canEdit: ["owner", "admin", "editor"].includes(row.role),
    canManage: ["owner", "admin"].includes(row.role),
  };
  return {
    db,
    client,
    ws,
    where: (table, ...conds) => and(eq(table.workspaceId, ws.id), ...conds) as SQL,
    audit: async (entry) => {
      await db.insert(auditLog).values({
        workspaceId: ws.id,
        actorId: userId,
        action: entry.action,
        targetType: entry.targetType,
        targetId: entry.targetId,
        before: entry.before ?? null,
        after: entry.after ?? null,
      });
    },
  };
}

/**
 * Run `fn` as `userId` inside the workspace with this slug. Throws NotFound when the user has
 * no membership there.
 */
export async function inWorkspace<T>(
  userId: string,
  slug: string,
  fn: (tx: WorkspaceTx) => Promise<T>,
  options: TxOptions = {},
): Promise<T> {
  return asUser(userId, async (db, client) => fn(await bindWorkspace(db, client, userId, slug)), options);
}
