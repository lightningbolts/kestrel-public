// Fails when a route's first-load chunks contain QuickJS (K-742, decision 0713). The sandbox is
// loaded only from the future assistant drawer, never in a page's first load. Run after a build;
// with no `.next` directory there is nothing to check and the script exits 0.
import { existsSync, readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const root = join(dirname(fileURLToPath(import.meta.url)), "..");
const manifestPath = join(root, ".next", "app-build-manifest.json");
if (!existsSync(manifestPath)) {
  console.log("check-first-load-js: no .next build, skipped");
  process.exit(0);
}

const manifest = JSON.parse(readFileSync(manifestPath, "utf8"));
const offenders = [];
for (const [route, chunks] of Object.entries(manifest.pages ?? {})) {
  for (const chunk of chunks) {
    const path = join(root, ".next", chunk);
    if (existsSync(path) && /quickjs/i.test(readFileSync(path, "utf8"))) offenders.push(route);
  }
}

if (offenders.length > 0) {
  console.error(`check-first-load-js: quickjs is in the first load of ${[...new Set(offenders)].join(", ")}`);
  process.exit(1);
}
console.log("check-first-load-js: no quickjs in any route's first load");
