"use client";
// The Ask Kestrel dialog's pure view (K-737, K-795): a narrow saved-chats sidebar and the
// conversation beside it. The header holds the sidebar toggle, the title, and an icon close; the
// conversation scrolls with the page suggestion near its bottom; the composer stays pinned. Every
// state renders on the server in a test, so there are no effects or fetches here.
import { useEffect, useRef, useState } from "react";
import { AssistantPreview } from "./AssistantPreview";
import { MenuSelect } from "@/components/MenuSelect";
import Link from "next/link";
import { activityRows, type Activity } from "@/lib/assistant/activity";
import { LocalTime } from "@/components/LocalTime";
import { Markdown } from "@/components/Markdown";
import { ChatChartView } from "@/components/assistant/ChatChart";
import type { ChatChart } from "@/lib/assistant/chart";
import { ASK_DRAFT_COPY } from "@/lib/assistant/client/ask-draft-copy";
import { ASK_COPY, CHAT_COPY, ON_DEVICE_COPY, fill } from "@/lib/assistant/client/copy";
import { DIALOG_COPY } from "@/lib/assistant/client/dialog-copy";
import { readableDates } from "@/lib/assistant/client/dates";
import { PAGE_COPY } from "@/lib/assistant/client/page-copy";
import { PICKER_COPY } from "@/lib/assistant/client/picker-copy";
import { PROPOSAL_COPY } from "@/lib/assistant/client/proposal-copy";
import { prefersReducedMotion, useIsoLayoutEffect } from "@/lib/assistant/client/anchor";
import { atBottom, showJump } from "@/lib/assistant/client/scroll";
import { checkedAnswer, streamingAnswer, checksLines, sourcesFrom, stepRows, stepsSummary } from "@/lib/assistant/client/view";
import type { Availability } from "@/lib/ai/client/onDevice";
import type { OnDeviceAction } from "@/lib/assistant/client/onDeviceView";
import type { AssistantChecksView, ProposalItemView, ProposalView } from "@/lib/assistant/client/turn";
import type { ProposalResult } from "@/lib/assistant/client/proposalActions";
import type { ThreadListState, ThreadSearchResult } from "@/lib/assistant/client/history";
import type { PageSubject } from "@/lib/assistant/client/suggestion";
import { ActionCard } from "./ActionCard";
import { ChatIcon } from "./ChatIcon";
import { ChatsList, ChatSlot, type ChatsListProps } from "./ChatsList";
import { CodeBlock, CopyAnswer } from "./CopyButton";
import { ShortcutsHelp } from "./ShortcutsHelp";

export type DrawerState = "ready" | "probing" | import("@/lib/assistant/client/turn").TurnErrorKind;

/** Which model the next turn runs on: the reader's saved key or Chrome's built-in model (K-769). */
export type ModelChoice = "key" | "on_device";

export type TurnView = {
  id: string;
  question: string;
  steps: string[];
  activity?: Activity[];
  resumeError?: string;
  draft: string;
  answer: string;
  checks: AssistantChecksView | null;
  reconnecting?: boolean;
  running: boolean;
  stopped: boolean;
  error: DrawerState | null;
  model: string;
  asOf: string | null;
  /** A past turn's stored Sources; a live turn derives its own from the answer and checks. */
  sources?: { href: string; label: string }[];
  /** The one quiet line when this finished turn could not be saved. */
  saveFailed?: boolean;
  /** The charts drawn this turn (K-1071); a past turn holds them in its checks. */
  charts?: ChatChart[];
  /** The action cards the model proposed this turn (K-739). */
  proposals?: ProposalView[];
  /** "byok" for the reader's own key; "on_device" for Chrome's built-in model (K-766). */
  mode?: "byok" | "on_device";
  /** True for an on-device turn, which always says it is limited. */
  limited?: boolean;
  /** Chrome's model download, 0 to 1, while it arrives. */
  download?: number;
  /** What the browser reported when the turn started; an "available" turn has no download line. */
  availability?: Availability;
  /** The one plain line and action a non-done on-device turn leaves. */
  outcome?: { line: string; action: OnDeviceAction | null };
  /** The page subject's title the question was asked with, null for none (K-1027). */
  about?: string | null;
  /** The page context it was sent with, for Regenerate (K-1027 review). */
  context?: { page: string | null; subject: PageSubject | null };
};

