type Reading = {
  topic: string;
  direction: "expands" | "restricts" | "mixed" | "neutral";
  confidence: "high" | "medium" | "low";
};

export type PolicyDirection = Reading & {
  object: string;
  basis: string;
  version_id: string;
  as_of: string;
};

export type PolicyMatch = {
  label: "Same direction" | "Opposite direction";
  asOf: string;
};

function visible(reading: Reading | null): reading is Reading {
  return !!reading && reading.confidence !== "low" && reading.direction !== "neutral";
}

export function directionLabel(reading: Reading | null): string | null {
  if (!visible(reading)) return null;
  const { direction, topic } = reading;
  return `${direction[0]!.toUpperCase()}${direction.slice(1)}: ${topic}`;
}

// Called only for pairs already matched (shared text, similar policy, or a graph link), so the
// match itself says they address one subject. The model's free-text topics rarely agree word for
// word, so they are not compared (decision 0764).
export function directionMatch(a: Reading | null, b: Reading | null): PolicyMatch["label"] | null {
  if (!visible(a) || !visible(b) || a.direction === "mixed" || b.direction === "mixed") return null;
  return a.direction === b.direction ? "Same direction" : "Opposite direction";
}
