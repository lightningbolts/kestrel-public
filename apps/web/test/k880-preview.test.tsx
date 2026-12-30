import { readFileSync } from "node:fs";
import { renderToStaticMarkup as render } from "react-dom/server";
import { expect, it, vi } from "vitest";
import Assistant from "@/app/assistant/page";
import Organizations from "@/app/(public)/for-organizations/page";
import SignUp from "@/app/sign-up/page";
import SignIn from "@/app/sign-in/page";
import { chatTitle } from "@/lib/assistant/client/history";

vi.mock("@/lib/auth", () => ({
  currentUserId: async () => null,
  signedInDestination: async () => null,
  signedInWithoutAccount: async () => false,
}));

it("keeps the modal inside the viewport with one composer ring", () => {
  const css = readFileSync("app/styles/controls.css", "utf8");
  expect(css).toMatch(/\.ask-drawer \{[^}]*max-width: min\([^;}]*calc\(100vw - 24px\)/);
  expect(css).toMatch(/\.ask-composer:focus-within \{[^}]*var\(--ring\)/);
  expect(css).toMatch(/\.ask-composer textarea:focus-visible \{[^}]*outline-color: transparent;[^}]*box-shadow: none/);
  expect(chatTitle("who sponsored it?", "HB 1000")).toBe("Who sponsored HB 1000?");
});

it("previews cited questions without a session", async () => {
  const html = render(await Assistant());
  for (const phrase of ["roll calls", "statutes", "citations", "Sign in", "Create an account", "API key"]) expect(html).toContain(phrase);
  expect(html.match(/<summary/g)).toHaveLength(4);
});

it("offers both providers and email, with recovery on sign-in", async () => {
  vi.stubEnv("CLICK_SUPABASE_URL", "https://auth.test");
  vi.stubEnv("CLICK_SUPABASE_PUBLISHABLE_KEY", "test");
  try {
    const args = { searchParams: Promise.resolve({ redirect_url: "/w?plan=team" }) };
    const html = render(await SignUp(args));
    for (const method of ["Google", "Apple", "email"]) expect(html).toContain("Sign up with " + method);
    expect(render(await SignIn(args))).toContain('href="https://joinclick.co/forgot-password">Forgot password?');
  } finally { vi.unstubAllEnvs(); }
});

it("shows the workflow, plan matrix and buyer contact", () => {
  const html = render(Organizations());
  for (const phrase of ["/sign-up?redirect_url=/w", "Set up a workspace", "#plans", "<table", "Kestrel MCP", "Frequently asked questions", "mailto:hello@kestrel.joinclick.co"]) expect(html).toContain(phrase);
  expect(html).not.toContain("bot@");
});