export type DrawerViewProps = {
  fullPage?: boolean;
  fullHref?: string;
  onExpand?: () => void;
  queued?: boolean;
  id: string;
  state: DrawerState;
  turns: TurnView[];
  question: string;
  suggestion: string | null;
  busy: boolean;
  signInHref: string;
  origin?: string;
  signedIn?: boolean;
  /** The saved-chats sidebar is open. */
  listShown?: boolean;
  overlay?: boolean;
  /** The sidebar is playing its close animation; the grid keeps its column until it ends. */
  sidebarClosing?: boolean;
  list?: ThreadListState;
  /** The chat open in the conversation, marked current in the sidebar (K-795). */
  conversationId?: string;
  activeThreadId?: string | null;
  onToggleList?: () => void;
  onSidebarEnd?: () => void;
  onNewThread?: () => void;
  onChooseThread?: (id: string) => void;
  onMoreThreads?: () => void;
  onRetryThreads?: () => void;
  onRenameThread?: (id: string, title: string) => Promise<boolean>;
  onDeleteThread?: (id: string) => Promise<boolean>;
  onDeleteAllThreads?: () => Promise<boolean>;
  /** Pin or unpin one chat (K-798). */
  onPinThread?: (id: string, pinned: boolean) => Promise<boolean>;
  /** Search the reader's chats (K-798). */
  onSearchThreads?: (query: string) => Promise<ThreadSearchResult[]>;
  /** The row left the list now, before its DELETE is sent (K-798). */
  onDeleteThreadStart?: (id: string) => void;
  /** Undo put a deleted row back; reopen it when it was the open chat (K-798). */
  onUndoDeleteThread?: (id: string, wasOpen: boolean) => void;
  onQuestion: (value: string) => void;
  /** The last finished turn may run again, replacing its saved pair (K-798). */
  onRegenerate?: () => void;
  /** The last question may go back to the composer for an edit and resend (K-798). */
  onEdit?: () => void;
  /** The composer is in edit mode; its note row says so (K-798). */
  editing?: boolean;
  onCancelEdit?: () => void;
  /** Download the whole chat as Markdown from the title menu. */
  onExport?: () => void;
  exportDisabled?: boolean;
  /** The shortcuts popover beside Close (K-798). */
  helpOpen?: boolean;
  onToggleHelp?: () => void;
  onCloseHelp?: () => void;
  /** The page the dialog opened on, or null on a page with no subject (K-796). */
  subject?: PageSubject | null;
  /** The reader removed the chip: its row stays reserved and the chip fades out (K-796). */
  subjectRemoved?: boolean;
  onRemoveSubject?: () => void;
  /** The model picker, shown only when a saved key and Chrome's model both exist (K-769). */
  modelPicker?: { choice: ModelChoice; keyLabel: string; onChange: (choice: ModelChoice) => void } | null;
  /** `fromClick` is true only for the reader's own Send, including the page suggestion. */
  onSubmit: (text?: string, fromClick?: boolean) => void;
  onStop: () => void;
  onClose: () => void;
  /** At 768 px and below: keep the chat in a small bar at the bottom (K-1027). */
  onMinimize?: () => void;
  onRetry: () => void;
  /** Re-send one question with a click, so Chrome may start the one-time download (K-766). */
  onDownloadQuestion?: (question: string) => void;
  onRunProposal?: (item: ProposalItemView) => Promise<ProposalResult>;
  /** `dropPositions` is the count of positions the reader confirmed the Undo deletes (K-912). */
  onUndoProposal?: (item: ProposalItemView, dropPositions?: string) => Promise<ProposalResult>;
  onDismissProposal?: (turnId: string, cardId: string) => void;
};

const BLOCKED: ReadonlySet<DrawerState> = new Set(["probing", "signed_out", "no_model", "daily_limit"]);

/** One plain line and one action for each state. */
function StateLine({
  state,
  signInHref,
  onClose,
  onRetry,
}: {
  state: DrawerState;
  signInHref: string;
  onClose: () => void;
  onRetry: () => void;
}) {
  if (state === "ready" || state === "probing") return null;
  if (state === "signed_out") {
    return (
      <p className="ask-state" role="status">
        <span>{ASK_COPY.signed_out}</span>{" "}
        <a className="btn link" href={signInHref}>
          {ASK_COPY.signed_out_action}
        </a>
      </p>
    );
  }
  if (state === "no_model") {
    return (
      <p className="ask-state" role="status">
        <span>{ASK_COPY.no_model}</span>{" "}
        <a className="btn link" href="/account/ai">
          {ASK_COPY.no_model_action}
        </a>
      </p>
    );
  }
  if (state !== "daily_limit" && state !== "tool_cap") {
    return (
      <p className="ask-state" role="status">
        <span>{state in ASK_DRAFT_COPY ? ASK_DRAFT_COPY[state as keyof typeof ASK_DRAFT_COPY] : ASK_COPY[state as keyof typeof ASK_COPY]}</span>{" "}
        <button type="button" className="btn link" onClick={onRetry}>
          {ASK_COPY.provider_error_action}
        </button>
      </p>
    );
  }
  const line = state === "daily_limit" ? ASK_COPY.daily_limit : ASK_COPY.tool_cap;
  const action = state === "daily_limit" ? ASK_COPY.daily_limit_action : ASK_COPY.tool_cap_action;
  return (
    <p className="ask-state" role="status">
      <span>{line}</span>{" "}
      <button type="button" className="btn link" onClick={onClose}>
        {action}
      </button>
    </p>
  );
}

