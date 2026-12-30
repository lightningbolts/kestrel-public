// The K-435 hook harness, with effects kept for the test to run (K-932): focus moves in effects.
// As in React, an effect is kept only when its dependencies changed since it was last kept and run.
import { harness, mockReact as base, text } from "./k435-hooks";

export { elements, harness, render } from "./k435-hooks";
export const words = text;
export const effects: (() => void)[] = [];

export function mockReact<R extends Record<string, unknown>>(real: R): R {
  const mocked = base(real) as Record<string, unknown>;
  const keep = (name: string) => (fn: () => unknown, deps?: unknown[]) => {
    if (!harness.on) return (real[name] as (f: unknown, d?: unknown[]) => void)(fn, deps);
    const i = harness.at++;
    const slot = (harness.slots[i] ??= { value: undefined });
    effects.push(() => {
      const last = slot.value as unknown[] | undefined;
      if (last && deps && deps.every((d, n) => Object.is(d, last[n]))) return;
      slot.value = deps;
      fn();
    });
  };
  return { ...mocked, useEffect: keep("useEffect"), useLayoutEffect: keep("useLayoutEffect") } as unknown as R;
}
