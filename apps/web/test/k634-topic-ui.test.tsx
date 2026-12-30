// K-634 (decision 0653): the Topic alerts section's first paint, without a DOM. The sentence box and
// its examples, the saved alerts as plain rows with their own words, an off alert marked, and the
// limit replacing the box. Interaction runs in the browser check in the pull request.
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { TopicAlerts } from "@/app/w/[ws]/settings/alerts/TopicAlerts";
import { TOPIC_ALERT_LIMIT, type TopicAlert } from "@/lib/data/topicAlerts";
import { fill, TOPIC_COPY } from "@/lib/topicAlertCopy";

const none = async () => ({ ok: false as const, message: "" });
const actions = { preview: none, save: none, setOn: none, remove: none };

function alert(over: Partial<TopicAlert> = {}): TopicAlert {
  return {
    key: "00000000-0000-4000-8000-000000000001",
    on: true,
    said: "Tell me when a bill about short-term rentals gets a hearing in Washington",
    q: "short-term rentals",
    text: false,
    places: ["wa"],
    types: ["hearing.scheduled", "hearing.changed"],
    channels: ["in_app", "email"],
    ...over,
  };
}

const html = (alerts: TopicAlert[], freePlan = false) => renderToStaticMarkup(<TopicAlerts alerts={alerts} freePlan={freePlan} actions={actions} />);

describe("the Topic alerts section (K-634)", () => {
  it("opens on the sentence box, its examples, and the empty line", () => {
    const out = html([]);
    expect(out).toContain(TOPIC_COPY.sayLabel);
    expect(out).toMatch(/<textarea[^>]*placeholder="[^"]*short-term rentals/);
    expect(out).toContain(`>${TOPIC_COPY.read}</button>`);
    for (const x of [TOPIC_COPY.example1, TOPIC_COPY.example2]) expect(out).toContain(x);
    expect(out).toContain(TOPIC_COPY.listEmpty);
  });

  it("lists each saved alert in the member's own words, with what it watches and how", () => {
    const out = html([alert(), alert({ key: "00000000-0000-4000-8000-000000000002", on: false, said: "", q: "PFAS", text: true, places: [] })]);
    expect(out).toContain("Tell me when a bill about short-term rentals gets a hearing in Washington");
    expect(out).toContain("2 kinds of activity, Washington, in Kestrel and by email");
    // An alert with no sentence is named by its words (K-638); an off alert says so and offers Turn on.
    expect(out).toMatch(/<p class="topic-said" tabindex="-1"><span class="topic-q">PFAS<\/span><span class="note topic-off"> Off<\/span><\/p>/);
    expect(out).toContain("Includes bill text.");
    expect(out).toContain("all states and Congress");
    expect(out).toContain(`>${TOPIC_COPY.turnOn}</button>`);
    expect(out).toContain(`>${TOPIC_COPY.turnOff}</button>`);
    expect(out).not.toContain(TOPIC_COPY.listEmpty);
  });

  it("replaces the box with the limit once a member keeps the most", () => {
    const many = Array.from({ length: TOPIC_ALERT_LIMIT }, (_, i) => alert({ key: `00000000-0000-4000-8000-${String(i).padStart(12, "0")}` }));
    const out = html(many);
    expect(out).not.toContain("<textarea");
    expect(out).toContain(fill(TOPIC_COPY.limit, { limit: TOPIC_ALERT_LIMIT }));
  });
});
