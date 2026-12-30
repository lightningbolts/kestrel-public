// What Track and Follow say when a change is refused, and the path they come back to after sign-in.
// Not a server action file: the actions import it.
import { NotFound } from "@/lib/db";
import { LimitReached } from "@/lib/data/limits";
import { ChooseFirst } from "@/lib/data/personal";

export function failure(error: unknown): { ok: false; message: string } {
  if (error instanceof LimitReached || error instanceof ChooseFirst) return { ok: false, message: error.message };
  if (error instanceof NotFound) return { ok: false, message: "That workspace is gone or you do not have access." };
  if (error instanceof Error && /row-level security|permission denied/i.test(error.message)) {
    return { ok: false, message: "Your role does not allow this change." };
  }
  return { ok: false, message: error instanceof Error ? error.message : "Something went wrong." };
}

/** A path on this site to come back to after sign-in; anything else falls back to the bills. */
export function safeBack(back: string): string {
  return typeof back === "string" && back.startsWith("/") && !back.startsWith("//") ? back : "/bills";
}
