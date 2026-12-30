// K-69 How to weigh in (spec section 18, B8; design spec section 11; decision 0249): the bill page
// box shows the next hearing, when sign-in closes, the reader's legislators on that committee, and
// the official links; with no hearing it says "No hearing scheduled"; it is plain server markup,
// so it reads the same with scripts off; the link card's embed code is escaped.
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { WeighIn, embedSnippet, type WeighInHearing } from "@/components/WeighIn";
import { PUBLIC_ROUTES } from "@/lib/route";
import { countdown, seatsOn, signInClose } from "@/lib/weighIn";

const TZ = "America/Los_Angeles";
// A Washington hearing at 10:00 AM PST on Tuesday, Jan 19, 2027.
const startsAt = new Date("2027-01-19T18:00:00Z");
const hearing: WeighInHearing = {
  day: "2027-01-19",
  time: "10:00 AM PST",
  committeeName: "House Housing Committee",
  location: "House Hearing Room A",
  status: "scheduled",
  adapter: "wa_legislature",
  asOf: new Date("2027-01-15T20:00:00Z"),
};
const wa = { startsAt, abbr: "wa", timeZone: TZ };

describe("sign-in close", () => {
  it("closes one hour before a Washington meeting, with a countdown", () => {
    const close = signInClose(wa, new Date("2027-01-19T15:00:00Z"))!;
    expect(close.at.toISOString()).toBe("2027-01-19T17:00:00.000Z");
    expect(close.open).toBe(true);
    expect(close.phrase).toBe("Sign-in closes in 2 hours, at 9:00 AM PST.");
  });

  it("names the day when the close is more than a day out", () => {
    const close = signInClose(wa, new Date("2027-01-16T17:00:00Z"))!;
    expect(close.phrase).toBe("Sign-in closes in 3 days, Tuesday, Jan 19, at 9:00 AM PST.");
  });

  it("says when sign-in closed once it has", () => {
    const close = signInClose(wa, new Date("2027-01-19T17:30:00Z"))!;
    expect(close.open).toBe(false);
    expect(close.phrase).toBe("Sign-in closed at 9:00 AM PST.");
  });

  it("shows no close time for a legislature with no published rule", () => {
    expect(signInClose({ ...wa, abbr: "or" }, new Date("2027-01-19T15:00:00Z"))).toBeNull();
  });

  it("counts down in minutes, hours, then days", () => {
    expect(countdown(45 * 60_000)).toBe("45 minutes");
    expect(countdown(10_000)).toBe("1 minute");
    expect(countdown(47 * 3_600_000)).toBe("47 hours");
    expect(countdown(50 * 3_600_000)).toBe("2 days");
  });
});

describe("the reader's legislators on the committee", () => {
  const members = [
    { personId: "p1", name: "Ana Senator", party: "Democratic", district: "36" },
    { personId: "p2", name: "Ben Member", party: "Republican", district: "36" },
    { personId: "p3", name: "Cy Chair", party: "Democratic", district: "36" },
  ];
  const seats = new Map([
    ["p1", [{ committeeId: "senate-law", role: "member" }]],
    ["p2", [{ committeeId: "housing", role: "member" }]],
    ["p3", [{ committeeId: "housing", role: "chair" }, { committeeId: "finance", role: "member" }]],
  ]);

  it("keeps only seats on that committee, officers first", () => {
    expect(seatsOn(members, seats, "housing").map((s) => [s.name, s.role])).toEqual([
      ["Cy Chair", "chair"],
      ["Ben Member", "member"],
    ]);
    expect(seatsOn(members, seats, "transportation")).toEqual([]);
  });
});

const base = {
  billIdentifier: "HB 1000",
  hasSignupLink: true,
  timeZone: TZ,
};

