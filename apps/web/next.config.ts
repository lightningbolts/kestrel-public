import { fileURLToPath } from "node:url";
import type { NextConfig } from "next";

// @cloudflare/workers-oauth-provider imports the Workers runtime module "cloudflare:workers", which
// webpack cannot read. It needs only a class to compare handlers against (lib/mcp/workers-stub.ts).
const WORKERS_STUB = fileURLToPath(new URL("./lib/mcp/workers-stub.ts", import.meta.url));

const nextConfig: NextConfig = {
  // Keep recently visited dynamic routes warm in the client router cache so switching back and
  // forth between pages preserves scroll and state without re-fetching unless the user reloads.
  experimental: {
    staleTimes: {
      dynamic: 60,
      static: 300,
    },
  },
  // pg is loaded at run time on the server, not bundled.
  serverExternalPackages: ["pg"],
  // The monorepo root, so Next does not guess it from lockfiles outside the repo.
  outputFileTracingRoot: fileURLToPath(new URL("../..", import.meta.url)),
  webpack(config, { isServer, nextRuntime, webpack }) {
    config.plugins.push(
      new webpack.NormalModuleReplacementPlugin(/^cloudflare:workers$/, (resource: { request: string }) => {
        resource.request = WORKERS_STUB;
      }),
    );
    // Browser-only libraries that client components load inside an effect or event handler
    // (map, PDF viewer). Webpack still builds them into the server bundle for the client component's
    // server-rendered code, which uploads megabytes to the Worker that never run there (K-950).
    if (isServer) {
      config.resolve = config.resolve ?? {};
      config.resolve.alias = {
        ...(config.resolve.alias ?? {}),
        "maplibre-gl$": false,
        "pmtiles$": false,
        "pdfjs-dist$": false,
        // Sign-in's browser client, called only from its buttons (K-970).
        "@/lib/supabaseBrowser$": false,
      } as typeof config.resolve.alias;
      // Share a module between routes when the shared group is at least this big. Webpack's own
      // default is 20,000 bytes, which copied about 2 MB of smaller modules into every route that
      // uses them (K-970). The Worker holds every route, so each copy is uploaded.
      const split = config.optimization?.splitChunks;
      if (nextRuntime === "nodejs" && split && typeof split === "object") {
        split.minSize = 2_000;
        split.maxInitialRequests = Infinity;
        split.maxAsyncRequests = Infinity;
      }
    }
    return config;
  },
};

export default nextConfig;
