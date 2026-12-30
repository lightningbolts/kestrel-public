// K-739: the drawer's turn client reads the new proposal event and gives the card to the view.
import { describe, expect, it } from "vitest";
import { runAssistantTurn, type ClientTurnEvent } from "@/lib/assistant/client/turn";

function sse(events: { type: string; data: unknown }[]): ReadableStream<Uint8Array> {
  const encoder = new TextEncoder();
  const body = events.map((event) => `event: ${event.type}\ndata: ${JSON.stringify(event.data)}\n\n`).join("");
  return new ReadableStream({
    start(controller) {
      controller.enqueue(encoder.encode(body));
      controller.close();
    },
  });
}

describe("the turn client", () => {
  it("carries a proposal card through to the drawer", async () => {
    const seen: ClientTurnEvent[] = [];
    const fetcher = (async () =>
      new Response(
        sse([
          { type: "step", data: { step: 1, maxSteps: 20, elapsedMs: 0 } },
          {
            type: "proposal",
            data: {
              id: "card-1",
              workspace: { id: "ws-1", name: "Acme" },
              items: [{ kind: "add_to_list", label: "Add HB 1 to Casework", args: { slug: "acme", listId: "l1", billId: "b1", back: "/w/acme/lists/l1" } }],
            },
          },
          {
            type: "done",
            data: {
              answer: "Confirm the card.",
              checks: { ok: true, nonEmpty: true, links: { checked: 0, unverified: [] }, numbers: { checked: 0, missing: [] }, voteWords: false },
            },
          },
        ]),
        { status: 200, headers: { "content-type": "text/event-stream" } },
      )) as typeof fetch;

    const outcome = await runAssistantTurn({
      request: { provider: "anthropic", model: "model", messages: [{ role: "user", text: "Add HB 1" }] },
      key: "sk-SENTINEL-k739",
      fetch: fetcher,
      onEvent: (event) => seen.push(event),
    });

    expect(outcome).toEqual({ status: "done" });
    const proposal = seen.find((event) => event.type === "proposal");
    expect(proposal).toMatchObject({
      type: "proposal",
      id: "card-1",
      workspace: { id: "ws-1", name: "Acme" },
      items: [{ kind: "add_to_list", label: "Add HB 1 to Casework" }],
    });
  });
});
