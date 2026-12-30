"use client";
// The one editor for every piece of prose a workspace member writes: notes and conditions on a
// position, notes on a change between versions, comments on a draft, and (as plain text, see
// `markdown`) a draft's effect statement (K-213, decision 0302).
//
// It is a plain textarea first. The server sends only the textarea and its Markdown hint, so with
// scripts off the form still takes and saves text. Once scripts run, a toolbar appears above it:
// Write and Preview (and Side by side where the field is wide enough), bold, italic, heading,
// bulleted, numbered, and task lists, link, quote, inline code, and a code block. Keys: Cmd or
// Ctrl with B, I, K, E; with Shift, 7, 8, period, and X. Enter carries a list or a quote on to
// the next line, Tab and Shift-Tab indent list lines, and Cmd-Enter or Ctrl-Enter saves the form.
// Every change goes through the browser's own editing, so Undo and Redo work as in any field.
//
// Write, Preview, and Side by side trade places in one move (K-1051, lib/panes.ts): the box goes from
// the old height to the new while the pane that leaves fades out and takes no keys or clicks.
import {
  useCallback,
  useEffect,
  useId,
  useLayoutEffect,
  useRef,
  useState,
  useSyncExternalStore,
  type KeyboardEvent,
  type TextareaHTMLAttributes,
} from "react";
import { Markdown } from "./Markdown";
import { apply, changedRange, continueList, indent, shortcut, type Action, type Edit } from "@/lib/markdown/edit";
import { holdPanes, playPanes, type PanesHeld } from "@/lib/panes";
import { SegThumb } from "@/components/SegThumb";

type Mode = "write" | "preview" | "split";

type Props = Omit<TextareaHTMLAttributes<HTMLTextAreaElement>, "value" | "defaultValue" | "onChange" | "children"> & {
  /** For a field the form reads: the text it starts with. */
  defaultValue?: string;
  /** For a field the page holds itself: the text, and what to do when it changes. */
  value?: string;
  onValueChange?: (value: string) => void;
  /** The most characters the field takes; a count shows under it. Text over it is kept, not cut. */
  limit?: number;
  /** Rows of text the field shows before it grows. */
  rows?: number;
  /**
   * False for text that leaves Kestrel exactly as typed (the effect statement goes into the Word
   * file): the same field and keys for lists, indents, and saving, with no formatting toolbar,
   * no preview, and no Markdown hint.
   */
  markdown?: boolean;
};

const BUTTONS: { action: Action; label: string; keys?: string; group: number }[] = [
  { action: "heading", label: "Heading", group: 0 },
  { action: "bold", label: "Bold", keys: "B", group: 0 },
  { action: "italic", label: "Italic", keys: "I", group: 0 },
  { action: "strike", label: "Strikethrough", keys: "Shift+X", group: 0 },
  { action: "bullet", label: "Bulleted list", keys: "Shift+8", group: 1 },
  { action: "numbered", label: "Numbered list", keys: "Shift+7", group: 1 },
  { action: "task", label: "Task list", group: 1 },
  { action: "quote", label: "Quote", keys: "Shift+.", group: 2 },
  { action: "link", label: "Link", keys: "K", group: 2 },
  { action: "code", label: "Inline code", keys: "E", group: 2 },
  { action: "codeblock", label: "Code block", group: 2 },
];

