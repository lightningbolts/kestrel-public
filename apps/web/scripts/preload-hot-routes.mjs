// Makes the Worker load its busiest public pages at startup instead of inside a visitor's first
// request (K-937, decision 0838). Run after `opennextjs-cloudflare build` and before deploy.
//
// OpenNext's route preloader (`routePreloadingBehavior: "onStart"` in open-next.config.ts) calls
// Next's `unstable_preloadEntries`, which loads EVERY route: about 1.1 s of CPU, past Workers'
// 1 s startup limit. This rewrites that one loop to load only HOT_PAGES. The rewrite throws when
// the loop is not found, so a Next or OpenNext upgrade that changes it fails the build instead of
// quietly dropping the warm-up.
import { readFileSync, writeFileSync } from "node:fs";
import { fileURLToPath } from "node:url";

/** Entries of .next/server/app-paths-manifest.json: the pages a new Worker copy is most likely to serve first. */
export const HOT_PAGES = [
  "/(public)/(home)/page",
  "/(public)/bills/(index)/page",
  "/(public)/bills/[state]/[session]/[id]/page",
];

const MARK = "Object.keys(appPathsManifest||{}).filter((p)=>";
const LOOP = "for(let page of Object.keys(appPathsManifest||{}))";

/** The handler's source with the app-page preload loop limited to `pages`. */
export function limitPreload(source, pages = HOT_PAGES) {
  if (source.includes(MARK)) return source; // already limited: running the script twice is safe
  const first = source.indexOf(LOOP);
  if (first < 0) throw new Error("preload loop not found in handler.mjs; update scripts/preload-hot-routes.mjs");
  if (source.indexOf(LOOP, first + 1) >= 0) throw new Error("preload loop found twice in handler.mjs");
  const only = `for(let page of Object.keys(appPathsManifest||{}).filter((p)=>${JSON.stringify(pages)}.includes(p)))`;
  return source.replace(LOOP, () => only);
}

if (process.argv[1] === fileURLToPath(import.meta.url)) {
  const file = process.argv[2] ?? ".open-next/server-functions/default/apps/web/handler.mjs";
  writeFileSync(file, limitPreload(readFileSync(file, "utf8")));
  console.log(`preload limited to ${HOT_PAGES.length} pages in ${file}`);
}
