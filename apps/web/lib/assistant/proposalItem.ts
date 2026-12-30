// The action-card row the proposal route accepts (K-846).
import type { ProposalItemAction } from "@/lib/assistant/client/proposalActions";

const KINDS = new Set(["add_to_list", "position", "alert", "note", "draft", "report"]);

/** The item as the card holds it, or null for anything else. */
export function proposalItemOf(value: unknown): ProposalItemAction | null {
  if (!value || typeof value !== "object" || Array.isArray(value)) return null;
  const v = value as Record<string, unknown>;
  if (typeof v.kind !== "string" || !KINDS.has(v.kind)) return null;
  if (typeof v.label !== "string" || v.label.length > 500) return null;
  if (!v.args || typeof v.args !== "object" || Array.isArray(v.args)) return null;
  if (JSON.stringify(v.args).length > 64 * 1024) return null;
  return { kind: v.kind, label: v.label, args: v.args as Record<string, unknown> };
}