function ToolIcon({ action }: { action: Action }) {
  const props = { width: 15, height: 15, viewBox: "0 0 16 16", fill: "none", stroke: "currentColor", strokeWidth: 1.7, strokeLinecap: "round" as const, strokeLinejoin: "round" as const, "aria-hidden": true as const };
  switch (action) {
    case "heading":
      return <svg {...props}><path d="M3.5 3v10M12.5 3v10M3.5 8h9" /></svg>;
    case "bold":
      return <svg {...props} strokeWidth={2.1}><path d="M4.5 3.5h4a2.25 2.25 0 0 1 0 4.5h-4zM4.5 8h4.5a2.25 2.25 0 0 1 0 4.5H4.5z" /></svg>;
    case "italic":
      return <svg {...props}><path d="M10 3.5H6.5M9.5 12.5H6M8.75 3.5l-1.5 9" /></svg>;
    case "strike":
      return <svg {...props}><path d="M12 5.2c0-1.3-1.4-2.2-3.5-2.2-2 0-3.5.9-3.5 2.2 0 1 .7 1.6 2 2M4 10.8c0 1.3 1.5 2.2 4 2.2 2.2 0 3.5-.9 3.5-2.2 0-.6-.3-1.1-.8-1.5M2.5 8h11" /></svg>;
    case "bullet":
      return <svg {...props}><circle cx="3.2" cy="4.2" r="1" fill="currentColor" stroke="none" /><circle cx="3.2" cy="8" r="1" fill="currentColor" stroke="none" /><circle cx="3.2" cy="11.8" r="1" fill="currentColor" stroke="none" /><path d="M6.5 4.2h7M6.5 8h7M6.5 11.8h7" /></svg>;
    case "numbered":
      return <svg {...props}><path d="M2.8 4.8h1.4V3M2.8 4.8h1.8M2.8 8.3c0-.7.5-1.1 1.1-1.1s1 .4 1 .9c0 .7-1.2 1.2-2.1 2h2.2M6.5 4.2h7M6.5 8h7M6.5 11.8h7" /></svg>;
    case "task":
      return <svg {...props}><rect x="2.2" y="3" width="4" height="4" rx="1" /><path d="M3.2 5l.8.8 1.5-1.6" /><rect x="2.2" y="9" width="4" height="4" rx="1" /><path d="M8.5 5h5M8.5 11h5" /></svg>;
    case "quote":
      return <svg {...props}><path d="M3 4v8M6.5 5.5h6.5M6.5 8.5h5M6.5 11.5h3.5" /></svg>;
    case "link":
      return <svg {...props}><path d="M6.8 9.2a3 3 0 0 0 4.2 0l1.8-1.8a3 3 0 0 0-4.2-4.2L7.5 4.3M9.2 6.8a3 3 0 0 0-4.2 0L3.2 8.6a3 3 0 0 0 4.2 4.2l1.1-1.1" /></svg>;
    case "code":
      return <svg {...props}><path d="M5.5 4.5 2.2 8l3.3 3.5M10.5 4.5 13.8 8l-3.3 3.5" /></svg>;
    case "codeblock":
      return <svg {...props}><rect x="2" y="2.5" width="12" height="11" rx="2" /><path d="M6 6.2 4.3 8 6 9.8M10 6.2 11.7 8 10 9.8" /></svg>;
  }
}

// Layout effects measure before the first paint; on the server there is nothing to measure.
const useBeforePaint = typeof window === "undefined" ? useEffect : useLayoutEffect;

const subscribeNothing = () => () => {};

/** True on a Mac, where Cmd is the shortcut key; read after the page loads. */
function useMac(): boolean {
  return useSyncExternalStore(
    subscribeNothing,
    () => /Mac|iPhone|iPad/.test(navigator.platform || navigator.userAgent),
    () => false,
  );
}

/** True once scripts run: until then the server's plain textarea stands alone. */
function useHydrated(): boolean {
  return useSyncExternalStore(subscribeNothing, () => true, () => false);
}

/**
 * Puts `next` into the field as one edit the browser can undo: only the part that changed is
 * replaced, then the selection is set. Falls back to setting the text where the browser has no
 * insertText command.
 */
function write(el: HTMLTextAreaElement, next: Edit): void {
  const { from, to, text } = changedRange(el.value, next.value);
  el.focus();
  el.setSelectionRange(from, to);
  let done = false;
  try {
    done = text === "" && from === to ? true : document.execCommand(text === "" ? "delete" : "insertText", false, text);
  } catch {
    done = false;
  }
  if (!done || el.value !== next.value) {
    el.setRangeText(text, from, to, "end");
    el.dispatchEvent(new Event("input", { bubbles: true }));
  }
  el.setSelectionRange(next.start, next.end);
}

function count(n: number): string {
  return n.toLocaleString("en-US");
}

