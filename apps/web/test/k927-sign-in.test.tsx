// K-927: the sign-in card's exact words, and a header with no bell and no avatar on /sign-in and
// /sign-up.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { renderToStaticMarkup } from "react-dom/server";
import { beforeAll, describe, expect, it, vi } from "vitest";

let path = "/bills";
vi.mock("next/navigation", () => ({ usePathname: () => path }));

import { AccountPage } from "@/components/AccountPage";
import { NotOnAccountPages } from "@/components/NotOnAccountPages";

const WEB = join(__dirname, "..");
const text = (html: string) => html.replace(/<[^>]+>/g, "").replace(/&#x27;/g, "'");

beforeAll(() => {
  vi.stubEnv("CLICK_SUPABASE_URL", "https://auth.example.test");
  vi.stubEnv("CLICK_SUPABASE_PUBLISHABLE_KEY", "test-key");
});

describe("the sign-in card (K-927)", () => {
  it("says the owner's words exactly, and no more about Click or sessions", () => {
    const html = renderToStaticMarkup(<AccountPage heading="Sign in to Kestrel" query={{}} />);
    const words = text(html);
    expect(words).toContain("Use your Click account to sign in with Google, Apple, or email and password.");
    expect(html).toContain(">Continue with Google</button>");
    expect(html).toContain(">Continue with Apple</button>");
    expect(words).toContain("No account? Google and Apple create one on first use, or sign up with email and return here.");
    expect(html).toMatch(/or <a href="[^"]+"[^>]*>sign up with email<\/a> and return here\./);
    expect(words).not.toContain("Why it says Click");
    expect(words).not.toContain("You stay signed in");
  });

  it("gives the recovery state its own Sign out, since its header has no avatar menu", () => {
    const html = renderToStaticMarkup(<AccountPage heading="Sign in to Kestrel" query={{}} recovery />);
    expect(html).toMatch(/<form action="\/auth\/sign-out" method="post"><button class="btn" type="submit">Sign out<\/button><\/form>/);
  });
});

describe("the header on the account pages (K-927)", () => {
  const draw = () => renderToStaticMarkup(<NotOnAccountPages instead={<i>plain</i>}><b>bell</b></NotOnAccountPages>);

  it("swaps out the signed-in controls on /sign-in and /sign-up only", () => {
    for (const p of ["/sign-in", "/sign-up"]) {
      path = p;
      expect(draw()).toBe("<i>plain</i>");
    }
    path = "/bills";
    expect(draw()).toBe("<b>bell</b>");
  });

  it("wraps the bell's count and the avatar menu in the public header", () => {
    const layout = readFileSync(join(WEB, "app/(public)/layout.tsx"), "utf8");
    expect(layout).toMatch(/<NotOnAccountPages instead=\{<HeaderCapsule user=[^>]*\/>\}>\s*<HeaderCapsule unread=/);
    expect(layout).toMatch(/<NotOnAccountPages>\s*<AvatarMenu /);
  });
});
