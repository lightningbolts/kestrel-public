// K-743: Rename saves on Enter and cancels on Esc, Delete and Delete all ask first, nearCap warns
// above the list, the empty and error states are one line each, a workspace page sends its id, and
// the signed-out drawer has no list button.
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { ChatsList } from "@/components/assistant/ChatsList";
import { DrawerView, type TurnView } from "@/components/assistant/DrawerView";
import { ASK_COPY, CHAT_COPY } from "@/lib/assistant/client/copy";
import { CHATS_INITIAL, chatTitle, chatsReducer } from "@/lib/assistant/client/chats";
import { workspaceFields, type ThreadListState } from "@/lib/assistant/client/history";

const thread = {
  id: "11111111-1111-4111-8111-111111111111",
  title: "How did HB 1000 vote?",
  updatedAt: "2026-12-11T10:00:00.000Z",
  messageCount: 2,
  workspaceId: null,
};

const ready = (over: Partial<ThreadListState> = {}): ThreadListState => ({
  status: "ready",
  threads: [thread],
  next: null,
  nearCap: false,
  ...over,
});

function list(state: ThreadListState) {
  return renderToStaticMarkup(
    <ChatsList
      state={state}
      onNew={() => undefined}
      onChoose={() => undefined}
      onMore={() => undefined}
      onRetry={() => undefined}
      onRename={async () => true}
      onDelete={async () => true}
      onDeleteAll={async () => true}
    />,
  );
}

describe("renaming in place", () => {
  it("saves a trimmed 1 to 120 character name on Enter and cancels on Esc", () => {
    let ui = chatsReducer(CHATS_INITIAL, { type: "start-rename", id: thread.id, title: thread.title });
    expect(ui.editing).toEqual({ id: thread.id, value: thread.title });

    ui = chatsReducer(ui, { type: "edit", value: "  A shorter name  " });
    ui = chatsReducer(ui, { type: "commit-rename" });
    expect(ui.editing).toBeNull();

    ui = chatsReducer(ui, { type: "start-rename", id: thread.id, title: thread.title });
    ui = chatsReducer(ui, { type: "cancel-rename" });
    expect(ui.editing).toBeNull();
  });

  it("keeps an empty or over-long name in the field", () => {
    const editing = chatsReducer(CHATS_INITIAL, { type: "start-rename", id: thread.id, title: thread.title });
    expect(chatsReducer(chatsReducer(editing, { type: "edit", value: "   " }), { type: "commit-rename" }).editing).not.toBeNull();
    expect(
      chatsReducer(chatsReducer(editing, { type: "edit", value: "a".repeat(121) }), { type: "commit-rename" }).editing,
    ).not.toBeNull();
    expect(chatTitle("  A shorter name  ")).toBe("A shorter name");
    expect(chatTitle("")).toBeNull();
    expect(chatTitle("a".repeat(121))).toBeNull();
  });
});

describe("deleting asks first", () => {
  it("opens one confirm for a row and one for all, and Esc cancels either", () => {
    let ui = chatsReducer(CHATS_INITIAL, { type: "ask-delete", id: thread.id, title: thread.title });
    expect(ui.confirm).toEqual({ kind: "one", id: thread.id, title: thread.title });
    expect(chatsReducer(ui, { type: "cancel-confirm" }).confirm).toBeNull();

    ui = chatsReducer(CHATS_INITIAL, { type: "ask-delete-all" });
    expect(ui.confirm).toEqual({ kind: "all" });
    expect(chatsReducer(ui, { type: "cancel-confirm" }).confirm).toBeNull();
  });

  it("clears the confirm and the edit when the delete finishes", () => {
    const ui = chatsReducer(
      { ...CHATS_INITIAL, editing: { id: thread.id, value: "x" }, confirm: { kind: "all" }, busy: true },
      { type: "done" },
    );
    expect(ui).toEqual({ editing: null, confirm: null, note: null, busy: false });
  });
});

describe("the list's states", () => {
  it("warns above the list near the cap", () => {
    const html = list(ready({ nearCap: true }));
    expect(html).toContain(CHAT_COPY.near_cap);
    expect(html.indexOf(CHAT_COPY.near_cap)).toBeLessThan(html.indexOf(thread.title));
  });

  it("says one plain line when there are no chats", () => {
    const html = list(ready({ threads: [] }));
    expect(html).toContain(CHAT_COPY.empty);
  });

  it("shows one line and Try again when the list fails", () => {
    const html = list(ready({ status: "error", threads: [] }));
    expect(html).toContain(CHAT_COPY.error);
    expect(html).toContain(`>${CHAT_COPY.retry}</button>`);
  });

  it("offers New chat, Rename, Delete, and Delete all", () => {
    const html = list(ready());
    for (const line of [CHAT_COPY.new_chat, CHAT_COPY.rename, CHAT_COPY.delete, CHAT_COPY.delete_all]) {
      expect(html).toContain(line);
    }
  });
});

describe("the drawer header and a workspace page", () => {
  const turn: TurnView = {
    id: "t1",
    question: "How did HB 1000 vote?",
    steps: [],
    draft: "",
    answer: "It passed.",
    checks: null,
    running: false,
    stopped: false,
    error: null,
    model: "claude-haiku-5-5",
    asOf: "2026-12-11T10:00:00.000Z",
    saveFailed: true,
  };

  function draw(over: Record<string, unknown>) {
    return renderToStaticMarkup(
      <DrawerView
        id="ask-kestrel-drawer"
        state="ready"
        turns={[turn]}
        question=""
        suggestion={null}
        busy={false}
        signInHref="/sign-in"
        origin="https://kestrel.test"
        onQuestion={() => undefined}
        onSubmit={() => undefined}
        onStop={() => undefined}
        onClose={() => undefined}
        onRetry={() => undefined}
        {...over}
      />,
    );
  }

  it("shows no list button when signed out", () => {
    const html = draw({ signedIn: false });
    expect(html).not.toContain(CHAT_COPY.chats);
  });

  it("toggles the saved-chats sidebar from the header when signed in (K-795)", () => {
    const closed = draw({ signedIn: true, onToggleList: () => undefined, list: ready(), listShown: false });
    expect(closed).toContain('aria-expanded="false"');
    expect(closed).toContain('aria-controls="ask-kestrel-drawer-chats"');
    expect(closed).not.toContain(`>${CHAT_COPY.chats}</button>`);
    expect(closed).toContain(ASK_COPY.title);

    const open = draw({ signedIn: true, onToggleList: () => undefined, list: ready(), listShown: true });
    expect(open).toContain('aria-expanded="true"');
    expect(open).toContain(CHAT_COPY.new_chat);
    expect(open).toContain("<h2");
    expect(open).toContain(ASK_COPY.title);
    expect(open).not.toContain(`>${CHAT_COPY.back}</button>`);
  });

  it("shows one quiet line when a turn could not be saved", () => {
    expect(draw({})).toContain(CHAT_COPY.save_failed);
  });

  it("sends the workspace id on a workspace page and nothing on a public page", () => {
    const ws = "22222222-2222-4222-8222-222222222222";
    const read = (name: "workspaceId" | "clientId") => (name === "workspaceId" ? ws : null);
    expect(workspaceFields(`/w/firm/bills`, read)).toEqual({ workspaceId: ws, clientId: null });
    expect(workspaceFields("/bills", read)).toEqual({ workspaceId: null, clientId: null });
    expect(workspaceFields("/w", read)).toEqual({ workspaceId: null, clientId: null });
  });
});
