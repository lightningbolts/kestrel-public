import { ChatWriter } from "@/lib/assistant/client/history";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { ClientTurnEvent } from "@/lib/assistant/client/turn";
import { AssistantStore } from "@/lib/assistant/client/store";
import { launchTurn, resumeSavedTurn } from "@/lib/assistant/client/run";
const transport = vi.hoisted(() => ({ run: vi.fn(), key: { provider: "anthropic", model: "model", key: "secret" } as { provider: "anthropic"; model: string; key: string } | null }));
vi.mock("@/lib/ai/client/keys", () => ({ getKey: () => transport.key }));
vi.mock("@/lib/assistant/client/turn", async (original) => ({ ...await original<object>(), runAssistantTurn: transport.run }));
const checks = { ok: true, nonEmpty: true, links: { checked: 0, unverified: [] }, numbers: { checked: 0, missing: [] }, voteWords: false };
const flush = async () => { for (let i = 0; i < 20; i++) await Promise.resolve(); };
beforeEach(() => { transport.run.mockReset(); transport.key = { provider: "anthropic", model: "model", key: "secret" }; });
describe("running transport outside the view", () => {
  it("continues streaming after close, reopens the same chat and saves once without a second request", async () => {
    const store = new AssistantStore();
    const subject = { type: "bill", id: "bill", title: "HB 1960" };
    const chat = store.create(subject, "/bills/wa/2025-2026/hb-1960");
    const save = vi.spyOn(store.writer(chat.id, (threadId) => new ChatWriter(threadId)), "save").mockResolvedValue(true);
    let finish!: () => void;
    let emit!: (event: ClientTurnEvent) => void;
    let signal!: AbortSignal;
    transport.run.mockImplementation(async (input) => {
      signal = input.signal; emit = input.onEvent;
      await new Promise<void>((resolve) => { finish = resolve; });
      return { status: "done" };
    });
    const close = store.watch(chat.id);
    launchTurn(store, chat.id, { question: "Who opposed it?", saved: { provider: "anthropic", model: "model", key: "secret" },
      useKey: true, fromClick: true, fields: { workspaceId: null, clientId: null }, origin: "https://kestrel.test",
      // K-1027 review: the drawer decides the page at the moment of sending; launchTurn never reads
      // the chat's stored page.
      context: { page: "/bills/wa/2025-2026/hb-1960", subject } });
    expect(store.status()).toBe("working");
    close();
    expect(signal.aborted).toBe(false);
    emit({ type: "text", text: "Partial answer" });
    const reopened = await store.open(chat.id);
    expect(reopened.turns[0]?.draft).toBe("Partial answer");
    expect(transport.run).toHaveBeenCalledTimes(1);
    expect(transport.run.mock.calls[0]?.[0].request).toMatchObject({ page: "/bills/wa/2025-2026/hb-1960", subject });
    emit({ type: "done", answer: "Done", checks });
    finish(); await flush();
    expect(save).toHaveBeenCalledTimes(1);
    expect(store.status()).toBe("ready");
    store.watch(chat.id);
    expect(store.status()).toBe("idle");
    expect(signal.aborted).toBe(false);
  });
});

it("automatically continues a restored turn with its saved request and no appended question", async () => {
  let snapshot = "";
  const storage = { getItem: () => snapshot, setItem: (_: string, value: string) => { snapshot = value; } };
  const store = new AssistantStore(); store.hydrate(storage, "user");
  const chat = store.create();
  let emit!: (event: ClientTurnEvent) => void;
  transport.run.mockImplementationOnce(async (input) => {
    emit = input.onEvent;
    input.onCheckpointBody({ checkpointId: "same-turn", messages: input.request.messages, provider: "anthropic", model: "model" });
    return new Promise(() => {});
  });
  launchTurn(store, chat.id, { question: "Read HB 1960", saved: transport.key, useKey: true, fromClick: true,
    fields: { workspaceId: null, clientId: null }, origin: "https://kestrel.test" });
  emit({ type: "step", step: 2, maxSteps: 500, elapsedMs: 1 });
  emit({ type: "checkpoint", index: 0, stage: "start", entry: { kind: "tool", input: { bill_id: "bill" }, value: { text: "HB 1960" } } });
  const restored = new AssistantStore(); restored.hydrate(storage, "user");
  expect(restored.status()).toBe("working");
  const save = vi.spyOn(restored.writer(chat.id, (threadId) => new ChatWriter(threadId)), "save").mockResolvedValue(true);
  transport.run.mockImplementationOnce(async (input) => {
    expect(input.checkpointBody.checkpointId).toBe("same-turn");
    expect(input.request.messages).toEqual([{ role: "user", text: "Read HB 1960" }]);
    input.onEvent({ type: "done", answer: "Done", checks });
    return { status: "done" };
  });
  resumeSavedTurn(restored, chat.id);
  resumeSavedTurn(restored, chat.id);
  await flush();
  expect(transport.run).toHaveBeenCalledTimes(2);
  expect(restored.get(chat.id)?.turns).toHaveLength(1);
  expect(restored.get(chat.id)?.turns[0]?.answer).toBe("Done");
  expect(save).toHaveBeenCalledTimes(1);
  expect(snapshot).not.toContain("secret");
});

it("shows a removed-key reason, preserves the checkpoint, and retries without restarting the question", async () => {
  const store = new AssistantStore();
  const chat = store.create();
  transport.run.mockImplementationOnce(async () => new Promise(() => {}));
  launchTurn(store, chat.id, { question: "Read it", saved: transport.key, useKey: true, fromClick: true,
    fields: { workspaceId: null, clientId: null }, origin: "https://kestrel.test" });
  let snapshot = JSON.stringify(store.all());
  const restored = new AssistantStore();
  restored.hydrate({ getItem: () => snapshot, setItem: (_, value) => { snapshot = value; } }, "user");
  transport.key = null;
  resumeSavedTurn(restored, chat.id);
  expect(restored.get(chat.id)?.turns[0]).toMatchObject({ running: false, stopped: false, resumeError: expect.stringContaining("key is missing") });
  expect(restored.get(chat.id)?.recovery?.question).toBe("Read it");
  expect(transport.run).toHaveBeenCalledTimes(1);
  transport.key = { provider: "anthropic", model: "model", key: "replacement" };
  vi.spyOn(restored.writer(chat.id, (threadId) => new ChatWriter(threadId)), "save").mockResolvedValue(true);
  transport.run.mockImplementationOnce(async (input) => { input.onEvent({ type: "done", answer: "Done", checks }); return { status: "done" }; });
  resumeSavedTurn(restored, chat.id, true); await flush();
  expect(restored.get(chat.id)?.turns).toHaveLength(1);
  expect(restored.get(chat.id)?.turns[0]?.answer).toBe("Done");
});
