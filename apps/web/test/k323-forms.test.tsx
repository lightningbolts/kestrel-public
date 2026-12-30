// K-323 (decision 0396): the address form forgets a shared point when the address changes, keeps
// "Use my location" off while busy, and announces its errors; the sign-in form comes back after a
// request that throws. The components run as plain functions with small stand-ins for React's
// hooks, so each handler can be called and its state read; nothing renders and nothing is fetched.
import { isValidElement, type ReactElement, type ReactNode } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";

// One hook store per test: useState slots in call order, refs as plain objects.
const hooks = vi.hoisted(() => ({
  slots: [] as unknown[],
  at: 0,
  pending: false,
}));

vi.mock("react", async (orig) => {
  const real = await orig<typeof import("react")>();
  return {
    ...real,
    useState: (init: unknown) => {
      const i = hooks.at++;
      if (!(i in hooks.slots)) hooks.slots[i] = typeof init === "function" ? (init as () => unknown)() : init;
      const set = (v: unknown) => {
        hooks.slots[i] = typeof v === "function" ? (v as (p: unknown) => unknown)(hooks.slots[i]) : v;
      };
      return [hooks.slots[i], set];
    },
    useRef: (v: unknown) => ({ current: v }),
    useActionState: (fn: unknown, init: unknown) => [init, fn, hooks.pending],
  };
});

const supabase = vi.hoisted(() => ({ signInWithPassword: vi.fn(), signInWithOAuth: vi.fn() }));
vi.mock("@supabase/ssr", () => ({ createBrowserClient: () => ({ auth: supabase }) }));
vi.mock("@/lib/actions/finder", () => ({ findAction: async () => ({ error: null, askForLocation: false }) }));

import { AddressForm } from "@/components/AddressForm";
import { SignInForm } from "@/components/SignInForm";

/** Every element in a tree, depth first. */
function elements(node: ReactNode): ReactElement<Record<string, unknown>>[] {
  const out: ReactElement<Record<string, unknown>>[] = [];
  const walk = (n: ReactNode) => {
    if (Array.isArray(n)) return n.forEach(walk);
    if (!isValidElement(n)) return;
    const el = n as ReactElement<Record<string, unknown>>;
    out.push(el);
    walk(el.props.children as ReactNode);
  };
  walk(node);
  return out;
}

/** Run a component as a function with a fresh hook pass over the same store. */
function run<P>(component: (p: P) => ReactNode, props: P): ReactElement<Record<string, unknown>>[] {
  hooks.at = 0;
  return elements(component(props));
}

function text(el: ReactElement<Record<string, unknown>>): string {
  return elements(el.props.children as ReactNode)
    .map((e) => (typeof e.props.children === "string" ? e.props.children : ""))
    .concat(typeof el.props.children === "string" ? [el.props.children] : [])
    .join("");
}

beforeEach(() => {
  hooks.slots = [];
  hooks.at = 0;
  hooks.pending = false;
  supabase.signInWithPassword.mockReset();
  supabase.signInWithOAuth.mockReset();
});

