// The Markdown editor's text transforms (K-213, decision 0302). Each one takes the field's text
// and selection and returns the new text and selection, so tests drive them without a browser
// and components/MarkdownEditor.tsx applies them through the browser's own editing (so Undo
// still works). A transform never touches text outside the lines or words it acts on.

/** A field's text and its selection, as `selectionStart` and `selectionEnd` give them. */
export type Edit = { value: string; start: number; end: number };

export type InlineMark = "bold" | "italic" | "code" | "strike";
export type LineMark = "heading" | "quote" | "bullet" | "numbered" | "task";
export type Action = InlineMark | LineMark | "link" | "codeblock";

const MARKS: Record<InlineMark, { open: string; close: string; placeholder: string }> = {
  bold: { open: "**", close: "**", placeholder: "bold text" },
  italic: { open: "*", close: "*", placeholder: "italic text" },
  code: { open: "`", close: "`", placeholder: "code" },
  strike: { open: "~~", close: "~~", placeholder: "struck text" },
};

/** Wraps the selection in a mark, or takes the mark off when the selection already has it. */
export function toggleInline(e: Edit, mark: InlineMark): Edit {
  const { open, close, placeholder } = MARKS[mark];
  const { value, start, end } = e;
  const selected = value.slice(start, end);
  // The mark sits just outside the selection: take it off. For italic (*), do not strip a single *
  // off a bold (**word**) pair, but do strip it from bold+italic (***word***).
  const isBoldOnly =
    mark === "italic" &&
    value.slice(start - 2, start) === "**" &&
    value.slice(end, end + 2) === "**" &&
    !(value.slice(start - 3, start) === "***" && value.slice(end, end + 3) === "***");
  if (value.slice(start - open.length, start) === open && value.slice(end, end + close.length) === close && !isBoldOnly) {
    return {
      value: value.slice(0, start - open.length) + selected + value.slice(end + close.length),
      start: start - open.length,
      end: end - open.length,
    };
  }
  // The selection includes the mark: take it off.
  if (selected.length >= open.length + close.length && selected.startsWith(open) && selected.endsWith(close)) {
    const inner = selected.slice(open.length, selected.length - close.length);
    return { value: value.slice(0, start) + inner + value.slice(end), start, end: start + inner.length };
  }
  if (!selected) {
    return {
      value: value.slice(0, start) + open + placeholder + close + value.slice(end),
      start: start + open.length,
      end: start + open.length + placeholder.length,
    };
  }
  // Keep spaces the reader selected outside the mark: "**word** " and not "**word **".
  const lead = selected.length - selected.trimStart().length;
  const trail = selected.length - selected.trimEnd().length;
  const core = selected.slice(lead, selected.length - trail);
  const s = start + lead;
  return {
    value: value.slice(0, s) + open + core + close + value.slice(s + core.length),
    start: s + open.length,
    end: s + open.length + core.length,
  };
}

/** The start of the line holding `pos`, and the end of the line holding `end`. */
function lineSpan(value: string, start: number, end: number): [number, number] {
  const from = value.lastIndexOf("\n", start - 1) + 1;
  // A selection that ends at the very start of a line does not take that line in.
  const last = end > start && value[end - 1] === "\n" ? end - 1 : end;
  const nl = value.indexOf("\n", last);
  return [from, nl === -1 ? value.length : nl];
}

const PREFIX: Record<LineMark, RegExp> = {
  heading: /^#{1,6} /,
  quote: /^> ?/,
  bullet: /^(\s*)[-*+] (?!\[[ xX]\] )/,
  numbered: /^(\s*)\d+[.)] /,
  task: /^(\s*)[-*+] \[[ xX]\] /,
};
// Any list or quote marker, taken off a line before another is put on.
const ANY_MARK = /^(\s*)(?:[-*+] \[[ xX]\] |[-*+] |\d+[.)] |> ?|#{1,6} )/;

/**
 * Puts a line mark on every line the selection touches, or takes it off when every one of those
 * lines already has it. Numbered lines count up from 1. A line keeps its indent.
 */
