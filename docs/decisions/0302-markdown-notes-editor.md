# 0302 One Markdown editor for workspace prose, drawn without HTML

## Context

The technical spec (section 4) calls a note "a short Markdown note on a bill", but every place a workspace member wrote prose was a bare textarea, and the saved text showed as plain text with its asterisks and dashes. The owner asked on 2026-11-28 for full Markdown editing with professional editing support and previews on bill annotations, and then for the same editor on every kind of editing.

The fields are a position's condition and notes (K-88), a note on a change between versions (K-194), a comment on a draft (spec section 16), a draft's effect statement, and the note on a workspace invitation. Everything here is written by workspace members, but it is shown to other members and, for positions, to client guests, so it must be safe to draw for a reader who did not write it.

## Decision

**Parser.** `marked` 18.2.0 (MIT, 620 KB unpacked, no dependencies, no network use; under the 1 MB line in AGENTS.md section 7) reads the text as GitHub-flavored Markdown with single line breaks kept. It is used only as a lexer. Its HTML renderer is never called.

**Rendering without HTML.** `components/Markdown.tsx` turns each token into a React element. The page never receives an HTML string and nothing uses `dangerouslySetInnerHTML`, so there is no HTML sanitizer to configure or keep current; React escapes every text node. On top of that:

- A raw HTML token, inline or block, shows as the characters typed.
- An image shows as a link with its alt text, so a note cannot load a picture from a host that would learn who read it.
- A link keeps its target only when it is `http:`, `https:`, or `mailto:`, a Kestrel path (`/...`, not `//host`), or a `#` anchor (`lib/markdown/safe.ts`). The check runs after entities and control characters are taken out, so `java&#09;script:` and `JaVaScRiPt:` are refused. A refused link shows as its words. A link off Kestrel opens in a new tab with `rel="noopener noreferrer nofollow ugc"`.
- Headings drop to `h4` to `h6`, so a note never outranks the page's own headings.
- Nesting deeper than 16 levels shows as plain text.
- Entities typed in the text (`&amp;`, `&#167;`) become their characters; an unknown one stays as typed.

**Editor.** `components/MarkdownEditor.tsx` is one client component. The server sends only the textarea and a one-line Markdown hint, so with scripts off the field posts its text as before. With scripts it adds Write, Preview, and Side by side (shown only when the field is at least 560 px wide, by a container query), a toolbar, shortcuts, list continuation, Tab indent on list lines (anywhere else Tab moves focus, so the field never traps the keyboard), Cmd-Enter or Ctrl-Enter to submit, and a live count against the field's limit. Text over the limit is kept, never cut (decision 0143). Every change goes through `document.execCommand("insertText")` on the smallest changed range, so the browser's Undo and Redo take it back; where the command is missing, `setRangeText` and an `input` event stand in. The transforms are pure functions in `lib/markdown/edit.ts`. Inside the editor, Cmd-K or Ctrl-K makes a link, as in most editors, and does not open search: the editor marks the key press handled, and the site's shortcut handler skips a handled key (K-34). Search still opens with Cmd-K anywhere else.

**Plain text.** The effect statement goes into the Word file and the report PDF exactly as typed, and an invitation's note goes into the invitation email as typed, so both use the editor with `markdown={false}`: the same field, keys for lists, indents, and the count, and no formatting toolbar, preview, or hint. The bill text sections on the drafting screen stay plain textareas: the redline and the printed line numbers depend on their exact text.

**Code.** Inline code and code blocks are set in JetBrains Mono on `--sunk`. Design spec section 3 keeps the monospace face for bill numbers and keyboard hints; code in a note is literal text in the same sense, and the design spec now says so.

## Consequence

Notes, conditions, and comments read as formatted text everywhere they show, for editors, viewers, and client guests alike. Text saved before this change is plain text, which is valid Markdown and draws the same, except that a single `*` or `_` pair now makes emphasis. Slack alerts, the MCP server, and report files still carry the Markdown as typed. The client bundle grows by `marked` (about 40 KB minified).