export function MarkdownEditor({
  defaultValue,
  value,
  onValueChange,
  limit,
  rows = 4,
  markdown = true,
  className,
  id,
  ...rest
}: Props) {
  const ref = useRef<HTMLTextAreaElement>(null);
  const controlled = value !== undefined;
  const [own, setOwn] = useState(defaultValue ?? "");
  const text = controlled ? value : own;
  const [mode, show] = useState<Mode>("write");
  const panes = useRef<HTMLDivElement>(null);
  const held = useRef<PanesHeld | null>(null);
  const setMode = (next: Mode) => {
    if (next === mode) return;
    held.current = holdPanes(panes.current);
    show(next);
  };
  useBeforePaint(() => {
    if (held.current) playPanes(panes.current, held.current);
    held.current = null;
  }, [mode]);
  const ready = useHydrated();
  const mac = useMac();
  const autoId = useId();
  const fieldId = id ?? `md-${autoId}`;
  const previewId = `${fieldId}-preview`;
  const mod = mac ? "Cmd" : "Ctrl";

  const changed = useCallback(
    (v: string) => {
      if (!controlled) setOwn(v);
      onValueChange?.(v);
    },
    [controlled, onValueChange],
  );

  // A form reset puts the field back to its first text; the preview follows.
  useEffect(() => {
    const form = ref.current?.form;
    if (!form || controlled) return;
    const reset = () => setTimeout(() => setOwn(ref.current?.value ?? ""), 0);
    form.addEventListener("reset", reset);
    return () => form.removeEventListener("reset", reset);
  }, [controlled]);

  const run = useCallback((action: Action) => {
    const el = ref.current;
    if (!el || el.readOnly || el.disabled) return;
    write(el, apply({ value: el.value, start: el.selectionStart, end: el.selectionEnd }, action));
  }, []);

  const onKeyDown = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    rest.onKeyDown?.(e);
    if (e.defaultPrevented || e.nativeEvent.isComposing) return;
    const el = e.currentTarget;
    if (el.readOnly || el.disabled) return;
    const at: Edit = { value: el.value, start: el.selectionStart, end: el.selectionEnd };
    const k = { key: e.key, metaKey: e.metaKey, ctrlKey: e.ctrlKey, shiftKey: e.shiftKey, altKey: e.altKey };
    if (e.key === "Enter" && (mac ? e.metaKey : e.ctrlKey) && !e.shiftKey && !e.altKey) {
      if (el.form) {
        e.preventDefault();
        el.form.requestSubmit();
      }
      return;
    }
    const action = markdown ? shortcut(k, mac) : null;
    if (action) {
      e.preventDefault();
      run(action);
      return;
    }
    if (e.key === "Enter" && !e.shiftKey && !e.metaKey && !e.ctrlKey && !e.altKey) {
      const next = continueList(at);
      if (next) {
        e.preventDefault();
        write(el, next);
      }
      return;
    }
    if (e.key === "Tab" && !e.metaKey && !e.ctrlKey && !e.altKey) {
      const next = indent(at, e.shiftKey);
      if (next) {
        e.preventDefault();
        write(el, next);
      }
    }
  };

  const over = limit !== undefined && text.length > limit;
  const showField = !ready || !markdown || mode !== "preview";
  const showPreview = ready && markdown && mode !== "write";

  return (
    <div className={`md-editor${className ? ` ${className}` : ""}`} data-mode={ready ? mode : "write"}>
      {ready && markdown ? (
        <div className="md-bar">
          <div className="seg" role="group" aria-label="Editor view">
            <SegThumb />
            <button type="button" aria-pressed={mode === "write"} onClick={() => setMode("write")}>
              Write
            </button>
            <button type="button" aria-pressed={mode === "preview"} onClick={() => setMode("preview")}>
              Preview
            </button>
            <button type="button" className="md-split" aria-pressed={mode === "split"} onClick={() => setMode("split")}>
              Side by side
            </button>
          </div>
          <div className="md-tools" role="toolbar" aria-label="Formatting" aria-controls={fieldId}>
            {BUTTONS.map((b, i) => (
              <span key={b.action} className="md-tool-wrap">
                {i > 0 && BUTTONS[i - 1]!.group !== b.group ? <span className="md-sep" aria-hidden="true" /> : null}
                <button
                  type="button"
                  className={`md-tool md-tool-${b.action}`}
                  aria-label={b.label}
                  title={b.keys ? `${b.label} (${mod}+${b.keys})` : b.label}
                  aria-keyshortcuts={b.keys ? `${mac ? "Meta" : "Control"}+${b.keys}` : undefined}
                  disabled={mode === "preview" || rest.readOnly || rest.disabled}
                  // Keep the field's selection: a click on the button must not take focus first.
                  onMouseDown={(e) => e.preventDefault()}
                  onClick={() => run(b.action)}
                >
                  <ToolIcon action={b.action} />
                </button>
              </span>
            ))}
          </div>
        </div>
      ) : null}
      <div className="md-panes" ref={panes}>
        <textarea
          {...rest}
          ref={ref}
          id={fieldId}
          rows={rows}
          className="md-field"
          hidden={!showField}
          {...(controlled ? { value } : { defaultValue })}
          onChange={(e) => changed(e.target.value)}
          onKeyDown={onKeyDown}
          // A field the form refuses (empty but required) must be on screen to say why.
          onInvalid={(e) => {
            rest.onInvalid?.(e);
            if (mode === "preview") setMode("write");
          }}
        />
        {showPreview ? (
          <div className="md-preview" id={previewId} aria-live="off" aria-label="Preview">
            {text.trim() ? <Markdown source={text} /> : <p className="note">Nothing to preview yet.</p>}
          </div>
        ) : null}
      </div>
      {markdown || (ready && limit !== undefined) ? (
        <div className="md-foot note">
          {/* K-1046: each example stays whole; "[link](https://…)" broke between "]" and "(". */}
          {markdown ? (
            <span>
              Markdown: <span className="nowrap">**bold**</span>, <span className="nowrap">*italic*</span>, <span className="nowrap">- list</span>,{" "}
              <span className="nowrap">[link](https://…)</span>
            </span>
          ) : (
            <span />
          )}
          {ready && limit !== undefined ? (
            <span className={over ? "md-count error" : "md-count"}>
              {count(text.length)} of {count(limit)}
            </span>
          ) : null}
        </div>
      ) : null}
    </div>
  );
}
