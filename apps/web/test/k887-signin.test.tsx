// K-887 (decision 0788): /sign-in and /sign-up redirect a signed-in reader, the saved-chat list
// shows "Your session ended" rather than an empty list, and the avatar falls back to the session
// email's initial when the profile is unavailable.
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
import { AvatarMenu } from "@/components/AvatarMenu";
import { ChatsList } from "@/components/assistant/ChatsList";

const { signedInDestination, signedInWithoutAccount } = vi.hoisted(() => ({
  signedInDestination: vi.fn(async (): Promise<string | null> => null),
  signedInWithoutAccount: vi.fn(async (): Promise<boolean> => false),
}));
vi.mock("@/lib/auth", () => ({ signedInDestination, signedInWithoutAccount }));

import SignInPage from "@/app/sign-in/page";
import SignUpPage from "@/app/sign-up/page";

/** What a page did: its markup, or the redirect Next.js threw. */
async function outcome(page: Promise<unknown>): Promise<{ html?: string; location?: string }> {
  try {
    return { html: renderToStaticMarkup((await page) as React.ReactElement) };
  } catch (error) {
    const digest = String((error as { digest?: unknown }).digest ?? "");
    const redirect = /^NEXT_REDIRECT;[a-z]+;(.*);(\d{3});/.exec(digest);
    if (redirect) return { location: redirect[1] };
    throw error;
  }
}

const params = (redirect_url?: string) => Promise.resolve(redirect_url === undefined ? {} : { redirect_url });

describe("sign-in and sign-up redirect a signed-in reader", () => {
  it("signs a valid session in to the safe return path", async () => {
    signedInDestination.mockResolvedValue("/bills/wa");
    const { location } = await outcome(SignInPage({ searchParams: params("/bills/wa") }));
    expect(location).toBe("/bills/wa");
  });

  it("shows the form when signed out", async () => {
    signedInDestination.mockResolvedValue(null);
    signedInWithoutAccount.mockResolvedValue(false);
    const { html } = await outcome(SignInPage({ searchParams: params("/bills") }));
    expect(html).toContain("Sign in to Kestrel");
    expect(html).not.toContain("could not find your Kestrel account");
  });

  it("shows a terminal recovery state when the session cannot resolve an account", async () => {
    signedInDestination.mockResolvedValue(null);
    signedInWithoutAccount.mockResolvedValue(true);
    const { html } = await outcome(SignInPage({ searchParams: params("/w") }));
    expect(html).toContain("We could not find your Kestrel account");
  });

  it("signs a valid session in from sign-up too", async () => {
    signedInDestination.mockResolvedValue("/w");
    const { location } = await outcome(SignUpPage({ searchParams: params() }));
    expect(location).toBe("/w");
  });
});

describe("the saved-chat list shows the session state", () => {
  function list() {
    return renderToStaticMarkup(
      <ChatsList
        state={{ status: "session", threads: [], next: null, nearCap: false }}
        signInHref="/sign-in?redirect_url=%2Fbills"
        onNew={() => undefined}
        onChoose={() => undefined}
        onMore={() => undefined}
        onRetry={() => undefined}
        onRename={async () => true}
        onDelete={async () => true}
        onDeleteAll={async () => true}
      />,
    );
  }

  it("says the session ended, with a Sign in link and a Retry, never 'No chats'", () => {
    const html = list();
    expect(html).toContain("Your session ended.");
    expect(html).toContain("Sign in again");
    expect(html).toContain('href="/sign-in?redirect_url=%2Fbills"');
    expect(html).toContain("Try again");
    expect(html).not.toContain("No saved chats yet.");
  });
});

describe("the avatar shows an initial from the resolved identity", () => {
  it("shows the email's initial when only an email is known", () => {
    const html = renderToStaticMarkup(<AvatarMenu email="ada@kestrel.test" />);
    expect(html).toContain(">AD</span>");
  });

  it("prefers the name's initial over the email", () => {
    const html = renderToStaticMarkup(<AvatarMenu name="Ada Lovelace" email="ada@kestrel.test" />);
    expect(html).toContain(">AL</span>");
  });
});