function Checks({ checks }: { checks: AssistantChecksView | null }) {
  const lines = checksLines(checks);
  if (lines.length === 0) return null;
  return (
    <div className="ask-checks">
      <p className="note">{ASK_COPY.checks_heading}</p>
      <ul className="note">
        {lines.map((line) => (
          <li key={line}>{line}</li>
        ))}
      </ul>
    </div>
  );
}

function OutcomeLine({
  turn,
  onRetry,
  onDownloadQuestion,
}: {
  turn: TurnView;
  onRetry: () => void;
  onDownloadQuestion?: (question: string) => void;
}) {
  if (!turn.outcome) return null;
  return (
    <p className="note ask-outcome" role="status">
      <span>{turn.outcome.line}</span>{" "}
      {turn.outcome.action === "settings" ? (
        <a className="btn link" href="/account/ai">
          {ASK_COPY.no_model_action}
        </a>
      ) : turn.outcome.action === "try_again" ? (
        <button type="button" className="btn link" onClick={onRetry}>
          {ASK_COPY.provider_error_action}
        </button>
      ) : turn.outcome.action === "download" ? (
        <button type="button" className="btn link" onClick={() => onDownloadQuestion?.(turn.question)}>
          {ON_DEVICE_COPY.download}
        </button>
      ) : null}
    </p>
  );
}

function Spinner() {
  return (
    <svg className="ask-spinner" viewBox="0 0 16 16" width={12} height={12} fill="none" aria-hidden="true">
      <circle cx="8" cy="8" r="5.5" stroke="currentColor" strokeWidth="2" opacity="0.25" />
      <path d="M8 2.5a5.5 5.5 0 0 1 5.5 5.5" stroke="currentColor" strokeWidth="2" strokeLinecap="round" />
    </svg>
  );
}

/** Keep the metadata slot in place while the answer arrives. */
function StatusSlot({ turn, sources }: { turn: TurnView; sources: { href: string; label: string }[] }) {
  return (
    <div className="ask-status" data-running={turn.running ? "" : undefined}>
      <div className="ask-status-done" inert={turn.running} aria-hidden={turn.running ? true : undefined}>
        {turn.mode === "on_device" && turn.model ? (
          <p className="note ask-meta">
            <span>{ASK_COPY.model}: {turn.model}</span>
            {turn.limited ? <span className="ask-limited" title={ON_DEVICE_COPY.limited}>{DIALOG_COPY.limited}</span> : null}
            {turn.asOf ? <span>{ASK_COPY.as_of} <LocalTime at={turn.asOf} short /></span> : null}
          </p>
        ) : turn.asOf ? (
          <p className="note ask-meta">
            <span>{ASK_COPY.model}: {turn.model}</span>
            <span>{ASK_COPY.as_of} <LocalTime at={turn.asOf} short /></span>
          </p>
        ) : null}
        {sources.length > 0 ? (
          <details className="ask-sources">
            <summary>{fill(ASK_DRAFT_COPY.sourceCount, { count: sources.length })}</summary>
            <ul>
              {sources.map((source) => (
                <li key={source.href}>
                  <a href={source.href}>{source.label}</a>
                </li>
              ))}
            </ul>
          </details>
        ) : null}
      </div>
    </div>
  );
}

/** The quiet line over a question: the page it was asked on, when that changed (K-1027). */
export function turnPageLine(turns: TurnView[], index: number): string | null {
  const turn = turns[index];
  if (!turn || turn.about === undefined) return null;
  const before = index > 0 ? turns[index - 1]!.about : null;
  if (index > 0 && (before === undefined || before === turn.about)) return null;
  if (index === 0 && turn.about === null) return null;
  return turn.about === null ? PAGE_COPY.asked_none : fill(PAGE_COPY.asked, { title: turn.about });
}

