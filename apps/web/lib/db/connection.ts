// Where the web app's database connections come from (docs/decisions/0031-hyperdrive.md).
//
// On Workers, each role connects through its own Hyperdrive binding: HYPERDRIVE_WEB for
// kestrel_web and HYPERDRIVE_BILLING for kestrel_billing. Hyperdrive pools the connections in
// transaction mode, so the set_config(..., true) in asUser still ends with each transaction.
// Both configurations have query caching off: a cached read is keyed by its text and parameters,
// not by app.user_id, so with caching on one user could be served another user's rows.
//
// `next dev`, tests, and scripts have no bindings and read the URL from the environment.

type HyperdriveBinding = { connectionString: string };

export const BINDINGS = {
  web: { binding: "HYPERDRIVE_WEB", setting: "KESTREL_WEB_DATABASE_URL" },
  billing: { binding: "HYPERDRIVE_BILLING", setting: "KESTREL_BILLING_DATABASE_URL" },
} as const;

export type Role = keyof typeof BINDINGS;

/** The Hyperdrive binding's connection string on Workers, otherwise the URL setting. */
export async function resolveConnection(role: Role): Promise<string> {
  const { binding, setting } = BINDINGS[role];
  try {
    const { getCloudflareContext } = await import("@opennextjs/cloudflare");
    const env = (await getCloudflareContext({ async: true })).env as unknown as Record<
      string,
      unknown
    >;
    const hd = env?.[binding] as HyperdriveBinding | undefined;
    if (hd?.connectionString) return hd.connectionString;
  } catch {
    // Not on Workers.
  }
  const url = process.env[setting];
  if (!url) throw new Error(`${setting} is not set (see .env.example)`);
  return url;
}