export function toggleLines(e: Edit, mark: LineMark): Edit {
  const { value, start, end } = e;
  const [from, to] = lineSpan(value, start, end);
  const lines = value.slice(from, to).split("\n");
  const has = lines.every((l) => PREFIX[mark].test(l) || (l.trim() === "" && lines.length > 1));
  let n = 0;
  const flat = mark === "heading" || mark === "quote";
  const next = lines.map((line) => {
    if (line.trim() === "" && lines.length > 1) return line;
    if (has) {
      const m = PREFIX[mark].exec(line)!;
      return (m[1] ?? "") + line.slice(m[0].length);
    }
    const m = ANY_MARK.exec(line);
    const lead = m?.[1] ?? /^\s*/.exec(line)![0];
    const body = line.slice(m ? m[0].length : lead.length);
    n += 1;
    const marker = mark === "heading" ? "## " : mark === "quote" ? "> " : mark === "bullet" ? "- " : mark === "task" ? "- [ ] " : `${n}. `;
    return (flat ? "" : lead) + marker + body;
  });
  const text = next.join("\n");
  const out = value.slice(0, from) + text + value.slice(to);
  // One line with the caret in it: the caret keeps its place in the line's words.
  if (lines.length === 1 && start === end) {
    const moved = text.length - (to - from);
    const caret = Math.max(from, start + moved);
    return { value: out, start: caret, end: caret };
  }
  return { value: out, start: from, end: from + text.length };
}

const URLISH = /^(https?:\/\/|mailto:|www\.)\S+$/i;

/** Makes the selection a link. A selected web address becomes the link's target. */
export function insertLink(e: Edit): Edit {
  const { value, start, end } = e;
  const selected = value.slice(start, end).trim();
  if (selected && URLISH.test(selected)) {
    const text = "link text";
    const piece = `[${text}](${selected})`;
    return { value: value.slice(0, start) + piece + value.slice(end), start: start + 1, end: start + 1 + text.length };
  }
  const text = selected || "link text";
  const url = "https://";
  const piece = `[${text}](${url})`;
  const urlAt = start + text.length + 3;
  return { value: value.slice(0, start) + piece + value.slice(end), start: urlAt, end: urlAt + url.length };
}

/** Fences the selected lines as a code block, or puts an empty block at the caret. */
export function insertCodeBlock(e: Edit): Edit {
  const { value, start, end } = e;
  const [from, to] = start === end ? [start, end] : lineSpan(value, start, end);
  const inner = value.slice(from, to);
  const before = from > 0 && value[from - 1] !== "\n" ? "\n" : "";
  const after = to < value.length && value[to] !== "\n" ? "\n" : "";
  const piece = `${before}\`\`\`\n${inner}\n\`\`\`${after}`;
  const innerAt = from + before.length + 4;
  return { value: value.slice(0, from) + piece + value.slice(to), start: innerAt, end: innerAt + inner.length };
}

/** Runs one toolbar action. */
export function apply(e: Edit, action: Action): Edit {
  switch (action) {
    case "bold":
    case "italic":
    case "code":
    case "strike":
      return toggleInline(e, action);
    case "link":
      return insertLink(e);
    case "codeblock":
      return insertCodeBlock(e);
    default:
      return toggleLines(e, action);
  }
}

const LIST_LINE = /^(\s*)([-*+]|(\d+)([.)]))( +)(\[[ xX]\] +)?/;
const QUOTE_LINE = /^(>+ ?)/;

/**
 * Enter at the end of a list item starts the next item: the same bullet, the next number, an
 * empty task box. Enter on an empty item ends the list. Enter in a quote carries the quote on.
 * Returns null when Enter should do what it always does.
 */
