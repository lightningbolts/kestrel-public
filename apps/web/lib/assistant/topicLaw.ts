// What each state's law says on a topic, for the assistant (K-1071, decision 0935): the readings
// behind the topic page (lib/topics/policies.ts), one row a state. Any other topic is answered from what
// readers' models have compared and Kestrel kept (K-1082, decision 0940); this file reads no database.
import { statutePath } from "@/lib/data/statutes";
import { NOT_READ, isBlank } from "./chart";
import { TOPIC_PLACES } from "@/lib/topicAlertKinds";
import { interpretTopic } from "@/lib/topics/interpret";
import { lawKey } from "@/lib/topics/law/key";
import { BLANK } from "@/lib/topics/blank";
import { POLICY_TOPICS, REPORTS, SEVERAL, blankOf, otherText, policyTopic, possible, stateAnswer, type PolicyTopic } from "@/lib/topics/policies";

/** The key a topic's stored law is under, or null when Kestrel's own readings cover it or nothing was named. */
export function storedKey(topic: unknown): string | null {
  if (typeof topic !== "string") return null;
  const parts = interpretTopic(topic).parts;
  return policyTopic(parts) ? null : lawKey(parts);
}

/** The rows for one policy, or a sentence saying what to ask for. */
export function topicLaw(args: Record<string, unknown>, origin: string, stored: PolicyTopic | null = null): Record<string, unknown> | string {
  const asked = typeof args.topic === "string" ? args.topic : "";
  const page = `${origin.replace(/\/+$/, "")}/dashboards/topics?q=${encodeURIComponent(asked)}`;
  const topic = stored ?? POLICY_TOPICS.find((t) => t.concept === asked) ?? policyTopic(interpretTopic(asked).parts);
  if (!topic) return `Nobody has compared state law on ${asked || "that topic"} yet. The reader can do it with their own AI model at ${page}, with the button Compare the law. Until then use query and find_bills, and say that the law itself was not compared.`;
  const policy = topic.policies.find((p) => p.key === args.policy);
  if (!policy) return `Choose one policy: ${topic.policies.map((p) => `${p.key} (${p.question})`).join("; ")}.`;
  const states = Object.entries(TOPIC_PLACES).filter(([abbr]) => abbr !== "us" && abbr !== "pr").sort((a, b) => a[1].localeCompare(b[1]));
  const rows = states.map(([abbr, state]) => {
    const { answer, reading } = stateAnswer(policy, abbr);
    const blank = blankOf(policy, abbr);
    const report = reading && (reading.from === "crs" || reading.from === "kff") ? REPORTS[reading.from] : null;
    const others = policy.others?.[abbr];
    return {
      state,
      answer: answer?.label ?? (blank === "unread" ? NOT_READ : BLANK[blank]),
      detail: reading?.value ?? null,
      law: reading?.each ? [...new Set(reading.each.map((e) => e.cite))].join("; ") : (reading?.cite ?? null),
      // Law that was found but whose answer was not confirmed: to open, never to answer from (K-1185).
      see_unconfirmed: policy.why?.[abbr]?.cite ?? null,
      possible_unconfirmed: possible(policy, abbr) || null,
      // Rules for some, from a later date, or replaced: never reported as the state's general rule (K-1221).
      ...(others?.length ? { other_rules: others.map((o) => `${otherText(o)} (${o.cite})`) } : {}),
      source: report ? report.name : null,
      note: reading?.note ?? null,
      url: reading?.from === "code" ? origin.replace(/\/+$/, "") + statutePath(abbr, reading.cite) : null,
    };
  });
  return {
    question: policy.question,
    help: policy.help,
    // Kinds have no order, and the key says so to the model that reads it (K-1183).
    ...(policy.kinds ? { kinds: true, answers_in_no_order: policy.answers.map((a) => a.label) } : { answers_least_to_most: policy.answers.map((a) => a.label) }),
    // States whose law sets several of the steps, each for its own case: last in the list, and no step of it (K-1212).
    ...(!policy.kinds && policy.answers.some((a) => a.key === SEVERAL) ? { not_a_step: policy.answers.filter((a) => a.key === SEVERAL).map((a) => a.label) } : {}),
    read_on: topic.readOn,
    read_by: topic.generated
      ? `Read by ${topic.generated.models.join(", ")}: ${topic.generated.read} of ${topic.generated.held} state codes. ${topic.generated.unchecked ? "An older comparison: some answers are likely wrong." : "An AI model can be wrong."} A blank never means there is no rule. This is not legal advice.`
      : "An AI model read these laws; this is not legal advice. Not read means nobody checked, never that there is no rule.",
    // Told to the model with the rows, so an answer or a chart made from them carries it (K-1185).
    must_tell_the_reader: `${topic.generated?.unchecked ? "This comparison is an older one and some of its answers are likely wrong. " : ""}An AI model read these laws and can be wrong; open the section before relying on it. A state with no answer is not a state with no rule.${policy.others ? " Rules listed under other_rules cover only some, start later or were replaced: say whom or when and never report them as the state's general rule." : ""} This is not legal advice.`,
    states_with_an_answer: rows.filter((r) => !isBlank(r.answer)).length,
    page: stored ? page : `${origin.replace(/\/+$/, "")}/dashboards/topics?q=${encodeURIComponent(topic.concept)}`,
    standing: policy.standing === "emerging" ? "Emerging: few of the states sampled had law on this, and many legislatures have bills on it. Say so." : policy.standing === "settled" ? "Settled: most of the states sampled have law on this." : null,
    // The other half of a comparison: what is being proposed (K-1205). A bill is never given as the law.
    proposed_bills: policy.bills ? { search: policy.bills, how: "Pass search as query to find_bills or count_bills for what legislatures are proposing on this question. A bill is not law until it is enacted." } : null,
    rows,
  };
}

// COPY: Neon
export const TOPIC_LAW_TOOL = {
  name: "get_topic_law",
  description:
    "What each state's law in force says on one policy of a topic, one row a state, with the section it rests on. " +
    "Use it for how states differ on a topic, then draw it with show_chart as a map: label state, value answer, link url, order answers_least_to_most, or answers_in_no_order where the answers are different kinds: never rank states by those. Always pass on must_tell_the_reader, and never say a state has no rule because its answer is blank.",
  inputSchema: {
    type: "object" as const,
    properties: {
      topic: { type: "string", description: "The topic in a few words, such as abortion or electric bicycles." },
      policy: { type: "string", description: `Leave it out to be told the policies of the topic. For abortion: ${POLICY_TOPICS.flatMap((t) => t.policies.map((p) => `${p.key}: ${p.question}`)).join(" ")}` },
    },
    required: ["topic"],
    additionalProperties: false,
  },
};
