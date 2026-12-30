// Making a workspace. The "Create a workspace" form (lib/actions/workspace.ts) and the personal
// workspace that a first Track or Follow makes (lib/data/personal.ts, decision 0046) share this
// code, so both name, slug, and create a workspace the same way.
import type { ClientBase } from "pg";

/** A workspace's web address: letters, numbers, and dashes, 1 to 48 characters. */
export const SLUG = /^[a-z0-9](?:[a-z0-9-]{0,46}[a-z0-9])?$/;

/** "Alice & Co." becomes "alice-co". */
export function slugify(text: string): string {
  return text
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "-")
    .replace(/^-|-$/g, "");
}

/**
 * The address a name makes when the reader leaves the address empty: slugify, cut to 48 characters
 * at most, with no dash left at the end, so the address the form shows is one the server takes.
 */
export function slugFromName(name: string): string {
  return slugify(name).slice(0, 48).replace(/-+$/, "");
}

export class SlugTaken extends Error {
  constructor(readonly slug: string) {
    super(`The address ${slug} is taken. Try another.`);
  }
}

/**
 * app.create_workspace: the workspace and its owner membership, in the caller's transaction.
 * The plan is the column default (Free), because only Stripe webhooks write a plan (AGENTS.md
 * rule 20). A taken slug throws SlugTaken and leaves the transaction usable (a savepoint).
 */
export async function createWorkspace(client: ClientBase, slug: string, name: string): Promise<string> {
  await client.query("savepoint create_workspace");
  try {
    const { rows } = await client.query<{ id: string }>("select app.create_workspace($1, $2) as id", [slug, name]);
    await client.query("release savepoint create_workspace");
    return rows[0]!.id;
  } catch (error) {
    await client.query("rollback to savepoint create_workspace");
    if (error instanceof Error && /workspaces_slug_key/.test(error.message)) throw new SlugTaken(slug);
    throw error;
  }
}