/** True once the chat's page is not the one its last question was asked on. */
export function pageMoved(turns: TurnView[], title: string): boolean {
  const last = turns.at(-1);
  return Boolean(last && last.about !== undefined && last.about !== title);
}

function MinimizeIcon() {
  return (
    <svg viewBox="0 0 16 16" width={18} height={18} fill="none" stroke="currentColor" strokeWidth={1.6} strokeLinecap="round" aria-hidden="true">
      <path d="M4 12h8" />
    </svg>
  );
}

function Turn({
  turn,
  pageLine,
  last,
  busy,
  origin,
  signInHref,
  onClose,
  onRetry,
  onDownloadQuestion,
  onRunProposal,
  onUndoProposal,
  onDismissProposal,
  onRegenerate,
  onEdit,
}: {
  turn: TurnView;
  /** Says which page the question was asked on, where it differs from the question before. */
  pageLine?: string | null;
  last: boolean;
  busy: boolean;
  origin: string;
  signInHref: string;
  onClose: () => void;
  onRetry: () => void;
  onDownloadQuestion?: (question: string) => void;
  onRunProposal?: (item: ProposalItemView) => Promise<ProposalResult>;
  /** `dropPositions` is the count of positions the reader confirmed the Undo deletes (K-912). */
  onUndoProposal?: (item: ProposalItemView, dropPositions?: string) => Promise<ProposalResult>;
  onDismissProposal?: (turnId: string, cardId: string) => void;
  onRegenerate?: () => void;
  onEdit?: () => void;
}) {
  const citations = sourcesFrom(turn.answer, turn.checks, origin);
  const sources = turn.sources ? sourcesFrom(turn.answer, turn.checks, origin, turn.sources) : citations;
  const charts = turn.charts ?? turn.checks?.charts;
  const response = useRef<HTMLDivElement>(null);
  const reserved = useRef(0);
  useIsoLayoutEffect(() => {
    if (turn.running && response.current) reserved.current = Math.max(reserved.current, response.current.getBoundingClientRect().height);
  }, [turn.running, turn.activity, turn.steps]);
  const rows = turn.activity?.length ? activityRows(turn.activity) : stepRows(turn.steps).map((row, index) => ({
    id: String(index), label: row.text, active: row.text, status: row.kind === "refused" ? "failed" as const : "done" as const, count: 1, reason: undefined,
  }));
  const hasCurrent = rows.some((row) => row.status === "running");
  // The steps occupy the same space beside a streamed answer and its final version.
  const writing = Boolean(turn.draft) && !hasCurrent;
  const working = turn.running && !writing;
  const live = working && !turn.outcome?.line;
  const visibleRows = working ? rows.slice(-(live && !hasCurrent ? 5 : 6)) : rows;
  const stepList = <>{working && rows.length > visibleRows.length ? <p className="note">{rows.length - visibleRows.length} earlier steps</p> : null}
    <ol className="ask-steps">{visibleRows.map((row) => <li className="ask-step" key={row.id} data-kind={row.status}>
      {row.status === "running" && live ? <Spinner /> : <ChatIcon name={row.status === "failed" ? "warning" : "check"} />}
      <span>{row.status === "running" ? row.active : row.label}{row.count > 1 ? " x" + row.count : ""}{row.reason ? ": " + row.reason : ""}</span>
    </li>)}
    {live && turn.reconnecting ? <li className="ask-step"><Spinner /><span>{ASK_DRAFT_COPY.reconnecting}</span></li> : live && !hasCurrent ? <li className="ask-step"><Spinner /><span>{rows.length ? "Writing answer..." : ASK_COPY.working}</span></li> : null}
    </ol></>;

  const finished = !turn.running && Boolean(turn.answer);
  return (
    <li className="ask-turn">
      {pageLine ? <p className="note ask-turn-page">{pageLine}</p> : null}
      <div className="ask-user">
        <p className="ask-question">{turn.question}</p>
      </div>
      <div ref={response} className="ask-response" style={{ minHeight: reserved.current || undefined }}>
      {working ? <div className="ask-working" role="status" aria-label="Working">{stepList}</div> : rows.length ? (
        <details className="ask-worked"><summary className="ask-worked-summary">{stepsSummary(turn.activity?.length ?? rows.length, false)}</summary>{stepList}</details>
      ) : null}
      {turn.download !== undefined && turn.availability !== "available" ? (
        <>
          <p className="note ask-download" role="status">
            {fill(ON_DEVICE_COPY.download_progress, {
              percent: Math.min(100, Math.max(0, Math.round(turn.download * 100))),
            })}
          </p>
          <span
            className="ask-download-bar"
            aria-hidden="true"
            style={{ transform: `scaleX(${Math.min(1, Math.max(0, turn.download))})` }}
          />
        </>
      ) : null}
      {turn.error ? (
        <StateLine state={turn.error} signInHref={signInHref} onClose={onClose} onRetry={onRetry} />
      ) : null}
      {turn.stopped ? <p className="note ask-stopped">{ASK_COPY.stopped}</p> : null}
      {turn.resumeError ? <p className="note" role="status">{turn.resumeError} <button className="btn link" onClick={onRetry}>Retry</button></p> : null}
      <OutcomeLine turn={turn} onRetry={onRetry} onDownloadQuestion={onDownloadQuestion} />
      {turn.saveFailed ? <p className="note ask-save-note">{CHAT_COPY.save_failed}</p> : null}
      {charts?.map((chart) => <ChatChartView key={chart.id} chart={chart} />)}
      <div className="ask-answer" aria-live={turn.running && !turn.answer ? "polite" : undefined}>
        {finished || (turn.draft && !(turn.running && hasCurrent)) ? (
          <Markdown
            source={readableDates(finished ? checkedAnswer(turn.answer, turn.checks, origin) : streamingAnswer(turn.draft))}
            allowedLinks={new Set(finished ? citations.map(s => s.href) : [])}
            numericColumns
            className="ask-answer-md"
            renderCode={(code) => <CodeBlock code={code} />}
          />
        ) : null}
      </div>
      </div>
      <Checks checks={turn.checks} />
      <StatusSlot turn={turn} sources={sources} />
      <div className="ask-turn-actions">
        {finished ? <CopyAnswer text={turn.answer} /> : null}
        {finished && last && !busy ? (
          <>
            <button type="button" className="ask-icon ask-icon-button" aria-label={DIALOG_COPY.regenerate}
              title={DIALOG_COPY.regenerate} onClick={onRegenerate}>
              <ChatIcon name="retry" />
            </button>
            <button type="button" className="ask-icon ask-icon-button" aria-label={DIALOG_COPY.edit} title={DIALOG_COPY.edit} onClick={onEdit}>
              <ChatIcon name="edit" />
            </button>
          </>
        ) : null}
      </div>
      {turn.proposals?.map((card) => (
        <ActionCard
          key={card.id}
          card={card}
          onRun={onRunProposal ?? (async () => ({ ok: false, message: PROPOSAL_COPY.failed }))}
          onUndo={onUndoProposal ?? (async () => ({ ok: false, message: PROPOSAL_COPY.failed }))}
          onDismiss={() => onDismissProposal?.(turn.id, card.id)}
        />
      ))}
    </li>
  );
}

