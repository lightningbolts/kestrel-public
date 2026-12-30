// Outgoing email. Local code never sends real email (AGENTS.md, Safety): the default driver is
// an outbox in memory that tests and `next dev` read. EMAIL_DRIVER=resend sends through
// Resend's HTTP API, and only a deployed environment sets it.

export type Email = { to: string; subject: string; text: string };

const outbox: Email[] = [];

/** Messages the outbox driver has "sent" in this process, oldest first. */
export function outboxMessages(): readonly Email[] {
  return outbox;
}

export function clearOutbox(): void {
  outbox.length = 0;
}

export async function sendEmail(message: Email): Promise<void> {
  if (process.env.EMAIL_DRIVER !== "resend") {
    outbox.push(message);
    if (process.env.NODE_ENV === "development") {
      console.info(`[outbox] to ${message.to}: ${message.subject}\n${message.text}`);
    }
    return;
  }
  const key = process.env.RESEND_API_KEY;
  const from = process.env.EMAIL_FROM;
  if (!key || !from) throw new Error("EMAIL_DRIVER=resend needs RESEND_API_KEY and EMAIL_FROM");
  const res = await fetch("https://api.resend.com/emails", {
    method: "POST",
    headers: { authorization: `Bearer ${key}`, "content-type": "application/json" },
    body: JSON.stringify({ from, to: [message.to], subject: message.subject, text: message.text }),
  });
  if (!res.ok) throw new Error(`Resend returned ${res.status}`);
}
