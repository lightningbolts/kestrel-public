// "Log a contact" and "Add to log" (K-241, decision 0317): a link to the lobbying log that opens
// Add an entry with its fields filled from where the link was, for the lobbyist to check and
// save. The link writes nothing; the entry is saved only when the lobbyist submits the form.

/** The fields a link may fill. Bill numbers and committee names are public; no note text. */
export type Prefill = {
  /** The day, YYYY-MM-DD. */
  on?: string;
  /** A bill number such as "HB 1110". */
  bill?: string;
  /** The bill's legislature, by its two-letter code. */
  j?: string;
  /** The client (a workspace client id). */
  client?: string | null;
  /** The member, committee, or office lobbied. */
  contact?: string | null;
  subject?: string | null;
};

const DAY = /^\d{4}-\d{2}-\d{2}$/;
const UUID = /^[0-9a-f-]{36}$/i;

/** The lobbying log, opened on Add an entry with these fields filled. */
export function logHref(slug: string, p: Prefill, lobbyist?: string): string {
  const u = new URLSearchParams();
  if (p.on && DAY.test(p.on)) u.set("period", p.on.slice(0, 7));
  if (lobbyist) u.set("lobbyist", lobbyist);
  u.set("add", "1");
  if (p.on) u.set("on", p.on);
  if (p.bill) u.set("bill", p.bill);
  if (p.j) u.set("j", p.j);
  if (p.client) u.set("client", p.client);
  if (p.contact) u.set("contact", p.contact.slice(0, 200));
  if (p.subject) u.set("subject", p.subject.slice(0, 300));
  return `/w/${slug}/lobbying?${u.toString()}#add-entry`;
}

/** The fields from a request, each checked; anything malformed is dropped. */
export function readPrefill(get: (key: string) => string | undefined): Prefill & { open: boolean } {
  const s = (k: string, max: number) => {
    const v = get(k)?.trim();
    return v ? v.slice(0, max) : undefined;
  };
  const on = s("on", 10);
  const j = s("j", 2);
  const client = s("client", 36);
  return {
    open: get("add") === "1",
    on: on && DAY.test(on) ? on : undefined,
    bill: s("bill", 40),
    j: j && /^[a-z]{2}$/.test(j) ? j : undefined,
    client: client && UUID.test(client) ? client : undefined,
    contact: s("contact", 200),
    subject: s("subject", 300),
  };
}
