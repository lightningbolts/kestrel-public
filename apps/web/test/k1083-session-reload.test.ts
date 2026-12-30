// K-1083 (decision 0941): a page drawn signed out while the browser still holds a session asks once
// more; and a read a page can do without never holds it back.
import { expect, it, vi } from "vitest";
import { SESSION_RELOAD_KEY, SESSION_RELOAD_SCRIPT } from "@/lib/sessionReload";
import { within } from "@/lib/within";

function run(cookie: string, store = new Map<string, string>()) {
  const reload = vi.fn();
  const sessionStorage = { getItem: (k: string) => store.get(k) ?? null, setItem: (k: string, v: string) => void store.set(k, v) };
  new Function("document", "sessionStorage", "location", SESSION_RELOAD_SCRIPT)({ cookie, documentElement: { style: {} } }, sessionStorage, { reload });
  return { reload, store };
}

it.each(["sb-ref-auth-token=x", "a=b; sb-ref-auth-token.0=x; sb-ref-auth-token.1=y"])("asks once more with a session cookie: %s", (cookie) => {
  const first = run(cookie);
  expect(first.reload).toHaveBeenCalledOnce();
  // Never a loop: the page that comes back signed out again stays.
  expect(run(cookie, first.store).reload).not.toHaveBeenCalled();
  first.store.set(SESSION_RELOAD_KEY, String(Date.now() - 61_000));
  expect(run(cookie, first.store).reload).toHaveBeenCalledOnce();
});

it.each(["", "theme=dark", "sb-ref-auth-token=", "sb-ref-auth-token-code-verifier=x"])("leaves a signed-out reader's page alone: %s", (cookie) => {
  expect(run(cookie).reload).not.toHaveBeenCalled();
});

it("waits only so long for a read a page can do without", async () => {
  vi.useFakeTimers();
  const slow = within(new Promise(() => undefined), 1_000);
  await vi.advanceTimersByTimeAsync(1_000);
  expect(await slow).toBeNull();
  expect(await within(Promise.resolve(3), 1_000)).toBe(3);
  expect(await within(Promise.reject(new Error("down")), 1_000)).toBeNull();
  expect(vi.getTimerCount()).toBe(0);
  vi.useRealTimers();
});
