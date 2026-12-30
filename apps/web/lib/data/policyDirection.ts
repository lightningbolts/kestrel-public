import type { GraphQueryClient } from "@/lib/data/billGraph";
import { directionMatch, type PolicyDirection, type PolicyMatch } from "@/lib/policyDirection";

export const POLICY_PROMPT = "k856-v1";

// Only compare the current summary of each bill, including while a new reading is pending.
export async function policyDirections(client: GraphQueryClient, ids: string[]) {
  const { rows } = await client.query<PolicyDirection & { bill_id: string }>(
    `select p.bill_id, p.version_id, p.topic, p.object, p.direction, p.confidence, p.basis, p.created_at as as_of
       from core.policy_directions p
      where p.bill_id = any($1::uuid[]) and p.prompt_version = $2
        and (p.version_id, p.summary_prompt_version) = (
          select v.id, d.prompt_version from core.bill_versions v
          join core.detailed_summaries d on d.version_id = v.id
          where v.bill_id = p.bill_id and v.removed_at is null
          order by v.ordinal desc, v.version_date desc nulls last, v.id desc, d.created_at desc, d.prompt_version desc
          limit 1)`,
    [ids, POLICY_PROMPT],
  );
  return new Map(rows.map(({ bill_id, ...row }) => [bill_id, { ...row, as_of: new Date(row.as_of).toISOString() }]));
}

export async function policyMatches(client: GraphQueryClient, center: string, others: string[]) {
  const matches = new Map<string, PolicyMatch>();
  if (!others.length) return matches;
  const readings = await policyDirections(client, [center, ...others]);
  const base = readings.get(center);
  if (!base) return matches;
  for (const [id, other] of readings) {
    if (id === center) continue;
    const label = directionMatch(base, other);
    if (label) matches.set(id, { label, asOf: base.as_of > other.as_of ? base.as_of : other.as_of });
  }
  return matches;
}