function ToggleIcon() {
  return (
    <svg viewBox="0 0 16 16" width={18} height={18} fill="none" stroke="currentColor" strokeWidth={1.6} strokeLinecap="round" aria-hidden="true">
      <path d="M2 2.5h12v11H2zM6 3v10" />
    </svg>
  );
}

function CloseIcon() {
  return (
    <svg viewBox="0 0 16 16" width={18} height={18} fill="none" stroke="currentColor" strokeWidth={1.6} strokeLinecap="round" aria-hidden="true">
      <path d="m4 4 8 8M12 4l-8 8" />
    </svg>
  );
}

/** The Export button uses the same download mark at every width. */
function DownloadIcon() {
  return (
    <svg
      className="ask-export-icon"
      viewBox="0 0 16 16"
      width={18}
      height={18}
      fill="none"
      stroke="currentColor"
      strokeWidth={1.6}
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      <path d="M8 2.5v7" />
      <path d="m5 7 3 3 3-3" />
      <path d="M3 12.5h10" />
    </svg>
  );
}

/** A small page icon for the context chip, drawn inline so the chip adds no request (K-796). */
function PageIcon() {
  return (
    <svg
      className="ask-page-icon"
      viewBox="0 0 16 16"
      width={13}
      height={13}
      fill="none"
      stroke="currentColor"
      strokeWidth={1.5}
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      <path d="M4 2h5l3 3v9H4z" />
      <path d="M9 2v3h3M6 8h4M6 11h4" />
    </svg>
  );
}

