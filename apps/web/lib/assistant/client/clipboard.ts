// Copy text for the Ask Kestrel answer and its code blocks (K-798). The async Clipboard API is
// tried first; a browser that refuses it (or has no permission in this frame) falls back to the
// old hidden textarea and execCommand. False is the one "Copy failed" line, never an exception.
// The clipboard, the execCommand call, and the fallback are injected, so every path is tested with
// no browser. The label and its 1.5 s reset are a small controller for the same reason.
import { DIALOG_COPY } from "./dialog-copy";

export type CopyStatus = "idle" | "copied" | "failed";

/** Copy, Copied, or Copy failed, in that one reserved slot. */
export function copyLabel(status: CopyStatus): string {
  if (status === "copied") return DIALOG_COPY.copied;
  if (status === "failed") return DIALOG_COPY.copy_failed;
  return DIALOG_COPY.copy;
}

export type CopyDeps = {
  /** The async Clipboard API, when the frame has it. */
  clip?: { writeText?: (text: string) => Promise<void> } | null;
  /** The hidden-textarea fallback; true when the browser copied. */
  fallback?: ((text: string) => boolean) | null;
};

/** Try the modern clipboard, then the fallback. Nothing here throws. */
export async function copyText(text: string, deps: CopyDeps): Promise<boolean> {
  try {
    if (deps.clip?.writeText) {
      await deps.clip.writeText(text);
      return true;
    }
  } catch {
    // Fall through to the fallback: a denied permission is not a failure yet.
  }
  try {
    return deps.fallback?.(text) === true;
  } catch {
    return false;
  }
}

/** The small part of Document the hidden-textarea fallback needs. */
export type TextareaDoc = {
  createElement(tag: "textarea"): {
    value: string;
    setAttribute: (name: string, value: string) => void;
    style: { position: string; top: string; left: string; opacity: string };
    select: () => void;
    remove: () => void;
  };
  body: { appendChild: (node: unknown) => void };
  execCommand: (command: string) => boolean;
};

/** Select a hidden textarea and ask the browser's old copy command to take it. */
export function hiddenTextareaCopy(text: string, doc: TextareaDoc | null): boolean {
  if (!doc || typeof doc.execCommand !== "function") return false;
  const area = doc.createElement("textarea");
  area.value = text;
  area.setAttribute("readonly", "");
  area.style.position = "fixed";
  area.style.top = "0";
  area.style.left = "-9999px";
  area.style.opacity = "0";
  doc.body.appendChild(area);
  area.select();
  const copied = doc.execCommand("copy");
  area.remove();
  return copied;
}

/** The browser's own clipboard and fallback, bound once for a Copy click. */
export function browserCopyDeps(): CopyDeps {
  return {
    clip: typeof navigator === "undefined" ? null : (navigator.clipboard ?? null),
    fallback: (text) =>
      typeof document === "undefined" ? false : hiddenTextareaCopy(text, document as unknown as TextareaDoc),
  };
}

/** Try the modern clipboard, then the hidden-textarea fallback. */
export async function copyToClipboard(text: string): Promise<boolean> {
  return copyText(text, browserCopyDeps());
}

export type CopyControllerDeps = {
  copy: (text: string) => Promise<boolean>;
  schedule: (run: () => void, ms: number) => unknown;
  clear: (handle: unknown) => void;
  onChange: (status: CopyStatus) => void;
  /** How long Copied or Copy failed stays before Copy returns; 1.5 s. */
  resetMs?: number;
};

/** The button's label state: Copied or Copy failed, then Copy again after 1.5 s. */
export function createCopyController(deps: CopyControllerDeps) {
  let status: CopyStatus = "idle";
  let timer: unknown | null = null;

  const resetMs = deps.resetMs ?? 1_500;

  function set(next: CopyStatus): void {
    status = next;
    deps.onChange(next);
  }

  function dispose(): void {
    if (timer === null) return;
    deps.clear(timer);
    timer = null;
  }

  function copy(text: string): void {
    void deps.copy(text).then((ok) => {
      set(ok ? "copied" : "failed");
      dispose();
      timer = deps.schedule(() => {
        timer = null;
        set("idle");
      }, resetMs);
    });
  }

  return {
    copy,
    dispose,
    get status(): CopyStatus {
      return status;
    },
  };
}
