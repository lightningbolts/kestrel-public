"use client";
// Copy controls for an Ask Kestrel answer (K-798): one icon button under each finished answer and
// a small icon button in each fenced code block. The label swaps in place for 1.5 s; the slot is
// reserved by the longer word, so neither the answer nor the code block moves.
import { useEffect, useState } from "react";
import {
  browserCopyDeps,
  copyLabel,
  copyText,
  createCopyController,
  type CopyStatus,
} from "@/lib/assistant/client/clipboard";
import { DIALOG_COPY } from "@/lib/assistant/client/dialog-copy";

function useCopyStatus(): { status: CopyStatus; copy: (text: string) => void } {
  const [status, setStatus] = useState<CopyStatus>("idle");
  const [controller] = useState(() =>
    createCopyController({
      copy: (text) => copyText(text, browserCopyDeps()),
      schedule: (run, ms) => setTimeout(run, ms),
      clear: (handle) => clearTimeout(handle as ReturnType<typeof setTimeout>),
      onChange: setStatus,
    }),
  );

  useEffect(() => () => controller.dispose(), [controller]);

  return { status, copy: controller.copy };
}

function CopyIcon() {
  return (
    <svg viewBox="0 0 16 16" width={13} height={13} fill="none" stroke="currentColor" strokeWidth={1.5} strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <rect x="5.5" y="5.5" width="8" height="8" rx="1.5" />
      <path d="M10.5 5.5v-2a1 1 0 0 0-1-1h-6a1 1 0 0 0-1 1v6a1 1 0 0 0 1 1h2" />
    </svg>
  );
}

/** The Copy button under an answer: it copies the answer's Markdown source, not its side blocks. */
export function CopyAnswer({ text }: { text: string }) {
  const { status, copy } = useCopyStatus();
  return (
    <button type="button" className="btn link small ask-copy ask-icon-button" aria-label={copyLabel(status)} title={copyLabel(status)} data-status={status} onClick={() => copy(text)}>
      <CopyIcon />
      <span className="ask-copy-label" aria-live="polite">
        {copyLabel(status)}
      </span>
    </button>
  );
}

/** The code block's own copy button, absolutely placed in its top-right corner. */
export function CodeCopy({ code }: { code: string }) {
  const { status, copy } = useCopyStatus();
  return (
    <button type="button" className="ask-code-copy ask-icon-button" data-status={status} aria-label={DIALOG_COPY.copy_code} title={copyLabel(status)} onClick={() => copy(code)}>
      <CopyIcon />
      <span className="ask-code-copy-label" aria-live="polite">
        {status === "idle" ? "" : copyLabel(status)}
      </span>
    </button>
  );
}

/** The answer's fenced code block, with its copy control in the corner of the wrapper. */
export function CodeBlock({ code }: { code: string }) {
  return (
    <div className="ask-code-wrap">
      <pre className="ask-code">
        <code>{code}</code>
      </pre>
      <CodeCopy code={code} />
    </div>
  );
}
