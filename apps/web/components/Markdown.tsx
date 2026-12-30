// A note, comment, or condition a workspace member wrote, drawn from its Markdown (K-213,
// decision 0302). `marked` only reads the text into tokens; this file turns each token into a
// React element, so the page never receives an HTML string. Raw HTML in a note shows as the
// characters typed, images show as links, and a link whose target is not a web page, an email
// address, or a Kestrel page shows as its words alone (lib/markdown/safe.ts). Headings drop to
// the small sizes so a note never outranks the page's own headings. Usable on the server and in
// the browser alike.
import { Lexer, walkTokens, type Token, type Tokens } from "marked";
import { Fragment, type ReactNode } from "react";
import { decodeEntities, isExternal, safeHref } from "@/lib/markdown/safe";

/** Deeper nesting than this (a quote in a quote in a list ...) shows as plain text. */
const MAX_DEPTH = 16;

/** A fenced code block's own element; the Ask Kestrel answer adds a copy button here (K-798). */
export type CodeRenderer = (code: string) => ReactNode;

/** The tokens for a piece of Markdown: GitHub's flavor, with a single line break kept. */
export function lex(source: string): Token[] {
  return Lexer.lex(source, { gfm: true, breaks: true });
}

const HEADING = ["h4", "h5", "h6", "h6", "h6", "h6"] as const;

function inline(tokens: Token[] | undefined, depth: number): ReactNode[] {
  return (tokens ?? []).map((t, i) => inlineToken(t, i, depth));
}

function linkTo(href: string | null, title: string | null | undefined, children: ReactNode, key: number): ReactNode {
  const safe = safeHref(href);
  if (!safe) return <span key={key}>{children}</span>;
  const external = isExternal(safe);
  return (
    <a
      key={key}
      href={safe}
      title={title ? decodeEntities(title) : undefined}
      rel={external ? "noopener noreferrer nofollow ugc" : undefined}
      target={external ? "_blank" : undefined}
    >
      {children}
    </a>
  );
}

function inlineToken(t: Token, key: number, depth: number): ReactNode {
  if (depth > MAX_DEPTH) return <span key={key}>{t.raw}</span>;
  switch (t.type) {
    case "text": {
      const tt = t as Tokens.Text;
      return tt.tokens?.length ? <Fragment key={key}>{inline(tt.tokens, depth + 1)}</Fragment> : decodeEntities(tt.text);
    }
    case "escape":
      return decodeEntities((t as Tokens.Escape).text);
    case "strong":
      return <strong key={key}>{inline((t as Tokens.Strong).tokens, depth + 1)}</strong>;
    case "em":
      return <em key={key}>{inline((t as Tokens.Em).tokens, depth + 1)}</em>;
    case "del":
      return <del key={key}>{inline((t as Tokens.Del).tokens, depth + 1)}</del>;
    case "codespan":
      return <code key={key}>{decodeEntities((t as Tokens.Codespan).text)}</code>;
    case "br":
      return <br key={key} />;
    case "link": {
      const l = t as Tokens.Link;
      return linkTo(l.href, l.title, inline(l.tokens, depth + 1), key);
    }
    case "image": {
      // No images: a picture in a note could load from anywhere and tell that host who read it.
      const im = t as Tokens.Image;
      return linkTo(im.href, im.title, im.text ? decodeEntities(im.text) : "Image", key);
    }
    case "checkbox":
      return (
        <input key={key} type="checkbox" checked={(t as Tokens.Checkbox).checked} disabled readOnly aria-label="Task" />
      );
    case "html":
      // Raw HTML is never markup: it shows as the characters typed.
      return (t as Tokens.HTML).text;
    default:
      return <span key={key}>{"text" in t && typeof t.text === "string" ? decodeEntities(t.text) : t.raw}</span>;
  }
}

function block(tokens: Token[], depth: number, renderCode?: CodeRenderer): ReactNode[] {
  return tokens.map((t, i) => blockToken(t, i, depth, renderCode)).filter((n) => n !== null);
}

