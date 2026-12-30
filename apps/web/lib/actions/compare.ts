"use server";
// "Write a comparison" on the public comparison page (K-58, decision 0069). The page is public,
// so middleware.ts applies only the IP rate limit to this post; the action checks the session
// itself (rule 18: a language model route needs a signed-in user) and queues one compare_bills
// job under the per-user daily limit. The model runs later, in the text worker (rule 24). The
// form works without scripts: the action answers with a redirect back to the page.
import { redirect } from "next/navigation";
import { requireUserId } from "@/lib/auth";
import { asUser } from "@/lib/db";
import { CompareRefused, compareHref, parseBillIds, requestComparison } from "@/lib/data/compare";

export async function requestComparisonAction(form: FormData): Promise<void> {
  const ids = parseBillIds(String(form.get("bills") ?? ""));
  const back = compareHref(ids);
  const userId = await requireUserId(back);
  let outcome: string;
  try {
    outcome = (await asUser(userId, (_db, client) => requestComparison({ client }, userId, ids))) ? "queued" : "open";
  } catch (error) {
    if (!(error instanceof CompareRefused)) throw error;
    outcome = error.code;
  }
  const q = new URLSearchParams({ bills: ids.join(","), asked: outcome });
  redirect(`/compare?${q.toString()}#synthesis`);
}