describe("AddressForm", () => {
  it("clears the shared point when the address text changes or a suggestion is picked", () => {
    const tree = run(AddressForm, {});
    const form = tree.find((e) => e.type === "form")!;
    const hidden = (name: string) => tree.find((e) => e.type === "input" && e.props.name === name)!;
    const latRef = hidden("lat").props.ref as { current: { value: string } | null };
    const lonRef = hidden("lon").props.ref as { current: { value: string } | null };
    latRef.current = { value: "47.6" };
    lonRef.current = { value: "-122.3" };

    // Typing in another field leaves the point alone.
    (form.props.onInput as (e: unknown) => void)({ target: { name: "pick" } });
    expect(latRef.current.value).toBe("47.6");

    (form.props.onInput as (e: unknown) => void)({ target: { name: "address" } });
    expect(latRef.current.value).toBe("");
    expect(lonRef.current.value).toBe("");

    latRef.current.value = "47.6";
    lonRef.current.value = "-122.3";
    const submit = vi.fn();
    (form.props.ref as { current: unknown }).current = { requestSubmit: submit };
    const combo = tree.find((e) => typeof e.props.onPick === "function")!;
    (combo.props.onPick as () => void)();
    expect(latRef.current.value).toBe("");
    expect(lonRef.current.value).toBe("");
    expect(submit).toHaveBeenCalledOnce();
  });

  it("turns Use my location off while the lookup runs or the browser is locating", () => {
    const locate = (t: ReactElement<Record<string, unknown>>[]) => t.find((e) => e.type === "button" && text(e) === "Use my location")!;
    expect(locate(run(AddressForm, {})).props.disabled).toBe(false);
    hooks.pending = true;
    expect(locate(run(AddressForm, {})).props.disabled).toBe(true);
    hooks.pending = false;

    let done: ((p: unknown) => void) | null = null;
    vi.stubGlobal("navigator", { geolocation: { getCurrentPosition: (ok: (p: unknown) => void) => (done = ok) } });
    const before = run(AddressForm, {});
    // The refs the click's callback closes over, as React would have filled them.
    const lat = { value: "" };
    const submit = vi.fn();
    (before.find((e) => e.type === "input" && e.props.name === "lat")!.props.ref as { current: unknown }).current = lat;
    (before.find((e) => e.type === "input" && e.props.name === "lon")!.props.ref as { current: unknown }).current = { value: "" };
    (before.find((e) => e.type === "form")!.props.ref as { current: unknown }).current = { requestSubmit: submit };
    (locate(before).props.onClick as () => void)();
    expect(locate(run(AddressForm, {})).props.disabled).toBe(true);
    // The point arrives: the button comes back and the form submits it.
    done!({ coords: { latitude: 1, longitude: 2 } });
    expect(lat.value).toBe("1");
    expect(submit).toHaveBeenCalledOnce();
    expect(locate(run(AddressForm, {})).props.disabled).toBe(false);
    vi.unstubAllGlobals();
  });

  it("announces a location error", () => {
    vi.stubGlobal("navigator", {});
    (run(AddressForm, {}).find((e) => e.type === "button" && text(e) === "Use my location")!.props.onClick as () => void)();
    const error = run(AddressForm, {}).find((e) => e.type === "p" && e.props.className === "error")!;
    expect(error.props.role).toBe("alert");
    vi.unstubAllGlobals();
  });
});

describe("SignInForm", () => {
  const props = { url: "https://auth.test", publishableKey: "pk", next: "/w", clickSignUpUrl: "https://click.test" };
  const busyOf = () => hooks.slots[2];
  const submitButton = (t: ReactElement<Record<string, unknown>>[]) => t.find((e) => e.type === "button" && e.props.type === "submit")!;

  it("explains missing credentials inline", () => {
    const form = run(SignInForm, props).find((e) => e.type === "form")!;
    (form.props.onInvalid as (e: unknown) => void)({ preventDefault() {}, target: { validity: { valueMissing: true } } });
    expect(run(SignInForm, props).find(e => e.props.role === "alert")?.props.children).toBe("Enter your email and password.");
  });

  it("re-enables the button after a request that throws", async () => {
    supabase.signInWithPassword.mockRejectedValue(new TypeError("Failed to fetch"));
    const form = run(SignInForm, props).find((e) => e.type === "form")!;
    await (form.props.onSubmit as (e: unknown) => Promise<void>)({ preventDefault: () => {} });
    expect(busyOf()).toBeNull();
    const tree = run(SignInForm, props);
    expect(submitButton(tree).props.disabled).toBe(false);
    const error = tree.find((e) => e.type === "p" && e.props.className === "error")!;
    expect(error.props.role).toBe("alert");
    expect(error.props.children).toBe("Failed to fetch");
  });

  it("re-enables the provider buttons after a request that throws", async () => {
    vi.stubGlobal("document", { cookie: "" });
    vi.stubGlobal("window", { location: { protocol: "https:", origin: "https://kestrel.test" } });
    supabase.signInWithOAuth.mockRejectedValue(new Error("network down"));
    const google = run(SignInForm, props).find((e) => e.type === "button" && e.props.type === "button")!;
    await (google.props.onClick as () => Promise<void>)();
    expect(busyOf()).toBeNull();
    vi.unstubAllGlobals();
  });

  it("keeps the button off while a good sign-in navigates away", async () => {
    const assign = vi.fn();
    vi.stubGlobal("window", { location: { assign } });
    supabase.signInWithPassword.mockResolvedValue({ error: null });
    const form = run(SignInForm, props).find((e) => e.type === "form")!;
    await (form.props.onSubmit as (e: unknown) => Promise<void>)({ preventDefault: () => {} });
    expect(assign).toHaveBeenCalledWith("/w");
    expect(busyOf()).toBe("email");
    vi.unstubAllGlobals();
  });
});
