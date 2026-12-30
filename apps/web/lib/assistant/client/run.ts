import { ChatWriter } from "@/lib/assistant/client/history";
import { getKey, type SavedKey } from "@/lib/ai/client/keys";
import type { TurnView, DrawerState } from "@/components/assistant/DrawerView";
import type { OnDeviceEvent, OnDeviceHistoryMessage, OnDeviceResult } from "../onDevice";
import { runAssistantTurn, type AssistantChecksView, type ClientTurnEvent } from "./turn";
import { answered, asked, rewound, withdrawn } from "./conversation";
import { ON_DEVICE_COPY } from "./copy";
import { onDeviceOutcome, onDeviceSources, ON_DEVICE_MODEL_NAME } from "./onDeviceView";
import { sourcesFrom, toolLine } from "./view";
import { savesTurn, stoppedPatch } from "./turnActions";
import type { WorkspaceFields } from "./history";
import type { AssistantStore } from "./store";

const EMPTY_CHECKS: AssistantChecksView = { ok: false, nonEmpty: true, links: { checked: 0, unverified: [] }, numbers: { checked: 0, missing: [] }, voteWords: false };
const blocksComposer = (state: DrawerState) => ["signed_out", "no_model", "daily_limit"].includes(state);

export function launchTurn(store: AssistantStore, chatId: string, options: {
  question: string; saved: SavedKey | null; useKey: boolean; fromClick: boolean;
  fields: WorkspaceFields; origin: string; replace?: boolean; saveNote?: boolean; resume?: boolean;
  /** The page the question may name, decided by the drawer when the reader sent it (pageContext.ts). */
  context?: import("./pageContext").PageContext;
}) {
  const chat = store.get(chatId)!;
  if (store.running(chatId)) return;
  const { question: questionText, saved, useKey, fromClick, fields, origin } = options;
  const restored = options.resume ? chat.recovery : undefined;
  // Never the chat's own page: a chat moves between pages, and only what the drawer allowed at the
  // moment of sending goes (K-1027 review). A resumed turn keeps what it was sent with.
  const sendPage = restored ? restored.page : options.context?.page ?? null;
  const sendSubject = restored ? restored.subject : options.context?.subject ?? null;
  const writer = store.writer(chatId, (threadId) => new ChatWriter(threadId));
  const conversation = store.conversation(chatId);
  const update = (turnId: string, change: (turn: TurnView) => TurnView) => store.update(chatId, turnId, change);
  const turnId = restored?.turnId ?? crypto.randomUUID();
  const setState = (state: DrawerState) => {
    if (blocksComposer(state)) store.patch(chatId, { phase: state });
    else if (state !== "ready") update(turnId, (turn) => ({ ...turn, error: state, running: false }));
  };
  if (options.replace) conversation.current = rewound(conversation.current);
  const askedConversation = restored?.messages ?? asked(conversation.current, questionText);
  conversation.current = askedConversation;
  if (restored) {
    store.patch(chatId, { restoring: false, phase: undefined });
    update(turnId, (turn) => ({ ...turn, running: true, stopped: false, error: null, resumeError: undefined, draft: "" }));
  } else store.patch(chatId, { recovery: {
    turnId, question: questionText, provider: useKey && saved ? saved.provider : "on_device",
    model: useKey && saved ? saved.model : ON_DEVICE_MODEL_NAME, messages: askedConversation,
    page: sendPage, subject: sendSubject, fields, origin, stepCount: 0, entries: [], serverEntries: {},
  }, question: "", turns: [...(options.replace ? chat.turns.slice(0, -1) : chat.turns), {
    id: turnId, question: questionText, steps: [], activity: [], draft: "", answer: "", checks: null,
    running: true, stopped: false, error: null, model: useKey && saved ? saved.model : ON_DEVICE_MODEL_NAME,
    asOf: null, mode: useKey ? "byok" : "on_device", limited: !useKey, saveFailed: options.saveNote,
    // The page it was asked on stays with the question, whatever page the chat moves to (K-1027).
    about: sendSubject?.title ?? null,
    context: { page: sendPage, subject: sendSubject },
  }] });
  const onEvent = (_id: string, event: ClientTurnEvent) => {
    if (event.type === "checkpoint") {
      const recovery = store.get(chatId)?.recovery;
      if (recovery) {
        const entries = [...(recovery.serverEntries[event.stage] ?? [])];
        entries[event.index] = event.entry;
        store.patch(chatId, { recovery: { ...recovery, serverEntries: { ...recovery.serverEntries, [event.stage]: entries } } });
      }
      return;
    }
    if (event.type === "step") {
      const recovery = store.get(chatId)?.recovery;
      if (recovery) store.patch(chatId, { recovery: { ...recovery, stepCount: Math.max(recovery.stepCount, event.step) } });
    }
    update(turnId, (turn) => {
      if (event.type === "reconnecting" || event.type === "reset") {
        return { ...turn, reconnecting: event.type === "reconnecting", draft: "" };
      }
      if (event.type === "activity") {
        const rows = turn.activity ?? [];
        const activity = rows.some((r) => r.id === event.activity.id)
          ? rows.map((r) => r.id === event.activity.id ? event.activity : r) : [...rows, event.activity];
        return { ...turn, activity, steps: activity.filter((r) => r.status !== "running").map((r) => (r.status === "failed" ? "Refused: " : "") + r.label + (r.reason ? " — " + r.reason : "")) };
      }
      if (event.type === "step") return { ...turn, reconnecting: false, draft: "", download: undefined };
      if (event.type === "text") return { ...turn, reconnecting: false, draft: turn.draft + event.text };
      if (event.type === "proposal") return { ...turn, proposals: [...(turn.proposals ?? []).filter(p => p.id !== event.id), event] };
      // A reconnect replays the turn, so a chart already on screen is replaced in place.
      if (event.type === "chart") {
        const held = turn.charts ?? [];
        return { ...turn, charts: held.some((c) => c.id === event.chart.id) ? held.map((c) => (c.id === event.chart.id ? event.chart : c)) : [...held, event.chart] };
      }
      if (event.type === "tool" && !turn.activity?.length) return { ...turn, steps: [...turn.steps, toolLine(event.name, event.ok)] };
      if (event.type === "done") {
        conversation.current = answered(conversation.current, event.answer);
        return { ...turn, running: false, answer: event.answer, draft: "", checks: event.checks, asOf: new Date().toISOString() };
      }
      return turn;
    });
  };
  store.enqueue(chatId, async (signal) => {
    const controller = { signal };
      if (useKey && saved) {
        const done: { value: { answer: string; checks: AssistantChecksView } | null } = { value: null };
        const outcome = await runAssistantTurn({
          checkpointId: turnId,
          checkpointBody: restored?.body,
          onCheckpointBody: (body) => {
            const recovery = store.get(chatId)?.recovery;
            if (recovery) store.patch(chatId, { recovery: { ...recovery, body } });
          },
          request: {
            provider: saved.provider,
            model: saved.model,
            messages: conversation.current,
            page: sendPage,
            subject: sendSubject,
          },
          key: saved.key,
          signal: controller.signal,
          onEvent: (event) => {
            if (event.type === "done") done.value = { answer: event.answer, checks: event.checks };
            onEvent(turnId, event);
          },
          runCode: async (code, handles) => {
            const { runInWorker } = await import("@/lib/assistant/sandbox/client");
            return runInWorker({ code, inputs: handles });
          },
        });
        
        if (outcome.status === "done") {
          store.patch(chatId, { recovery: undefined });
          // A done turn is saved to the reader's account; a failed save only adds one quiet line and
          // never takes the answer away. A stopped or failed turn is not saved at all.
          if (done.value && !store.get(chatId)?.hidden) {
            const finished = store.get(chatId)!.turns.find((t) => t.id === turnId)!;
            const record = { ...done.value, checks: { ...done.value.checks, ...(finished.charts?.length ? { charts: finished.charts } : {}) } };
            const ok = await writer.save(
              fetch,
              {
                subjectTitle: sendSubject?.title,
                question: questionText,
                answer: record.answer,
                checks: record.checks,
                steps: finished.steps,
                sources: sourcesFrom(record.answer, record.checks, origin),
                provider: saved.provider,
                model: saved.model,
                mode: "byok",
              },
              fields,
            );
            if (!ok) update(turnId, (turn) => ({ ...turn, saveFailed: true }));
            if (writer.threadId) {
              store.patch(chatId, { threadId: writer.threadId });
              const latest = store.get(chatId)!;
              if (latest.title !== undefined || latest.pinned !== undefined) await fetch("/api/assistant/threads/" + writer.threadId, {
                method: "PATCH", headers: { "content-type": "application/json" }, body: JSON.stringify({ title: latest.title, pinned: latest.pinned }),
              });
            }
          }
          return;
        }
        // The turn did not finish: take its question back out, so the next one alternates and Retry
        // adds the question once.
        conversation.current = withdrawn(conversation.current);
        if (outcome.status === "stopped") {
          update(turnId, (turn) => ({ ...turn, ...stoppedPatch() }));
          return;
        }
        const shown = outcome.error;
        store.patch(chatId, { recovery: undefined });
        if (blocksComposer(shown)) {
          update(turnId, (turn) => ({ ...turn, running: false }));
          setState(shown);
          return;
        }
        // A tool cap and a provider error belong to this turn: its own line, Try again, and a
        // composer that stays usable for the next question.
        update(turnId, (turn) => ({ ...turn, running: false, draft: "", error: shown }));
        setState("ready");
        return;
      }

      // A non-done turn takes its question back out. The loop emits a synthetic `done` for a
      // context or steps stop, so take that answer back first; the next turn (or Try again) then
      // adds the question once and the history never holds a dangling user message.
      const withdraw = (): void => {
        if (conversation.current[conversation.current.length - 1]?.role === "assistant") {
          conversation.current = conversation.current.slice(0, -1);
        }
        conversation.current = withdrawn(conversation.current);
      };

      // Chrome's built-in model runs in this browser. The loop is imported only on this path, and
      // only the reader's own click on Send, Try again, the suggestion, or Download may start its
      // one-time download.
      const history: OnDeviceHistoryMessage[] = askedConversation
        .slice(0, -1)
        .map((message) => ({ role: message.role, content: message.text }));
      let result: OnDeviceResult;
      try {
        const { runOnDeviceTurn } = await import("@/lib/assistant/onDevice");
        result = await runOnDeviceTurn(
          {
            question: questionText,
            checkpointId: turnId,
            checkpoint: restored?.entries,
            onCheckpoint: (entries) => {
              const recovery = store.get(chatId)?.recovery;
              if (recovery) store.patch(chatId, { recovery: { ...recovery, entries } });
            },
            history,
            previous: (options.replace || restored ? chat.turns.slice(0, -1) : chat.turns)
              .findLast(turn => turn.answer && turn.checks)?.checks?.subject,
            page: sendPage,
            subject: sendSubject,
            signal: controller.signal,
            allowDownload: fromClick,
          },
          {
            origin,
            onEvent: (event: OnDeviceEvent) => {
              if (event.type === "download") {
                // A turn that started "available" had nothing to download, even if Chrome fires
                // progress 0 and 1; a step has already replaced any earlier line (K-769).
                if (event.availability === "available") return;
                const loaded = Math.min(1, Math.max(0, event.loaded));
                update(turnId, (turn) =>
                  turn.steps.length > 0
                    ? turn
                    : { ...turn, download: loaded, availability: event.availability ?? turn.availability },
                );
                return;
              }
              // Step, tool, done, and error are the drawer's own event shapes, so one view draws both
              // modes and the answer travels through checkedAnswer/Sources unchanged.
              onEvent(turnId, event);
            },
          },
        );
      } catch {
        // A chunk that failed to load, or a loop that threw, must never leave the turn running. A
        // stopped controller is the reader's Stop: the streamed draft stays as the answer; anything
        // else is the browser's model failing.
        
        const wasAborted = controller.signal.aborted;
        if (restored && !wasAborted) {
          update(turnId, (turn) => ({ ...turn, running: false, resumeError: "Could not load the on-device model. Check your connection and retry." }));
          return;
        }
        withdraw();
        update(turnId, (turn) => ({
          ...turn,
          ...(wasAborted ? stoppedPatch() : { running: false, stopped: false }),
          download: undefined,
          ...(wasAborted ? {} : { draft: "", answer: "", checks: null }),
          outcome: wasAborted ? undefined : { line: ON_DEVICE_COPY.failed, action: "settings" },
        }));
        setState("ready");
        return;
      }
      

      if (savesTurn(result.status)) {
        store.patch(chatId, { recovery: undefined });
        const answer = result.answer ?? "";
        const checks = result.checks ?? EMPTY_CHECKS;
        const sources = onDeviceSources(answer, checks, result.sources, origin);
        // The loop emits its done event before it returns; keep the conversation whole even if a
        // future loop returns an answer without one, so the next turn still alternates.
        if (conversation.current[conversation.current.length - 1]?.role !== "assistant") {
          conversation.current = answered(conversation.current, answer);
        }
        update(turnId, (turn) => ({
          ...turn,
          running: false,
          download: undefined,
          availability: result.availability,
          answer,
          checks,
          draft: "",
          model: result.model,
          sources,
          asOf: new Date().toISOString(),
        }));
        if (store.get(chatId)?.hidden) return;
        const ok = await writer.save(
          fetch,
          {
            subjectTitle: sendSubject?.title,
            question: questionText,
            answer,
            checks,
            steps: result.steps,
            sources,
            provider: "on_device",
            model: result.model,
            mode: "on_device",
          },
          fields,
        );
        if (!ok) update(turnId, (turn) => ({ ...turn, saveFailed: true }));
        if (writer.threadId) {
              store.patch(chatId, { threadId: writer.threadId });
              const latest = store.get(chatId)!;
              if (latest.title !== undefined || latest.pinned !== undefined) await fetch("/api/assistant/threads/" + writer.threadId, {
                method: "PATCH", headers: { "content-type": "application/json" }, body: JSON.stringify({ title: latest.title, pinned: latest.pinned }),
              });
            }
        return;
      }

      // A non-done turn takes its question back out (the helper above also removes the loop's
      // synthetic `done` answer for a context or step stop), so the next turn or Try again adds it
      // once.
      withdraw();

      if (restored && result.status !== "aborted") {
        update(turnId, (turn) => ({ ...turn, running: false, resumeError:
          result.availability === "unavailable" || result.availability === "unsupported" ? "The on-device model is unavailable in this browser. Retry when it is ready."
          : result.stopped === "downloadable" ? "The on-device model needs to download. Retry to start the download."
          : "The on-device model could not resume this answer. Retry to continue from the saved step." }));
        return;
      }
      const shown = onDeviceOutcome(result);
      const aborted = shown.kind === "aborted";
      update(turnId, (turn) => ({
        ...turn,
        download: undefined,
        availability: result.availability,
        // A stop keeps the streamed draft on screen with the "Stopped." note; it is never saved.
        ...(aborted ? {} : { draft: "", answer: "", checks: null }),
        model: result.model,
        ...(aborted ? stoppedPatch() : { running: false, stopped: false }),
        error: shown.error,
        ...(shown.line ? { outcome: { line: shown.line, action: shown.action } } : {}),
      }));
      if (shown.state) {
        setState(shown.state);
        return;
      }
      // A cap, a budget, an invalid answer, a step limit, a download, or a failure belongs to this
      // turn: its own line and action, with a composer that stays usable for the next question.
      setState("ready");
  });
}

/** Called once by the root runner after hydration, or explicitly by Retry. */
export function resumeSavedTurn(store: AssistantStore, chatId: string, fromClick = false) {
  const chat = store.get(chatId)!;
  if (store.running(chatId)) return;
  const recovery = chat.recovery;
  if (!recovery) {
    store.patch(chatId, { restoring: false, turns: chat.turns.map((turn) => turn.running ? {
      ...turn, running: false, resumeError: "This older turn has no saved checkpoint. Retry to ask again.",
    } : turn) });
    return;
  }
  const saved = recovery.provider === "on_device" ? null : getKey();
  if (recovery.provider !== "on_device" && (!saved || saved.provider !== recovery.provider)) {
    store.patch(chatId, { restoring: false });
    store.update(chatId, recovery.turnId, (turn) => ({ ...turn, running: false,
      resumeError: "Your model key is missing. Add it in AI settings, then retry." }));
    return;
  }
  launchTurn(store, chatId, { question: recovery.question, saved: saved ? { ...saved, model: recovery.model } : null,
    useKey: recovery.provider !== "on_device", fromClick, fields: recovery.fields, origin: recovery.origin, resume: true });
}
