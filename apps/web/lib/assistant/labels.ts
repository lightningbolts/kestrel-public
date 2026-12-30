// K-805: a stage code such as "to_executive" reached answers as it is ("It is currently in the
// to_executive stage"). Each record the on-device loop shows the model gets the label the site
// prints beside its stage code, so a model quotes plain words. The tool output itself stays as
// the MCP tools return it (K-735).
import { isStage, stageLabel } from "@/lib/stages";

/** Put the site's label in place of every stage code in a tool result, at any depth; the code moves to `stage_code`. */
export function withStageLabels(value: unknown, depth = 0): unknown {
  if (depth > 6 || !value || typeof value !== "object") return value;
  if (Array.isArray(value)) return value.map((v) => withStageLabels(v, depth + 1));
  const out: Record<string, unknown> = {};
  for (const [k, v] of Object.entries(value as Record<string, unknown>)) out[k] = withStageLabels(v, depth + 1);
  const stage = out.stage;
  if (typeof stage === "string" && isStage(stage) && out.stage_code === undefined) {
    // The on-device model still quoted the code when the label sat beside it ("nj,
    // in_second_chamber"), so `stage` carries the label and the code moves to `stage_code` (K-809).
    const abbr = typeof out.state === "string" ? out.state.toLowerCase() : undefined;
    out.stage = stageLabel(stage, abbr);
    out.stage_code = stage;
  }
  return out;
}
