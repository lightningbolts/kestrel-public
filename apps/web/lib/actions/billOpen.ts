"use server";
// Saves how a click on a bill opens it for a signed-in reader (K-164, decision 0222). The browser
// has already set its own cookie, so a signed-out reader needs nothing here and gets false. The
// value is checked against the two choices; the user id comes from the session, never the form.
import { currentUserId } from "@/lib/auth";
import { parseBillOpen } from "@/lib/billOpen";
import { saveBillOpen } from "@/lib/data/billOpen";

export async function saveBillOpenAction(value: string): Promise<boolean> {
  const userId = await currentUserId();
  if (!userId) return false;
  try {
    return await saveBillOpen(userId, parseBillOpen(value));
  } catch {
    return false;
  }
}
