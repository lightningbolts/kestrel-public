// A small hook harness for the K-435 component tests (decision 0493). The repo has no DOM library,
// and K-435 adds no dependency, so a test calls a client component as a function with React's
// hooks replaced by these: state persists between calls, so a test can render, run a handler the
// tree holds (a form action, a click), and render again to see what the reader would see. A form
// action runs inside `transition`, as React runs it; when it ends, every optimistic value goes back
// to its base, as useOptimistic does, so a refusal's rollback is visible on the next render.
// Only types from react: the react mock imports this file, so a value import would wait on itself.
import type { ReactElement, ReactNode } from "react";

function isValidElement(x: unknown): x is ReactElement {
  return typeof x === "object" && x !== null && "$$typeof" in x && "props" in x;
}

type Slot = { value: unknown; optimistic?: { value: unknown } };

export const harness = {
  on: false,
  slots: [] as Slot[],
  at: 0,
  /** What useContext returns, by context object; anything else gets its default. */
  contexts: new Map<unknown, unknown>(),
  /** Transitions started by useTransition's start, for `settle` to wait on. */
  running: [] as Promise<void>[],
  reset() {
    this.slots = [];
    this.at = 0;
    this.contexts.clear();
    this.running = [];
  },
};

/** Wait for every started transition, and the promise callbacks after them. */
export async function settle(): Promise<void> {
  while (harness.running.length) await harness.running.shift();
  for (let i = 0; i < 5; i++) await new Promise((r) => setTimeout(r, 0));
}

function slot(init: () => unknown): Slot {
  const i = harness.at++;
  if (!harness.slots[i]) harness.slots[i] = { value: init() };
  return harness.slots[i]!;
}

/** Run `fn` as a transition: optimistic values hold while it runs and go back to base after. */
export async function transition(fn: () => unknown): Promise<void> {
  try {
    await fn();
  } finally {
    for (const s of harness.slots) if (s) delete s.optimistic;
  }
}

/** Call a component as a function with the harness hooks; the result is its element tree. */
export function render<P>(component: (props: P) => ReactNode, props: P): ReactNode {
  harness.on = true;
  harness.at = 0;
  try {
    return component(props);
  } finally {
    harness.on = false;
  }
}

/** Every element in a tree, depth first, without rendering child components. */
export function elements(node: ReactNode): ReactElement<Record<string, unknown>>[] {
  if (Array.isArray(node)) return node.flatMap(elements);
  if (!isValidElement(node)) return [];
  const el = node as ReactElement<Record<string, unknown>>;
  return [el, ...elements(el.props.children as ReactNode)];
}

/** The text in a tree, as a reader would read it. */
export function text(node: ReactNode): string {
  if (typeof node === "string" || typeof node === "number") return String(node);
  if (Array.isArray(node)) return node.map(text).join("");
  if (!isValidElement(node)) return "";
  return text((node as ReactElement<{ children?: ReactNode }>).props.children);
}

/** React with its hooks swapped for the harness's while `harness.on`; use in vi.mock("react"). */
export function mockReact<R extends Record<string, unknown>>(real: R): R {
  const when =
    <F extends (...a: never[]) => unknown>(name: string, fake: F) =>
    (...args: Parameters<F>) =>
      harness.on ? fake(...args) : (real[name] as F)(...args);
  return {
    ...real,
    useState: when("useState", (init: unknown) => {
      const s = slot(() => (typeof init === "function" ? (init as () => unknown)() : init));
      return [s.value, (v: unknown) => (s.value = typeof v === "function" ? (v as (p: unknown) => unknown)(s.value) : v)];
    }),
    useOptimistic: when("useOptimistic", (base: unknown) => {
      const s = slot(() => base);
      s.value = base;
      return [s.optimistic ? s.optimistic.value : base, (v: unknown) => (s.optimistic = { value: v })];
    }),
    useTransition: when("useTransition", () => [false, (fn: () => unknown) => void harness.running.push(transition(fn))]),
    useRef: when("useRef", (init: unknown) => slot(() => ({ current: init })).value),
    useEffect: when("useEffect", () => undefined),
    useLayoutEffect: when("useLayoutEffect", () => undefined),
    useMemo: when("useMemo", (fn: () => unknown) => fn()),
    useCallback: when("useCallback", (fn: unknown) => fn),
    useId: when("useId", () => ":k435:"),
    useSyncExternalStore: when("useSyncExternalStore", (_s: unknown, client: () => unknown) => client()),
    useContext: when("useContext", (ctx: unknown) =>
      harness.contexts.has(ctx) ? harness.contexts.get(ctx) : (ctx as { _currentValue?: unknown })._currentValue,
    ),
  } as R;
}
