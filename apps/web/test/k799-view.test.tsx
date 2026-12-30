import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { DrawerView, type DrawerViewProps, type TurnView } from "@/components/assistant/DrawerView";
import { fullViewHref } from "@/lib/assistant/client/view";
import { AskButton } from "@/components/assistant/AskButton";
import { ResizeHandles } from "@/components/assistant/ResizeHandles";
import { ToolActivity, activityRows, type Activity } from "@/lib/assistant/activity";
const turn: TurnView = { id: "turn", question: "Who opposed HB 1960?", steps: [], draft: "", answer: "", checks: null,
  running: true, stopped: false, error: null, model: "model", asOf: null };
const props: DrawerViewProps = { id: "ask", state: "ready", turns: [turn], question: "", suggestion: null,
  busy: true, signInHref: "/sign-in", onQuestion() {}, onSubmit() {}, onStop() {}, onClose() {}, onRetry() {} };
const draw = (over: Partial<DrawerViewProps> = {}) => renderToStaticMarkup(<DrawerView {...props} {...over} />);
const activity = new ToolActivity({ type: "bill", id: "bill", title: "HB 1960" });
describe("specific step labels", () => {
  it("names bills, versions, roll calls and search words and resolves version labels", () => {
    activity.remember({ bill_id: "bill", identifier: "HB 1960", versions: [{ version_id: "version", label: "engrossed" }],
      roll_calls: [{ vote_id: "vote", chamber: "House" }] });
    expect(activity.describe("get_bill", { bill_id: "bill" }, "1").label).toBe("Read HB 1960");
    expect(activity.args("get_bill_text", { bill_id: "bill", version_id: "engrossed" })).toEqual({ bill_id: "bill", version_id: "version" });
    expect(activity.describe("get_bill_text", { bill_id: "bill", version_id: "version" }, "2")).toMatchObject({
      label: "Read the text of HB 1960 (engrossed)", active: "Reading the text of HB 1960 (engrossed)...",
    });
    expect(activity.describe("get_vote", { vote_id: "vote" }, "3").label).toBe("Looked up the House vote on HB 1960");
    expect(activity.describe("search_bills", { query: "renewable energy" }, "4").label).toBe("Searched bills for 'renewable energy'");
  });
  it("collapses consecutive identical steps with a count", () => {
    const row = { ...activity.describe("get_bill_text", { bill_id: "bill", version_id: "version" }, "1"), status: "done" as const };
    const rows = [row, { ...row, id: "2" }, { ...row, id: "3" }];
    expect(activityRows(rows)).toMatchObject([{ count: 3 }]);
    expect(draw({ turns: [{ ...turn, activity: rows, running: false, answer: "Done" }] })).toContain("(engrossed) x3");
  });
  it("shows the last six steps, one live indicator and the failure reason, then collapses all", () => {
    const rows: Activity[] = Array.from({ length: 9 }, (_, i) => ({ id: String(i), label: "Read bill " + i, active: "Reading bill " + i + "...",
      status: i === 8 ? "running" : i === 7 ? "failed" : "done", ...(i === 7 ? { reason: "Text unavailable" } : {}) }));
    const html = draw({ turns: [{ ...turn, activity: rows, draft: "Unfinished answer" }] });
    expect(html).toContain("3 earlier steps");
    expect(html.match(/class="ask-step"/g)).toHaveLength(6);
    expect(html.match(/class="ask-spinner"/g)).toHaveLength(1);
    expect(html).toContain("Reading bill 8...");
    expect(html).toContain("Text unavailable");
    expect(html).not.toContain("Unfinished answer");
    expect(html).not.toContain("<details");
    const done = draw({ busy: false, turns: [{ ...turn, running: false, answer: "Done", activity: rows.map((r) => ({ ...r, status: "done" })) }] });
    expect(done).toContain("Worked through 9 steps");
    expect(done.match(/class="ask-step"/g)).toHaveLength(9);
    expect(done).not.toContain("ask-spinner");
    expect(done).not.toMatch(/<details[^>]* open/);
  });
});
describe("full view and centered controls", () => {
  it("links the expand button to the current chat, and full view omits close and expand", () => {
    expect(fullViewHref("chat-1")).toBe("/assistant/chat-1");
    expect(fullViewHref("chat-1", { page: "/bills", subject: null })).toBe("/assistant/chat-1?page=%2Fbills");
    expect(draw({ fullHref: fullViewHref("chat-1", { page: "/bills", subject: null }) })).toMatch(/href="\/assistant\/chat-1\?page=%2Fbills"/);
    expect(draw({ fullHref: "/assistant/chat-1" })).toContain('aria-label="Open full view"');
    const full = draw({ fullPage: true });
    expect(full).not.toContain('aria-label="Open full view"');
    expect(full).not.toContain("ask-close");
    expect(full).not.toContain("ask-page-chip");
  });
  it("uses the shared square for all dialog icon controls including resize", () => {
    const html = draw({ signedIn: true, listShown: true, onToggleList() {}, fullHref: "/assistant/chat-1",
      subject: { type: "bill", id: "bill", title: "HB 1960" }, busy: false,
      list: { status: "ready", threads: [{ id: "chat", title: "Chat", updatedAt: "", messageCount: 2, workspaceId: null }], next: null, nearCap: false },
      turns: [{ ...turn, running: false, answer: "Done" }] });
    const controls = [...html.matchAll(/<button\b[^>]*>[\s\S]*?<\/button>/g)].map((m) => m[0])
      .filter((s) => s.includes("<svg") && /aria-label=/.test(s.split(">")[0]!));
    expect(controls.length).toBeGreaterThanOrEqual(8);
    for (const control of controls) expect(control.split(">")[0]).toContain("ask-icon-button");
    const handles = renderToStaticMarkup(<ResizeHandles sizing={{ size: { width: 800, height: 600 }, style: {}, change() {} }} />);
    // K-802: the handles are invisible edge strips, never icon squares drawn over the dialog.
    expect(handles).not.toContain("ask-icon-button");
    expect(handles).not.toContain("<svg");
    expect(handles.match(/role="separator"/g)).toHaveLength(3);
    expect(handles.match(/tabindex="0"/g)).toHaveLength(3);
    expect(handles).toContain('aria-valuenow="800"');
  });
  it("shows working and answer-ready button states and recovery failure Retry", () => {
    const button = (status: "working" | "ready") => renderToStaticMarkup(<AskButton status={status} onClick={() => {}} open={false} controls="ask" />);
    expect(button("working")).toContain('aria-label="Ask Kestrel, working"');
    expect(button("working")).toContain("ask-spinner");
    expect(button("ready")).toContain('aria-label="Ask Kestrel, answer ready"');
    expect(button("ready")).toContain("ask-ready-dot");
    const reload = draw({ busy: false, turns: [{ ...turn, running: false, stopped: false, resumeError: "Your model key is missing.", draft: "Partial" }] });
    expect(reload).toContain("Your model key is missing.");
    expect(reload).not.toContain("Stopped when the page reloaded");
    expect(reload).toContain(">Retry<");
    expect(reload).toContain("Partial");
    expect(reload).not.toContain("ask-spinner");
    const waiting = draw({ queued: true });
    expect(waiting).toContain("Waiting for another answer to finish");
    expect(waiting).not.toContain("ask-spinner");
  });
});

it("swaps round Send and Stop icons in the same fixed slot with accessible labels", () => {
  const send = draw({ busy: false, question: "Ask a question" });
  const stop = draw({ busy: true, question: "" });
  const disabled = draw({ busy: false, question: "" });
  const control = (html: string) => html.match(/<button[^>]*class="[^"]*ask-send[^"]*"[^>]*>[\s\S]*?<\/button>/)?.[0] ?? "";
  expect(control(send)).toContain('aria-label="Send"');
  expect(control(send)).toContain('<svg');
  expect(control(send)).not.toMatch(/>Send</);
  expect(control(stop)).toContain('aria-label="Stop"');
  expect(control(stop)).toContain('fill="currentColor"');
  expect(control(stop)).not.toMatch(/>Stop</);
  expect(control(disabled)).toContain('disabled=""');
  expect(control(disabled)).toContain('aria-label="Send"');
  for (const html of [send, stop, disabled]) expect(html.match(/class="btn primary ask-icon-button ask-send"/g)).toHaveLength(1);
});
