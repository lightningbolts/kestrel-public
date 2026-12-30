// Build adapter for Cloudflare Workers (spec section 3, Hosting).
// The Next.js data cache lives in Cloudflare's own cache, which charges nothing for a write
// (lib/pageCache.ts, decision 0944). Never put it back in R2: that cost $81 in one month.
// Only lib/cache.ts writes to it (decision 0035).
// Tag revalidation times live in D1 (binding NEXT_TAG_CACHE_D1), so a purge from
// app/api/cache/purge reaches every colo at once (decision 0036). Deploy creates its table.
import { defineCloudflareConfig } from "@opennextjs/cloudflare";
import d1NextTagCache from "@opennextjs/cloudflare/overrides/tag-cache/d1-next-tag-cache";
import pageCache from "./lib/pageCache";

const base = defineCloudflareConfig({
  incrementalCache: pageCache,
  tagCache: d1NextTagCache,
});

// Load the busiest pages at startup (K-937, decision 0838). "onStart" alone loads every route, past
// Workers' 1 s startup limit, so only the package scripts ask for it: they run
// scripts/preload-hot-routes.mjs next. A plain `opennextjs-cloudflare build` (Cloudflare's own
// build of each branch) preloads nothing and still deploys.
const preload = process.env.KESTREL_PRELOAD === "hot" ? ("onStart" as const) : ("none" as const);
const config = { ...base, default: { ...base.default, routePreloadingBehavior: preload } };

export default config;
