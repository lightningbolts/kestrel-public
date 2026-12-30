// Work that may outlive the response (K-700): handed to the Worker's waitUntil, so a reader who
// closes the tab mid-answer still leaves the claim settled. Off Workers (`next dev`, tests) there is
// no waitUntil and the work simply runs; returns that promise so a caller can await it there.
export async function background(work: Promise<unknown>): Promise<boolean> {
  try {
    const { getCloudflareContext } = await import("@opennextjs/cloudflare");
    const { ctx } = await getCloudflareContext({ async: true });
    if (ctx?.waitUntil) {
      ctx.waitUntil(work.catch(() => undefined));
      return true;
    }
  } catch {
    // Not on Workers.
  }
  return false;
}
