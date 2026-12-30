"use server";
// Revoke a connected assistant (K-160, decision 0157). Runs behind middleware.ts (a session and a
// rate limit) and looks the user up again: a user can revoke only their own grants.
import { revalidatePath } from "next/cache";
import { headers } from "next/headers";
import { redirect } from "next/navigation";
import { currentUserId } from "@/lib/auth";
import { oauthHelpers, revokeAssistant } from "@/lib/mcp/oauth";
import { isInPlace, type Settled } from "@/lib/inPlace";

async function origin(): Promise<string> {
  const h = await headers();
  const host = h.get("x-forwarded-host") ?? h.get("host") ?? "localhost:3000";
  const proto = h.get("x-forwarded-proto") ?? (host.startsWith("localhost") ? "http" : "https");
  return `${proto}://${host}`;
}

/** The account page's words for ?toast=revoked (app/account/page.tsx), shown in place too (decision 0493). */
const REVOKED = "The assistant is disconnected. It stops working within a minute.";

export async function revokeAssistantAction(form: FormData): Promise<Settled> {
  const userId = await currentUserId();
  if (!userId) redirect("/sign-in?redirect_url=%2Faccount");
  const grantId = String(form.get("grant") ?? "");
  const done = grantId ? await revokeAssistant(await oauthHelpers(await origin()), userId, grantId) : false;
  // The account page reads the grants fresh on every request, so this refreshes its table.
  revalidatePath("/account");
  // A grant already gone changes nothing; the table refresh drops its row either way.
  if (isInPlace(form)) return { ok: true, message: done ? REVOKED : "" };
  redirect(done ? "/account?toast=revoked" : "/account");
}