function blockToken(t: Token, key: number, depth: number, renderCode?: CodeRenderer): ReactNode {
  if (depth > MAX_DEPTH) return <p key={key}>{t.raw}</p>;
  switch (t.type) {
    case "space":
    case "def":
      return null;
    case "paragraph":
      return <p key={key}>{inline((t as Tokens.Paragraph).tokens, depth + 1)}</p>;
    case "heading": {
      const h = t as Tokens.Heading;
      const Tag = HEADING[Math.min(5, Math.max(0, h.depth - 1))]!;
      return <Tag key={key}>{inline(h.tokens, depth + 1)}</Tag>;
    }
    case "code":
      return renderCode ? (
        <Fragment key={key}>{renderCode((t as Tokens.Code).text)}</Fragment>
      ) : (
        <pre key={key}>
          <code>{(t as Tokens.Code).text}</code>
        </pre>
      );
    case "blockquote":
      return <blockquote key={key}>{block((t as Tokens.Blockquote).tokens, depth + 1, renderCode)}</blockquote>;
    case "hr":
      return <hr key={key} />;
    case "list": {
      const l = t as Tokens.List;
      const items = l.items.map((it, i) => (
        <li key={i} className={it.task ? "md-task" : undefined}>
          {it.loose ? block(it.tokens, depth + 1, renderCode) : listTight(it.tokens, depth + 1, renderCode)}
        </li>
      ));
      if (l.ordered) {
        const start = typeof l.start === "number" ? l.start : Number(l.start) || 1;
        return (
          <ol key={key} start={start === 1 ? undefined : start}>
            {items}
          </ol>
        );
      }
      return <ul key={key}>{items}</ul>;
    }
    case "table": {
      const tb = t as Tokens.Table;
      const align = (a: Tokens.TableCell["align"]) => (a ? `md-${a}` : undefined);
      // K-850: a short body cell (a date, a vote) marked by numericColumns stays on one line.
      const cell = (c: Tokens.TableCell) =>
        [align(c.align), (c as ShortCell).short ? "md-nowrap" : undefined].filter(Boolean).join(" ") || undefined;
      return (
        <div key={key} className="md-table">
          <table>
            <thead>
              <tr>
                {tb.header.map((c, i) => (
                  <th key={i} className={align(c.align)}>
                    {inline(c.tokens, depth + 1)}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {tb.rows.map((r, i) => (
                <tr key={i}>
                  {r.map((c, j) => (
                    <td key={j} className={cell(c)}>
                      {inline(c.tokens, depth + 1)}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      );
    }
    case "html":
      return <p key={key}>{(t as Tokens.HTML).text}</p>;
    case "text": {
      const tt = t as Tokens.Text;
      return <p key={key}>{tt.tokens ? inline(tt.tokens, depth + 1) : decodeEntities(tt.text)}</p>;
    }
    default:
      return <p key={key}>{t.raw}</p>;
  }
}

/** A tight list item's words sit in the item itself, not in a paragraph. */
function listTight(tokens: Token[], depth: number, renderCode?: CodeRenderer): ReactNode[] {
  return tokens.map((t, i) => {
    if (t.type === "text") {
      const tt = t as Tokens.Text;
      return tt.tokens ? <Fragment key={i}>{inline(tt.tokens, depth + 1)}</Fragment> : decodeEntities(tt.text);
    }
    if (t.type === "checkbox") return inlineToken(t, i, depth);
    return blockToken(t, i, depth, renderCode);
  });
}

/** Rendered Markdown in the shared note style. Empty text draws nothing. */
type ShortCell = Tokens.TableCell & { short?: boolean };

export function Markdown({
  source,
  className,
  renderCode,
  allowedLinks,
  numericColumns,
}: {
  source: string | null | undefined;
  className?: string;
  numericColumns?: boolean;
  allowedLinks?: ReadonlySet<string>;
  /** Draws a fenced code block; the answer's copy button lives here (K-798). */
  renderCode?: CodeRenderer;
}) {
  if (!source || !source.trim()) return null;
  const tokens = lex(source);
  if (numericColumns || allowedLinks) walkTokens(tokens, token => {
    if (numericColumns && token.type === "table") {
      const table = token as Tokens.Table;
      table.header.forEach((header, i) => {
        const values = table.rows.map(row => row[i]!.text.trim()).filter(value => value && value !== "—");
        if (values.length && values.every(value => /^[+−-]?[$£€]?\d[\d,]*(?:\.\d+)?%?$/.test(value))) {
          header.align = "right";
          for (const row of table.rows) row[i]!.align = "right";
        }
        for (const row of table.rows) if (!row[i]!.align && row[i]!.text.trim().length <= 16) (row[i] as ShortCell).short = true;
      });
    }
    if (!allowedLinks) return;
    if ((token.type === "link" || token.type === "image") && !allowedLinks.has(token.href)) token.href = "";
  });
  return <div className={className ? `md ${className}` : "md"}>{block(tokens, 0, renderCode)}</div>;
}