describe("how to weigh in box", () => {
  it("shows each part for a bill with a hearing", () => {
    const close = signInClose(wa, new Date("2027-01-19T15:00:00Z"));
    const seated = seatsOn(
      [{ personId: "p3", name: "Cy Chair", party: "Democratic", district: "36" }],
      new Map([["p3", [{ committeeId: "housing", role: "chair" }]]]),
      "housing",
    );
    const html = renderToStaticMarkup(
      <WeighIn
        {...base}
        hearing={hearing}
        close={close}
        signupUrl="https://app.leg.wa.gov/csi/Testifier/Add?bill=1000"
        commentUrl="https://app.leg.wa.gov/pbc/bill/1000"
        seats={{ kind: "known", seats: seated }}
        embedSnippet={embedSnippet("https://kestrel.test/embed/bills/wa/2027-2028/hb-1000", "https://kestrel.test/bills/wa/2027-2028/hb-1000", "HB 1000")}
      />,
    );
    expect(html).toContain("How to weigh in");
    expect(html).toContain("Public hearing: Tuesday, Jan 19, 2027, 10:00 AM PST, House Housing Committee, House Hearing Room A.");
    expect(html).toContain("Sign-in closes in 2 hours, at 9:00 AM PST.");
    expect(html).toContain("Your legislators on the House Housing Committee:");
    expect(html).toContain("Cy Chair");
    expect(html).toContain(", chair");
    expect(html).toContain('href="https://app.leg.wa.gov/csi/Testifier/Add?bill=1000"');
    expect(html).toContain("Sign up to testify");
    expect(html).toContain('href="https://app.leg.wa.gov/pbc/bill/1000"');
    expect(html).toContain('<p class="source">');
    expect(html).toContain("Embed this box on your site");
    expect(html).not.toContain("No hearing scheduled");
    // Scripts off: the box is plain markup, with no script and no handler.
    expect(html).not.toMatch(/<script|onclick=/i);
  });

  it('says "No hearing scheduled" for a bill with none', () => {
    const html = renderToStaticMarkup(
      <WeighIn {...base} hearing={null} close={null} signupUrl={null} commentUrl={null} seats={null} />,
    );
    expect(html).toContain("No hearing scheduled.");
    expect(html).not.toContain("Sign up to testify");
    expect(html).not.toContain("Sign-in closes");
  });

  it("asks for an address when the reader has none saved, and says when none sits on it", () => {
    const props = { ...base, hearing, close: null, signupUrl: null, commentUrl: null };
    expect(renderToStaticMarkup(<WeighIn {...props} seats={{ kind: "unknown" }} />)).toContain(
      'href="/reps">Enter your address</a> to see which of your legislators sit on the House Housing Committee.',
    );
    expect(renderToStaticMarkup(<WeighIn {...props} seats={{ kind: "known", seats: [] }} />)).toContain(
      "None of your legislators sits on the House Housing Committee.",
    );
  });

  it("points past the close to the official sign-in page, not a sign-up button", () => {
    const html = renderToStaticMarkup(
      <WeighIn
        {...base}
        hearing={hearing}
        close={signInClose(wa, new Date("2027-01-19T17:30:00Z"))}
        signupUrl="https://app.leg.wa.gov/csi/x"
        commentUrl={null}
        seats={null}
      />,
    );
    expect(html).toContain("Sign-in closed at 9:00 AM PST.");
    expect(html).toContain("Official sign-in page");
    expect(html).not.toContain("Sign up to testify");
  });
});

describe("link card", () => {
  it("opens every link in a new tab and links back to the bill", () => {
    const html = renderToStaticMarkup(
      <WeighIn
        {...base}
        card
        hearing={hearing}
        close={null}
        signupUrl="https://app.leg.wa.gov/csi/x"
        commentUrl="https://app.leg.wa.gov/pbc/bill/1000"
        seats={null}
        billUrl="https://kestrel.test/bills/wa/2027-2028/hb-1000"
      />,
    );
    expect(html).toContain("How to weigh in on HB 1000");
    expect(html).toContain('href="https://kestrel.test/bills/wa/2027-2028/hb-1000"');
    expect(html).toContain("Find your legislators");
    expect(html.match(/<a /g)!.length).toBe(html.match(/target="_blank"/g)!.length);
    expect(html).not.toContain("Embed this box");
    expect(html).not.toMatch(/<script/i);
  });

  it("escapes the embed code and keeps a plain link for readers without frames", () => {
    const code = embedSnippet("https://k.test/embed/bills/wa/1/a", "https://k.test/bills/wa/1/a", 'HB "1" <x> & y');
    expect(code).toContain('<iframe src="https://k.test/embed/bills/wa/1/a"');
    expect(code).toContain("HB &quot;1&quot; &lt;x> &amp; y");
    expect(code).toContain('<p><a href="https://k.test/bills/wa/1/a">');
  });

  it("is a public route", () => {
    expect(PUBLIC_ROUTES).toContain("/embed/bills/[state]/[session]/[id]");
  });
});
