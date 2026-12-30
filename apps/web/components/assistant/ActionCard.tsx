"use client";
// One action card in a turn (K-739, K-740, plan 3.3). The model proposed it; the reader checks the
// rows and clicks Confirm. Confirm calls the existing server actions through the browser, never the
// model. Every row reports its own result, an uncontrolled row is skipped, and a completed add
// offers the app's own Undo. An Undo that would take a bill off its last list says how many
// positions it deletes and waits for a second, deliberate click (K-912, decision 0813). A draft
// opens after the last row; a report row says where it arrives.
// A card cannot be confirmed twice.
import { ChatIcon } from "./ChatIcon";
import { useState } from "react";
import { PROPOSAL_COPY } from "@/lib/assistant/client/proposal-copy";
import type { ProposalResult } from "@/lib/assistant/client/proposalActions";
import type { ProposalItemView, ProposalView } from "@/lib/assistant/client/turn";

type RowResult = ProposalResult & { undone?: boolean };

export type ActionCardProps = {
  card: ProposalView;
  onRun: (item: ProposalItemView) => Promise<ProposalResult>;
  /** `dropPositions` is the count of positions the reader confirmed the Undo deletes (K-912). */
  onUndo: (item: ProposalItemView, dropPositions?: string) => Promise<ProposalResult>;
  onDismiss: () => void;
  /** Opens a new draft after every row has run; tests pass a stub. */
  onNavigate?: (to: string) => void;
};

/** Open a page as a link would: the new draft is a new page, and the lazy card stays small. */
function openPage(to: string): void {
  if (typeof document === "undefined") return;
  const link = document.createElement("a");
  link.href = to;
  link.click();
}

export function ActionCard({ card, onRun, onUndo, onDismiss, onNavigate }: ActionCardProps) {
  const go = onNavigate ?? openPage;
  const [checked, setChecked] = useState<boolean[]>(() => card.items.map(() => true));
  const [results, setResults] = useState<(RowResult | null)[]>(() => card.items.map(() => null));
  const [running, setRunning] = useState(false);
  const [done, setDone] = useState(false);
  const anyChecked = checked.some(Boolean);
  const last = card.items.length - 1;

  async function confirm() {
    if (running || done || !anyChecked) return;
    setRunning(true);
    const next: (RowResult | null)[] = [...results];
    let navigateTo: string | null = null;
    let navigateAt = -1;
    for (let index = 0; index < card.items.length; index += 1) {
      if (!checked[index]) {
        next[index] = { ok: true, message: PROPOSAL_COPY.skipped };
      } else {
        next[index] = await onRun(card.items[index]!);
        if (next[index]?.navigate) {
          navigateTo = next[index]!.navigate!;
          navigateAt = index;
        }
      }
      setResults([...next]);
    }
    setRunning(false);
    setDone(true);
    // A draft opens only after every row has run. When another row follows, the row shows a link
    // instead, so the reader finishes the card first (K-740).
    if (navigateTo && navigateAt === last) go(navigateTo);
  }

  async function undo(index: number, dropPositions?: string) {
    const result = await onUndo(card.items[index]!, dropPositions);
    setResults((current) =>
      current.map((row, at) => {
        if (at !== index) return row;
        // Held (K-912): the add still stands, so the row keeps its mark and Undo, now naming the count.
        if (result.held && row) return { ...row, message: result.message, held: result.held };
        return { ...result, undone: result.ok ? true : row?.undone };
      }),
    );
  }

  return (
    <section className="ask-card" aria-label={card.workspace.name}>
      <p className="ask-card-head">{PROPOSAL_COPY.heading.replace("{workspace}", card.workspace.name)}</p>
      <ul className="ask-card-items">
        {card.items.map((item, index) => {
          const result = results[index];
          return (
            <li key={`${item.kind}-${index}`} className="ask-card-item" data-checked={checked[index] ? "" : undefined}>
              {result ? (
                <div className="ask-card-check" data-failed={!result.ok ? "" : undefined}>
                  <span className="ask-card-mark">{checked[index] && !result.undone ?
                    <ChatIcon name={result.ok ? "check" : "warning"} /> : null}</span>
                  <span>{item.label}</span>
                </div>
              ) : (
                <label className="check ask-card-check">
                  <input
                    type="checkbox"
                    checked={checked[index] === true}
                    disabled={running || done}
                    onChange={(event) => {
                      const value = event.currentTarget.checked;
                      setChecked((current) => current.map((on, at) => (at === index ? value : on)));
                    }}
                  />
                  <span>{item.label}</span>
                </label>
              )}
              {item.kind === "report" ? <p className="note ask-card-note">{PROPOSAL_COPY.report_arrives}</p> : null}
              {result ? (
                <p className="note ask-card-result" role="status" data-failed={!result.ok ? "" : undefined}>
                  <span>{result.message}{result.undone ? ` (${PROPOSAL_COPY.undone})` : null}</span>
                  {result.undo && !result.undone ? (
                    <>
                      {" "}
                      {result.held ? (
                        <button
                          type="button"
                          className="btn link"
                          data-undo-held=""
                          onClick={() => void undo(index, String(result.held!.positions))}
                        >
                          {PROPOSAL_COPY.undo_delete}
                        </button>
                      ) : (
                        <button type="button" className="btn link" onClick={() => void undo(index)}>
                          {PROPOSAL_COPY.undo}
                        </button>
                      )}
                    </>
                  ) : null}
                  {result.navigate && index !== last ? (
                    <>
                      {" "}
                      <a className="btn link" href={result.navigate}>
                        {PROPOSAL_COPY.draft_open}
                      </a>
                    </>
                  ) : null}
                </p>
              ) : null}
            </li>
          );
        })}
      </ul>
      <div className="ask-card-actions" hidden={done}>
        <button type="button" className={done ? undefined : "btn primary"} disabled={running || done || !anyChecked} onClick={() => void confirm()}>
          {done ? PROPOSAL_COPY.done : running ? PROPOSAL_COPY.running : PROPOSAL_COPY.confirm}
        </button>
        {done ? null : (
          <button type="button" className="btn link" disabled={running} onClick={onDismiss}>
            {PROPOSAL_COPY.not_now}
          </button>
        )}
      </div>
    </section>
  );
}
