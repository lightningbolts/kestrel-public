// The browser tests' servers share one cache folder and read different databases (K-964): a scope
// keeps their shared entries apart, and without one, as in production, a key is what it always was.
import { afterEach, expect, it, vi } from "vitest";
import { sharedKey } from "@/lib/cache";

afterEach(() => vi.unstubAllEnvs());

it("keeps a scoped server's shared entries apart, and changes no key without a scope", () => {
  vi.stubEnv("KESTREL_CACHE_SCOPE", undefined);
  const plain = sharedKey(["bill-id", "wa", null]);
  expect(plain).toBe(JSON.stringify(["shared", "bill-id", "wa", ""]));
  vi.stubEnv("KESTREL_CACHE_SCOPE", "a");
  const a = sharedKey(["bill-id", "wa", null]);
  vi.stubEnv("KESTREL_CACHE_SCOPE", "b");
  expect(new Set([plain, a, sharedKey(["bill-id", "wa", null])]).size).toBe(3);
});
