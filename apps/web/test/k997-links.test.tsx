// K-997: alert links carry the event id, followed-rule and organization links keep theirs, the
// sign-in redirect keeps the parameter, and both boxes share one row markup.
import type { ReactNode } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";

vi.mock("next/link", () => ({
  default: ({ href, children, ...rest }: { href: string; children: ReactNode; prefetch?: unknown; scroll?: unknown }) => (
    <a href={href} {...{ ...rest, prefetch: undefined, scroll: undefined }}>
      {children}
    </a>
  ),
  useLinkStatus: () => ({ pending: false }),
}));
vi.mock("next/navigation", () => ({
  usePathname: () => "/w/acme",
  useRouter: () => ({ push: () => undefined }),
  notFound: () => { throw new Error("notFound"); },
  redirect: (url: string) => { throw new Error(`redirect:${url}`); },
}));
const ws = { id: "w1", slug: "acme", name: "Acme firm" };
const rows = [
  {
    eventId: "77",
    us: "1",
    at: "2026-12-20T15:00:00.000Z",
    stream: "" as const,
    billId: "b1",
    identifier: "HB 1",
    title: "Concerning housing",
    timeZone: "America/Los_Angeles",
    text: "Third reading, passed.",
    actedOn: "2026-12-20",
    seenAt: "2026-12-20T14:00:00.000Z",
    channels: [{ channel: "in_app", status: "sent" }],
    rules: [],
  },
  {
    eventId: "88",
    us: "2",
    at: "2026-12-20T15:01:00.000Z",
    stream: "follow" as const,
    href: "/lobbying/orgs/x",
    billId: "",
    identifier: "Acme Org",
    title: "Acme Org",
    timeZone: "America/Los_Angeles",
    text: "New lobbying filing",
    actedOn: null,
    seenAt: null,
    channels: [{ channel: "in_app", status: "sent" }],
    rules: [],
  },
];
vi.mock("@/lib/page", async (orig) => ({
  ...(await orig<object>()),
  loadWorkspace: async () => ({ ws, ruleId: null, before: null, rows, more: false, rules: [], bill: null }),
}));

import { BellBody } from "@/components/AlertBell";
import { AlertEvent, SinceLastVisit } from "@/components/SinceLastVisit";
import AlertHistoryPage from "@/app/w/[ws]/alerts/page";
import { gate } from "@/lib/route";
import { memoryLimiter } from "@/lib/ratelimit";
import { askedFrom, eventParam } from "@/app/w/[ws]/bills/[id]/load";
import type { InboxItem } from "@/lib/inboxKinds";

describe("K-997 alert links carry the event", () => {
  it("puts ?event on a bill alert in the bell, and keeps a rule or organization link", () => {
    const items: InboxItem[] = [
      { id: "d1", eventId: "42", workspace: "Acme", slug: "acme", billId: "b1", identifier: "HB 1", text: "Passed", on: "2026-12-20", read: false },
      { id: "r1", workspace: "Acme", slug: "acme", billId: "", href: "/lobbying/orgs/x", identifier: "Acme Org", title: "Acme Org", text: "New filing", on: "2026-12-20", read: false },
    ];
    const html = renderToStaticMarkup(
      <BellBody entry={{ items, unread: 2, at: 0 }} failed={false} onRetry={() => undefined} onFollow={() => undefined} />,
    );
    expect(html).toContain('href="/w/acme/bills/b1?event=42"');
    expect(html).toContain('href="/lobbying/orgs/x"');
    expect(html).not.toContain("/lobbying/orgs/x?event");
  });

  it("puts ?event on bill rows in alert history, and keeps followed and organization links", async () => {
    const page = await AlertHistoryPage({
      params: Promise.resolve({ ws: "acme" }),
      searchParams: Promise.resolve({}),
    });
    const html = renderToStaticMarkup(page);
    expect(html).toContain('href="/w/acme/bills/b1?event=77"');
    expect(html).toContain('href="/lobbying/orgs/x"');
    expect(html).not.toContain("/lobbying/orgs/x?event");
  });

  it("keeps ?event through the signed-out redirect to sign-in", async () => {
    const res = await gate(
      { pathname: "/w/acme/bills/b1", search: "?event=42", sessionUserId: null, ip: "198.51.100.7", wantsJson: false, method: "GET" },
      memoryLimiter(),
    );
    expect(res?.status).toBe(302);
    expect(res?.headers.get("location")).toBe("/sign-in?redirect_url=%2Fw%2Facme%2Fbills%2Fb1%3Fevent%3D42");
  });

  it("reads only a valid numeric event id", () => {
    expect(eventParam("42")).toBe("42");
    for (const bad of ["", "abc", "-1", "42.0", "9999999999999999999", undefined]) expect(eventParam(bad)).toBeNull();
    expect(askedFrom({ event: "42" }).event).toBe("42");
    expect(askedFrom({ event: "bad" }).event).toBeNull();
    expect(askedFrom({}).event).toBeNull();
  });

  it("draws the same row markup in both boxes", () => {
    const change = {
      id: "9",
      text: "Third reading, passed.",
      source: "Washington Legislature",
      detectedAt: "2026-12-20T19:00:00.000Z",
      occurredOn: "2026-12-20",
      type: "action.added",
    };
    const row = (html: string) => /<ul class="since-list plain-list">[\s\S]*<\/ul>/.exec(html)?.[0];
    const since = renderToStaticMarkup(<SinceLastVisit changes={[change]} since="2026-12-19T19:00:00.000Z" timeZone="America/Los_Angeles" />);
    const alert = renderToStaticMarkup(<AlertEvent event={change} timeZone="America/Los_Angeles" />);
    expect(row(alert)).toBe(row(since));
    expect(alert).toContain("From your alert");
    expect(alert).toContain("This bill is not on any workspace list, so later changes will not appear here as new.");
  });
});