export function continueList(e: Edit): Edit | null {
  const { value, start, end } = e;
  if (start !== end) return null;
  const from = value.lastIndexOf("\n", start - 1) + 1;
  const line = value.slice(from, start);
  // Inside a fenced code block, Enter is only a new line.
  const fences = (value.slice(0, from).match(/^```/gm) ?? []).length;
  if (fences % 2 === 1) return null;
  const list = LIST_LINE.exec(line);
  const quote = list ? null : QUOTE_LINE.exec(line);
  const marker = list?.[0] ?? quote?.[0];
  if (!marker) return null;
  if (line.trim() === marker.trim()) {
    // An empty item or quote line: end the list, leaving a blank line.
    const out = value.slice(0, from) + value.slice(start);
    return { value: out, start: from, end: from };
  }
  let next: string;
  if (list) {
    const [, indent, bullet, num, delim, gap, task] = list;
    const lead = num ? `${Number(num) + 1}${delim}` : bullet;
    next = `${indent}${lead}${gap}${task ? "[ ] " : ""}`;
  } else {
    next = marker;
  }
  const piece = `\n${next}`;
  const out = value.slice(0, start) + piece + value.slice(end);
  const caret = start + piece.length;
  return { value: renumberAfter(out, caret), start: caret, end: caret };
}

/** After a numbered item is put in, the items below it in the same list count on from it. */
function renumberAfter(value: string, caret: number): string {
  const lineStart = value.lastIndexOf("\n", caret - 1) + 1;
  const head = /^(\s*)(\d+)([.)]) /.exec(value.slice(lineStart));
  if (!head) return value;
  const [, indent, num, delim] = head;
  let n = Number(num);
  let pos = value.indexOf("\n", lineStart);
  let out = value;
  while (pos !== -1) {
    const s = pos + 1;
    const e = out.indexOf("\n", s);
    const line = out.slice(s, e === -1 ? out.length : e);
    const m = new RegExp(`^${indent}(\\d+)\\${delim} `).exec(line);
    if (!m) break;
    n += 1;
    const fixed = line.replace(/^(\s*)\d+/, `$1${n}`);
    out = out.slice(0, s) + fixed + out.slice(s + line.length);
    pos = out.indexOf("\n", s);
  }
  return out;
}

const INDENT = "  ";

/**
 * Tab indents, and Shift-Tab outdents, the lines the selection touches, when the selection spans
 * lines or the caret is on a list line. Anywhere else Tab moves focus as usual, so the field never
 * traps the keyboard: returns null then.
 */
export function indent(e: Edit, outdent: boolean): Edit | null {
  const { value, start, end } = e;
  const [from, to] = lineSpan(value, start, end);
  const block = value.slice(from, to);
  const multi = block.includes("\n");
  if (!multi && !LIST_LINE.test(block)) return null;
  const lines = block.split("\n");
  let firstShift = 0;
  let total = 0;
  const next = lines.map((l, i) => {
    if (outdent) {
      const cut = l.startsWith(INDENT) ? INDENT.length : l.startsWith(" ") || l.startsWith("\t") ? 1 : 0;
      if (i === 0) firstShift = -cut;
      total -= cut;
      return l.slice(cut);
    }
    if (i === 0) firstShift = INDENT.length;
    total += INDENT.length;
    return INDENT + l;
  });
  const text = next.join("\n");
  const out = value.slice(0, from) + text + value.slice(to);
  if (!multi) {
    const s = Math.max(from, start + firstShift);
    return { value: out, start: s, end: Math.max(from, end + firstShift) };
  }
  return { value: out, start: Math.max(from, start + firstShift), end: end + total };
}

/** The shortest piece of `before` that changes to make `after`: where it starts and ends, and what replaces it. */
export function changedRange(before: string, after: string): { from: number; to: number; text: string } {
  let a = 0;
  const max = Math.min(before.length, after.length);
  while (a < max && before[a] === after[a]) a += 1;
  let b = 0;
  while (b < max - a && before[before.length - 1 - b] === after[after.length - 1 - b]) b += 1;
  return { from: a, to: before.length - b, text: after.slice(a, after.length - b) };
}

/** A key press the editor answers, read from the parts of a KeyboardEvent it needs. */
export type EditorKey = { key: string; metaKey: boolean; ctrlKey: boolean; shiftKey: boolean; altKey: boolean };

/** The toolbar action a shortcut runs, or null. Cmd on a Mac and Ctrl elsewhere, as `mod` says. */
export function shortcut(k: EditorKey, mac: boolean): Action | null {
  const mod = mac ? k.metaKey && !k.ctrlKey : k.ctrlKey && !k.metaKey;
  if (!mod || k.altKey) return null;
  const key = k.key.toLowerCase();
  if (!k.shiftKey) {
    if (key === "b") return "bold";
    if (key === "i") return "italic";
    if (key === "k") return "link";
    if (key === "e") return "code";
    return null;
  }
  if (key === "x") return "strike";
  if (key === "8" || key === "*") return "bullet";
  if (key === "7" || key === "&") return "numbered";
  if (key === "." || key === ">") return "quote";
  return null;
}
