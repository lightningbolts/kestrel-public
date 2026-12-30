// K-601 (decision 0623), finding #21: the sign-in card says in one sentence whose account it uses,
// and the longer explanation is a quiet disclosure that works with scripts off. The page also sits
// in the public site's frame now, so it has the header and a way back.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { AccountPage } from "@/components/AccountPage";

const WEB = join(__dirname, "..");
const read = (path: string) => readFileSync(join(WEB, path), "utf8");
const text = (html: string) => html.replace(/<[^>]+>/g, "").replace(/&quot;/g, '"').replace(/&#x27;/g, "'");

// K-927 replaced the sentence with the owner's and removed the disclosure.
const INTRO = "Use your Click account to sign in with Google, Apple, or email and password.";

describe("the sign-in card", () => {
  const html = renderToStaticMarkup(<AccountPage heading="Sign in to Kestrel" query={{}} />);
  const words = text(html);

  it("reads the one sentence exactly", () => {
    expect(words).toContain(INTRO);
  });

  it("has no longer explanation under it", () => {
    expect(html).not.toContain("signin-why");
    expect(words).not.toContain("continue to Click");
  });

  it("no longer explains Click accounts in the old intro paragraphs", () => {
    expect(words).not.toContain("Kestrel accounts are Click accounts");
    expect(words).not.toContain("Google and Apple will ask you to continue to");
  });
});

describe("the sign-in frame", () => {
  it("uses the public site's header and footer on sign-in and sign-up", () => {
    for (const dir of ["sign-in", "sign-up"]) {
      expect(read(`app/${dir}/layout.tsx`), dir).toContain('export { default } from "../(public)/layout"');
    }
  });
});