function ChipCloseIcon() {
  return (
    <svg viewBox="0 0 16 16" width={11} height={11} fill="none" stroke="currentColor" strokeWidth={1.8} strokeLinecap="round" aria-hidden="true">
      <path d="m4 4 8 8M12 4l-8 8" />
    </svg>
  );
}

/** The dialog's body, drawn from state alone. */
export function DrawerView({
  fullPage = false, fullHref, onExpand, queued = false,
  id,
  state,
  turns,
  question,
  suggestion,
  busy,
  signInHref,
  origin = "",
  signedIn = false,
  listShown = false,
  overlay = false,
  sidebarClosing = false,
  list,
  conversationId,
  activeThreadId = null,
  onToggleList,
  onSidebarEnd,
  onNewThread,
  onChooseThread,
  onMoreThreads,
  onRetryThreads,
  onRenameThread,
  onDeleteThread,
  onDeleteAllThreads,
  onPinThread,
  onSearchThreads,
  onDeleteThreadStart,
  onUndoDeleteThread,
  onQuestion,
  onRegenerate,
  onEdit,
  editing = false,
  onCancelEdit,
  onExport,
  exportDisabled = false,
  helpOpen = false,
  onToggleHelp,
  onCloseHelp,
  subject = null,
  subjectRemoved = false,
  onRemoveSubject,
  modelPicker,
  onSubmit,
  onStop,
  onClose,
  onMinimize,
  onRetry,
  onDownloadQuestion,
  onRunProposal,
  onUndoProposal,
  onDismissProposal,
}: DrawerViewProps) {
  const blocked = BLOCKED.has(state);
  // The page's suggestion keeps its place while the availability probe is pending, so the
  // conversation does not shift when the answer arrives; its button waits for the composer (K-769).
  const suggestionHidden = state === "signed_out" || state === "no_model" || state === "daily_limit";
  const showSuggestion = Boolean(suggestion) && !subjectRemoved && turns.length === 0 && !suggestionHidden;
  const scroll = useRef<HTMLDivElement>(null);
  const pinned = useRef(true);
  const field = useRef<HTMLTextAreaElement>(null);
  const toggle = useRef<HTMLButtonElement>(null);
  const side = useRef<HTMLElement>(null);
  useEffect(() => {
    if (!overlay) return;
    side.current?.querySelector<HTMLButtonElement>(".ask-new")?.focus({ preventScroll: true });
    const button = toggle.current;
    return () => button?.focus({ preventScroll: true });
  }, [overlay]);
  useIsoLayoutEffect(() => {
    const textarea = field.current;
    if (!textarea) return;
    textarea.style.height = "auto";
    textarea.style.height = textarea.scrollHeight + "px";
  }, [question, listShown]);
  const emptyList: ThreadListState = { status: "idle", threads: [], next: null, nearCap: false };
  const hasSidebar = signedIn && Boolean(onToggleList);

  const chats: ChatsListProps = {
    state: list ?? emptyList,
    currentId: activeThreadId,
    signInHref,
    onNew: () => onNewThread?.(),
    onChoose: threadId => onChooseThread?.(threadId),
    onMore: () => onMoreThreads?.(),
    onRetry: () => onRetryThreads?.(),
    onRename: (threadId, title) => onRenameThread?.(threadId, title) ?? Promise.resolve(false),
    onDelete: threadId => onDeleteThread?.(threadId) ?? Promise.resolve(false),
    onDeleteAll: () => onDeleteAllThreads?.() ?? Promise.resolve(false),
    onPin: onPinThread,
    onSearch: onSearchThreads,
    onDeleteStart: onDeleteThreadStart,
    onUndo: onUndoDeleteThread,
  };
  const download = (
    <button type="button" role="menuitem" className="ask-chat-menu-item ask-export"
      disabled={exportDisabled} onClick={onExport}>
      <DownloadIcon />{ASK_DRAFT_COPY.downloadMarkdown}
    </button>
  );

  const [jump, setJump] = useState(false);
  function measure(el: HTMLDivElement) {
    const { scrollTop, scrollHeight, clientHeight } = el;
    pinned.current = atBottom(scrollTop, scrollHeight, clientHeight);
    el.toggleAttribute("data-scrolled", scrollTop > 0);
    setJump(showJump(scrollTop, scrollHeight, clientHeight));
  }

  // A local conversation keeps its identity when its first save assigns a thread id.
  const key = conversationId ?? activeThreadId;
  function follow(el: HTMLDivElement | null) {
    if (!el || !pinned.current) return;
    if (el.querySelector(".ask-preview")) return;
    el.scrollTop = el.scrollHeight;
  }
  useIsoLayoutEffect(() => {
    pinned.current = true;
  }, [key]);
  useIsoLayoutEffect(() => {
    const el = scroll.current;
    if (!el) return;
    follow(el);
    measure(el);
  }, [key, turns, listShown, question]);
  useIsoLayoutEffect(() => {
    const el = scroll.current;
    if (!el) return;
    const resize = new ResizeObserver(() => {
      follow(el);
      measure(el);
    });
    resize.observe(el);
    return () => resize.disconnect();
  }, []);

  const body = (
    <div
      className="ask-dialog"
      data-ask-drawer=""
      onKeyDown={(event) => {
        if (overlay && !event.defaultPrevented && event.key === "Escape" && !(event.target as Element).closest("[popover]")) {
          event.preventDefault();
          onToggleList?.();
        }
      }}
      data-side={hasSidebar && listShown ? "open" : "closed"}
      data-side-closing={sidebarClosing ? "" : undefined}
    >
      <div className="ask-drawer-handle" aria-hidden="true" />
      {hasSidebar ? (
        <aside
          ref={side}
          className="ask-side"
          id={`${id}-chats`}
          aria-label={CHAT_COPY.title}
          inert={listShown ? undefined : true}
          onAnimationEnd={(event) => {
            if (event.target === event.currentTarget) onSidebarEnd?.();
          }}
        >
          <div className="ask-side-list">
            <ChatSlot name="sidebar" />
          </div>
        </aside>
      ) : null}
      {hasSidebar && listShown ? (
        <button type="button" className="ask-side-scrim" aria-label={DIALOG_COPY.sidebar_hide} onClick={onToggleList} />
      ) : null}
      <div className="ask-main" data-empty={turns.length === 0 ? "" : undefined}>
        <div className="ask-drawer-head">
          {hasSidebar ? (
            <button
              type="button"
              ref={toggle}
              className="btn link ask-side-toggle ask-icon-button ask-header-icon"
              aria-expanded={listShown}
              aria-controls={`${id}-chats`}
              aria-label={listShown ? DIALOG_COPY.sidebar_hide : DIALOG_COPY.sidebar_show}
              onClick={onToggleList}
            >
              <ToggleIcon />
            </button>
          ) : null}
          <h2 className="sr-only" id={`${id}-title`}>{ASK_COPY.title}</h2>
          <div className="ask-heading" inert={overlay}><ChatSlot name="title" /></div>
          <div className="ask-drawer-actions">
            {!fullPage && fullHref ? <Link className="ask-icon-button ask-header-icon" href={fullHref} onClick={onExpand} aria-label="Open full view" title="Open full view"><ChatIcon name="expand" /></Link> : null}
            <ShortcutsHelp open={helpOpen} onToggle={onToggleHelp ?? (() => undefined)} onClose={onCloseHelp ?? (() => undefined)} />
            {onMinimize ? <button type="button" className="btn link ask-minimize ask-icon-button ask-header-icon" onClick={onMinimize} aria-label={DIALOG_COPY.minimise} title={DIALOG_COPY.minimise}>
              <MinimizeIcon />
            </button> : null}
            {!fullPage ? <button type="button" className="btn link ask-close ask-icon-button ask-header-icon" onClick={onClose} aria-label={ASK_COPY.close_label}>
              <CloseIcon />
            </button> : null}
          </div>
        </div>
        <div
          inert={overlay}
          ref={scroll}
          className="ask-drawer-scroll ask-fade"
          onScroll={event => measure(event.currentTarget)}
        >
          <div className="ask-conversation">
            {state === "signed_out" && !turns.length
              ? <AssistantPreview signInHref={signInHref} />
              : <StateLine state={state} signInHref={signInHref} onClose={onClose} onRetry={onRetry} />}
            {turns.length > 0 ? (
              <ol className="ask-transcript" aria-live="polite">
                {turns.map((turn, index) => (
                  <Turn
                    key={turn.id}
                    pageLine={turnPageLine(turns, index)}
                    turn={queued && turn.running ? { ...turn, outcome: { line: "Waiting for another answer to finish", action: null } } : turn}
                    last={index === turns.length - 1}
                    busy={busy}
                    origin={origin}
                    signInHref={signInHref}
                    onClose={onClose}
                    onRetry={onRetry}
                    onDownloadQuestion={onDownloadQuestion}
                    onRunProposal={onRunProposal}
                    onUndoProposal={onUndoProposal}
                    onDismissProposal={onDismissProposal}
                    onRegenerate={onRegenerate}
                    onEdit={onEdit}
                  />
                ))}
              </ol>
            ) : null}
            {!suggestionHidden && !turns.length ? <h3>{DIALOG_COPY.welcome}</h3> : null}
          </div>
        </div>
        <div className="ask-drawer-foot" hidden={state === "signed_out"} inert={overlay}>
          <button type="button" className="ask-jump ask-icon-button" aria-label={ASK_DRAFT_COPY.scrollToBottom}
            aria-hidden={!jump} disabled={!jump}
            onClick={() => {
              const el = scroll.current!;
              el.scrollTo({ top: el.scrollHeight, behavior: prefersReducedMotion() ? "auto" : "smooth" });
            }}>
            <ChatIcon name="send" />
          </button>
          <ChatSlot name="feedback" />
          <div className="ask-composer-note" aria-live="polite">
            {editing ? <span>{DIALOG_COPY.editing}</span> : null}
          </div>
          <form
            className="ask-composer"
            onSubmit={(event) => {
              event.preventDefault();
              onSubmit(undefined, true);
            }}
            onKeyDownCapture={(event) => {
              // Esc leaves edit mode and restores the draft; it never closes the dialog here.
              if (!editing || event.key !== "Escape") return;
              event.preventDefault();
              event.stopPropagation();
              onCancelEdit?.();
            }}
          >
            {subject ? (
              <div className="ask-page-context" data-removed={subjectRemoved ? "" : undefined}>
                <span
                  className="ask-page-chip"
                  aria-hidden={subjectRemoved ? true : undefined}
                  inert={subjectRemoved ? true : undefined}
                >
                  <PageIcon />
                  <span className="ask-page-title">{fill(pageMoved(turns, subject.title) ? PAGE_COPY.changed : PAGE_COPY.sees, { title: subject.title })}</span>
                  <button
                    type="button"
                    className="ask-page-remove ask-icon-button"
                    aria-label={PAGE_COPY.remove}
                    onClick={onRemoveSubject}
                    disabled={subjectRemoved}
                    tabIndex={subjectRemoved ? -1 : undefined}
                  >
                    <ChipCloseIcon />
                  </button>
                </span>
              </div>
            ) : null}
            <label className="sr-only" htmlFor={`${id}-question`}>
              {ASK_COPY.input_label}
            </label>
            <textarea
              ref={field}
              rows={1}
              onKeyDown={(event) => {
                if (event.key !== "Enter" || event.shiftKey || event.nativeEvent.isComposing) return;
                event.preventDefault();
                if (question.trim()) event.currentTarget.form?.requestSubmit();
              }}
              id={`${id}-question`}
              value={question}
              placeholder={ASK_COPY.placeholder}
              autoComplete="off"
              disabled={blocked || busy}
              onChange={(event) => onQuestion(event.target.value)}
            />
            {modelPicker ? (
              <div className="ask-model">
                <label className="sr-only" htmlFor={`${id}-model`}>
                  {ASK_COPY.model}
                </label>
                <div className="ask-model-select">
                <MenuSelect
                  id={`${id}-model`}
                  name="model"
                  label={ASK_COPY.model}
                  defaultValue={modelPicker.choice}
                  disabled={blocked || busy}
                  options={[
                    { value: "key", label: modelPicker.keyLabel },
                    { value: "on_device", label: PICKER_COPY.on_device },
                  ]}
                  onChange={(value) => modelPicker.onChange(value === "on_device" ? "on_device" : "key")}
                />
                </div>
              </div>
            ) : null}
            {busy ? (
              <button type="button" className="btn primary ask-icon-button ask-send" onClick={onStop} aria-label={ASK_COPY.stop} title={ASK_COPY.stop}>
                <ChatIcon name="stop" />
              </button>
            ) : (
              <button type="submit" className="btn primary ask-icon-button ask-send" disabled={blocked || !question.trim()} aria-label={ASK_COPY.send} title={ASK_COPY.send}>
                <ChatIcon name="send" />
              </button>
            )}
          </form>
          {showSuggestion ? (
            <div className="ask-empty">
              <button
                type="button"
                className="btn ask-suggestion"
                disabled={state === "probing"}
                onClick={() => onSubmit(suggestion ?? undefined, true)}
              >
                {suggestion}
              </button>
            </div>
          ) : null}
        </div>
      </div>
    </div>
  );
  return <ChatsList {...chats} download={download} collapsed={!listShown}>{body}</ChatsList>;
}
