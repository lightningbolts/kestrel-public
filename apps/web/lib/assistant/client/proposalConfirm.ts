// The browser's Confirm and Undo for an action card (K-846). Each goes through
// POST /api/assistant/proposal, whose address survives a deploy, instead of calling a server
// action whose id changes with every build.
import { PROPOSAL_COPY } from "./proposal-copy";
import type { ProposalItemAction, ProposalResult } from "./proposalActions";

async function post(
  op: "run" | "undo",
  item: ProposalItemAction,
  send: typeof fetch,
  dropPositions?: string,
): Promise<ProposalResult> {
  try {
    const res = await send("/api/assistant/proposal", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify(dropPositions === undefined ? { op, item } : { op, item, dropPositions }),
    });
    if (!res.ok) return { ok: false, message: PROPOSAL_COPY.failed };
    const data = (await res.json()) as Partial<ProposalResult>;
    if (typeof data.ok !== "boolean" || typeof data.message !== "string") return { ok: false, message: PROPOSAL_COPY.failed };
    return {
      ok: data.ok,
      message: data.message,
      ...(data.undo === true ? { undo: true } : {}),
      ...(typeof data.navigate === "string" && /^\/(?!\/)/.test(data.navigate) ? { navigate: data.navigate } : {}),
      ...(heldOf(data.held) ? { held: data.held as NonNullable<ProposalResult["held"]> } : {}),
    };
  } catch {
    return { ok: false, message: PROPOSAL_COPY.failed };
  }
}

export function confirmProposalItem(item: ProposalItemAction, send: typeof fetch = fetch): Promise<ProposalResult> {
  return post("run", item, send);
}

/**
 * Undo a confirmed row. An Undo that would take a bill off its last list comes back `held` with
 * the positions it deletes (K-912, decision 0813); sending that count as `dropPositions` confirms.
 */
export function undoConfirmedItem(
  item: ProposalItemAction,
  send: typeof fetch = fetch,
  dropPositions?: string,
): Promise<ProposalResult> {
  return post("undo", item, send, dropPositions);
}

function heldOf(value: unknown): boolean {
  if (!value || typeof value !== "object") return false;
  const v = value as Record<string, unknown>;
  return typeof v.positions === "number" && Number.isInteger(v.positions) && v.positions > 0 && typeof v.detail === "string";
}
