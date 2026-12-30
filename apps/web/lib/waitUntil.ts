/** Keep best-effort work alive after a Worker responds. Local callers wait for completion. */
export async function runInBackground(task: () => Promise<unknown>): Promise<void> {
  let ctx;
  try {
    const { getCloudflareContext } = await import("@opennextjs/cloudflare");
    ctx = (await getCloudflareContext({ async: true })).ctx;
  } catch {
    // No Worker request context in local development or tests.
  }
  const pending = task().catch(() => undefined);
  if (ctx?.waitUntil) ctx.waitUntil(pending);
  else await pending;
}
