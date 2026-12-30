// lib/db/connection.ts: Hyperdrive on Workers, the URL setting elsewhere (decision 0031).
import { afterEach, describe, expect, it, vi } from "vitest";

const context = vi.hoisted(() => ({ env: undefined as Record<string, unknown> | undefined }));

vi.mock("@opennextjs/cloudflare", () => ({
  getCloudflareContext: async () => {
    if (!context.env) throw new Error("not on Workers");
    return { env: context.env };
  },
}));

import { resolveConnection } from "@/lib/db/connection";

afterEach(() => {
  context.env = undefined;
  vi.unstubAllEnvs();
});

describe("resolveConnection", () => {
  it("uses each role's own Hyperdrive binding on Workers", async () => {
    context.env = {
      HYPERDRIVE_WEB: { connectionString: "postgres://web@hyperdrive/db" },
      HYPERDRIVE_BILLING: { connectionString: "postgres://billing@hyperdrive/db" },
    };
    expect(await resolveConnection("web")).toBe("postgres://web@hyperdrive/db");
    expect(await resolveConnection("billing")).toBe("postgres://billing@hyperdrive/db");
  });

  it("never gives the billing role the web binding", async () => {
    context.env = { HYPERDRIVE_WEB: { connectionString: "postgres://web@hyperdrive/db" } };
    vi.stubEnv("KESTREL_BILLING_DATABASE_URL", "postgres://billing@local/db");
    expect(await resolveConnection("billing")).toBe("postgres://billing@local/db");
  });

  it("reads the URL setting off Workers", async () => {
    vi.stubEnv("KESTREL_WEB_DATABASE_URL", "postgres://web@local/db");
    expect(await resolveConnection("web")).toBe("postgres://web@local/db");
  });

  it("says which setting is missing", async () => {
    vi.stubEnv("KESTREL_WEB_DATABASE_URL", "");
    await expect(resolveConnection("web")).rejects.toThrow("KESTREL_WEB_DATABASE_URL is not set");
  });
});
