import { fileURLToPath } from "node:url";
import { defineConfig } from "vitest/config";

export default defineConfig({
  esbuild: { jsx: "automatic" },
  resolve: {
    alias: {
      "@": fileURLToPath(new URL(".", import.meta.url)),
      // The Workers runtime module the OAuth provider imports (next.config.ts says why).
      "cloudflare:workers": fileURLToPath(new URL("./lib/mcp/workers-stub.ts", import.meta.url)),
      // The build's output, which worker.ts imports (K-934).
      "./.open-next/worker.js": fileURLToPath(new URL("./test/open-next-stub.ts", import.meta.url)),
      // worker.ts also loads the built Next server at startup (K-937).
      "./.open-next/server-functions/default/handler.mjs": fileURLToPath(new URL("./test/open-next-stub.ts", import.meta.url)),
    },
  },
  test: {
    environment: "node",
    // CI shares a busy host, where page tests have run past Vitest's 5 s with nothing wrong (K-1036).
    // A time limit is not an assertion; a run outside CI keeps the default.
    testTimeout: process.env.CI ? 15_000 : 5_000,
    // Run the OAuth provider through Vite, so the cloudflare:workers alias above applies to it.
    server: { deps: { inline: ["@cloudflare/workers-oauth-provider"] } },
    // First, so it is undone last: one folder for what the browser tests write (K-1054).
    // The dashboard tests' scratch database and job run (K-11); see the file.
    // K-972: the lobbying rollup run over base rows in its own scratch database; see the file.
    // Then the Washington rows several files share (K-43), made once and removed after every file.
    // Order matters: the dashboard copy must not contain them. Teardown runs in reverse.
    globalSetup: ["./test/tmp-setup.ts", "./test/dashboards-setup.ts", "./test/k175-coverage-setup.ts", "./test/k972-lobby-setup.ts", "./test/k978-state-setup.ts", "./test/k995-own-setup.ts", "./test/k996-state-setup.ts", "./test/k1005-state-setup.ts", "./test/k1006-state-setup.ts", "./test/k1021-state-setup.ts", "./test/k1022-state-setup.ts", "./test/k1060-state-setup.ts", "./test/k1061-state-setup.ts", "./test/k1099-state-setup.ts", "./test/shared-fixtures-setup.ts"],
    env: {
      // Local development database and role password: docs/decisions/0001-k01-local-database.md
      KESTREL_WEB_DATABASE_URL:
        process.env.KESTREL_WEB_DATABASE_URL ??
        `postgres://kestrel_web:kestrel_web@localhost:5432/${process.env.KESTREL_DB_NAME ?? "kestrel"}`,
      KESTREL_BILLING_DATABASE_URL:
        process.env.KESTREL_BILLING_DATABASE_URL ??
        `postgres://kestrel_billing:kestrel_billing@localhost:5432/${process.env.KESTREL_DB_NAME ?? "kestrel"}`,
    },
  },
});
