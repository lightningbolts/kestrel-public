// K-213: the shared Markdown editor and the renderer behind every saved note (decision 0302).
// The renderer lets no raw HTML and no unsafe link through; the toolbar's transforms, list
// continuation, and Tab indent change only what they act on; and before scripts run the editor
// is a plain textarea that still posts its text. Pure functions and renders, no database.
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { Markdown } from "@/components/Markdown";
import { MarkdownEditor } from "@/components/MarkdownEditor";
import {
  apply,
  changedRange,
  continueList,
  indent,
  insertLink,
  shortcut,
  toggleInline,
  toggleLines,
  type Edit,
} from "@/lib/markdown/edit";
import { decodeEntities, safeHref } from "@/lib/markdown/safe";

const md = (s: string) => renderToStaticMarkup(<Markdown source={s} />);

/** An edit written with `|` for a caret, or `[` and `]` around a selection. */
function at(marked: string): Edit {
  if (marked.includes("|")) {
    const start = marked.indexOf("|");
    return { value: marked.replace("|", ""), start, end: start };
  }
  const start = marked.indexOf("[");
  const end = marked.indexOf("]") - 1;
  return { value: marked.replace("[", "").replace("]", ""), start, end };
}

/** The same notation back, so a test reads as before and after. */
function show(e: Edit): string {
  if (e.start === e.end) return e.value.slice(0, e.start) + "|" + e.value.slice(e.start);
  return e.value.slice(0, e.start) + "[" + e.value.slice(e.start, e.end) + "]" + e.value.slice(e.end);
}

describe("the renderer never passes raw HTML", () => {
  it("shows tags as the characters typed", () => {
    const html = md('<script>alert(1)</script> and <img src=x onerror="alert(2)"> <b>bold</b>');
    expect(html).not.toMatch(/<script|<img|<b>/);
    expect(html).toContain("&lt;script&gt;");
    expect(html).toContain("&lt;img src=x onerror=&quot;alert(2)&quot;&gt;");
  });

  it("shows a block of HTML as text too", () => {
    const html = md('<div onclick="steal()">\nhi\n</div>\n\n<iframe src="https://e.com"></iframe>');
    expect(html).not.toMatch(/<div onclick|<iframe/);
    expect(html).toContain("&lt;iframe");
  });

  it("keeps HTML inside code as text", () => {
    expect(md("`<i>x</i>`")).toContain("<code>&lt;i&gt;x&lt;/i&gt;</code>");
    expect(md("```\n<svg onload=x>\n```")).toContain("<pre><code>&lt;svg onload=x&gt;</code></pre>");
  });

  it("draws an image as a link, never as an image", () => {
    const html = md('![chart](https://e.com/p.png "Chart")');
    expect(html).not.toContain("<img");
    expect(html).toContain('<a href="https://e.com/p.png" title="Chart"');
    expect(html).toContain(">chart</a>");
  });
});

describe("links go only to safe places", () => {
  it.each([
    ["javascript:alert(1)"],
    ["JaVaScRiPt:alert(1)"],
    ["java\tscript:alert(1)"],
    [" javascript:alert(1)"],
    ["&#106;avascript:alert(1)"],
    ["data:text/html;base64,PHNjcmlwdD4="],
    ["vbscript:msgbox(1)"],
    ["file:///etc/passwd"],
    ["//evil.example/x"],
    ["/\\evil.example"],
    ["no-scheme.example"],
    [""],
  ])("refuses %j", (href) => {
    expect(safeHref(href)).toBeNull();
  });

  it.each([
    ["https://app.leg.wa.gov/billsummary?BillNumber=1110"],
    ["http://example.com"],
    ["mailto:staff@example.org"],
    ["/w/firm/bills/123"],
    ["#change-2"],
  ])("keeps %j", (href) => {
    expect(safeHref(href)).toBe(href);
  });

  it("shows an unsafe link's words with no link", () => {
    const html = md("[click me](javascript:alert(1)) and [here](data:text/html,x)");
    expect(html).not.toContain("<a");
    expect(html).not.toContain("javascript");
    expect(html).toContain("click me");
  });

  it("opens a link off Kestrel with no referrer and no link credit", () => {
    const html = md("[RCW](https://app.leg.wa.gov/rcw/) and [bill](/w/firm/bills/1)");
    expect(html).toContain('<a href="https://app.leg.wa.gov/rcw/" rel="noopener noreferrer nofollow ugc" target="_blank">');
    expect(html).toContain('<a href="/w/firm/bills/1">');
  });

  it("cannot break out of the href with quotes", () => {
    const html = md('[a](https://x.com" onmouseover="alert(1))');
    expect(html).not.toMatch(/<a [^>]*onmouseover/);
  });

  it("links a bare web address", () => {
    expect(md("See www.leg.wa.gov today")).toContain('<a href="http://www.leg.wa.gov"');
  });
});

describe("the renderer draws the Markdown a note uses", () => {
  it("draws emphasis, code, strikethrough, and line breaks", () => {
    expect(md("**strong** _em_ ~~gone~~ `code`\nnext line")).toBe(
      '<div class="md"><p><strong>strong</strong> <em>em</em> <del>gone</del> <code>code</code><br/>next line</p></div>',
    );
  });

  it("keeps a heading below the page's own headings", () => {
    const html = md("# One\n\n## Two\n\n### Three");
    expect(html).not.toMatch(/<h[123]/);
    expect(html).toContain("<h4>One</h4><h5>Two</h5><h6>Three</h6>");
  });

  it("draws lists, task lists, numbered lists from their first number, quotes, and tables", () => {
    expect(md("- a\n- b")).toContain("<ul><li>a</li><li>b</li></ul>");
    expect(md("3. c\n4. d")).toContain('<ol start="3"><li>c</li><li>d</li></ol>');
    expect(md("- [x] filed")).toContain('<li class="md-task"><input type="checkbox" disabled=""');
    expect(md("> quoted")).toContain("<blockquote><p>quoted</p></blockquote>");
    const table = md("| Bill | Grade |\n|:--|--:|\n| HB 1 | Support |");
    expect(table).toContain('<th class="md-left">Bill</th><th class="md-right">Grade</th>');
    expect(table).toContain('<td class="md-left">HB 1</td>');
  });

  it("turns entities into characters, and never into markup", () => {
    expect(md("Fees &amp; costs, &sect; 3, &#167; 4")).toContain("Fees &amp; costs, § 3, § 4");
    expect(md("&lt;script&gt;")).toContain("&lt;script&gt;");
    expect(md("&lt;script&gt;")).not.toContain("<script");
    expect(decodeEntities("&#0; &#xD800; &bogus;")).toBe("� � &bogus;");
  });

  it("draws nothing for empty text", () => {
    expect(md("")).toBe("");
    expect(md("   \n ")).toBe("");
  });

  it("stops at a safe depth on deeply nested quotes", () => {
    const html = md(">".repeat(200) + " deep");
    expect(html.split("<blockquote>").length - 1).toBeLessThanOrEqual(17);
    expect(html).toContain("deep");
  });
});

describe("toolbar transforms", () => {
  it("wraps the selection in bold, italic, code, and strikethrough", () => {
    expect(show(apply(at("Fund [the ratio] now"), "bold"))).toBe("Fund **[the ratio]** now");
    expect(show(apply(at("Fund [the ratio] now"), "italic"))).toBe("Fund *[the ratio]* now");
    expect(show(apply(at("Run [make test]"), "code"))).toBe("Run `[make test]`");
    expect(show(apply(at("[old]"), "strike"))).toBe("~~[old]~~");
  });

  it("takes the mark off when it is already there, inside or outside the selection", () => {
    expect(show(toggleInline(at("Fund **[the ratio]** now"), "bold"))).toBe("Fund [the ratio] now");
    expect(show(toggleInline(at("Fund [**the ratio**] now"), "bold"))).toBe("Fund [the ratio] now");
  });

  it("leaves spaces the reader selected outside the mark", () => {
    expect(show(toggleInline(at("a[ word ]b"), "bold"))).toBe("a **[word]** b");
  });

  it("puts placeholder words in an empty mark, selected so typing replaces them", () => {
    expect(show(toggleInline(at("Say |"), "bold"))).toBe("Say **[bold text]**");
  });

  it("does not take italic off a bold word", () => {
    expect(show(toggleInline(at("**[word]**"), "italic"))).toBe("***[word]***");
    expect(show(toggleInline(at("***[word]***"), "italic"))).toBe("**[word]**");
  });

  it("makes every selected line a list item, and numbers them from 1", () => {
    expect(show(toggleLines(at("[one\ntwo\nthree]"), "bullet"))).toBe("[- one\n- two\n- three]");
    expect(show(toggleLines(at("[one\ntwo]"), "numbered"))).toBe("[1. one\n2. two]");
    expect(show(toggleLines(at("[one\ntwo]"), "task"))).toBe("[- [ ] one\n- [ ] two]");
  });

  it("turns one kind of list into another, and takes a list off when every line has it", () => {
    expect(show(toggleLines(at("[- one\n- two]"), "numbered"))).toBe("[1. one\n2. two]");
    expect(show(toggleLines(at("[- one\n- two]"), "bullet"))).toBe("[one\ntwo]");
  });

  it("keeps a list line's indent, and skips blank lines in a selection", () => {
    expect(show(toggleLines(at("[  one\n\n  two]"), "bullet"))).toBe("[  - one\n\n  - two]");
  });

  it("heads or quotes the caret's line and keeps the caret in its words", () => {
    expect(show(toggleLines(at("Intro\nKey po|ints\nEnd"), "heading"))).toBe("Intro\n## Key po|ints\nEnd");
    expect(show(toggleLines(at("## Key po|ints"), "heading"))).toBe("Key po|ints");
    expect(show(toggleLines(at("Quo|te"), "quote"))).toBe("> Quo|te");
  });

  it("does not take in the next line when the selection ends at its start", () => {
    expect(show(toggleLines(at("[one\n]two"), "bullet"))).toBe("[- one]\ntwo");
  });

  it("makes a link, selecting the address to type over", () => {
    expect(show(insertLink(at("See [the bill]")))).toBe("See [the bill]([https://])");
    expect(show(insertLink(at("|")))).toBe("[link text]([https://])");
  });

  it("uses a selected web address as the link's target", () => {
    expect(show(insertLink(at("[https://leg.wa.gov]")))).toBe("[[link text]](https://leg.wa.gov)");
  });

  it("fences the selected lines as a code block", () => {
    expect(show(apply(at("Intro\n[a\nb]\nEnd"), "codeblock"))).toBe("Intro\n```\n[a\nb]\n```\nEnd");
    expect(show(apply(at("Intro |"), "codeblock"))).toBe("Intro \n```\n|\n```");
  });
});

describe("Enter continues a list", () => {
  it("starts the next bullet, number, or task", () => {
    expect(show(continueList(at("- one|"))!)).toBe("- one\n- |");
    expect(show(continueList(at("  * nested|"))!)).toBe("  * nested\n  * |");
    expect(show(continueList(at("9. nine|"))!)).toBe("9. nine\n10. |");
    expect(show(continueList(at("1) one|"))!)).toBe("1) one\n2) |");
    expect(show(continueList(at("- [x] done|"))!)).toBe("- [x] done\n- [ ] |");
    expect(show(continueList(at("> quoted|"))!)).toBe("> quoted\n> |");
  });

  it("counts on the items below a new numbered item", () => {
    expect(show(continueList(at("1. a|\n2. b\n3. c\n\nafter"))!)).toBe("1. a\n2. |\n3. b\n4. c\n\nafter");
  });

  it("ends the list on an empty item", () => {
    expect(show(continueList(at("- one\n- |"))!)).toBe("- one\n|");
    expect(show(continueList(at("1. one\n2. |"))!)).toBe("1. one\n|");
  });

  it("leaves Enter alone outside a list, with a selection, and in a code block", () => {
    expect(continueList(at("plain|"))).toBeNull();
    expect(continueList(at("- [one]"))).toBeNull();
    expect(continueList(at("```\n- in code|"))).toBeNull();
  });
});

describe("Tab indents list lines and never traps the keyboard", () => {
  it("indents and outdents a list line, keeping the caret's place", () => {
    expect(show(indent(at("- it|em"), false)!)).toBe("  - it|em");
    expect(show(indent(at("  - it|em"), true)!)).toBe("- it|em");
  });

  it("indents every line of a selection that spans lines", () => {
    expect(show(indent(at("[a\nb]"), false)!)).toBe("  [a\n  b]");
  });

  it("lets Tab move focus on a plain line", () => {
    expect(indent(at("plain te|xt"), false)).toBeNull();
  });
});

describe("keys", () => {
  const k = (key: string, mods: Partial<{ meta: boolean; ctrl: boolean; shift: boolean; alt: boolean }> = {}) => ({
    key,
    metaKey: !!mods.meta,
    ctrlKey: !!mods.ctrl,
    shiftKey: !!mods.shift,
    altKey: !!mods.alt,
  });

  it("uses Cmd on a Mac and Ctrl elsewhere", () => {
    expect(shortcut(k("b", { meta: true }), true)).toBe("bold");
    expect(shortcut(k("b", { ctrl: true }), true)).toBeNull();
    expect(shortcut(k("i", { ctrl: true }), false)).toBe("italic");
    expect(shortcut(k("K", { ctrl: true }), false)).toBe("link");
    expect(shortcut(k("e", { ctrl: true }), false)).toBe("code");
  });

  it("maps the shifted list, quote, and strike keys", () => {
    expect(shortcut(k("8", { meta: true, shift: true }), true)).toBe("bullet");
    expect(shortcut(k("&", { meta: true, shift: true }), true)).toBe("numbered");
    expect(shortcut(k(".", { meta: true, shift: true }), true)).toBe("quote");
    expect(shortcut(k("x", { meta: true, shift: true }), true)).toBe("strike");
  });

  it("ignores plain letters and Alt chords", () => {
    expect(shortcut(k("b"), true)).toBeNull();
    expect(shortcut(k("b", { meta: true, alt: true }), true)).toBeNull();
  });
});

describe("changedRange", () => {
  it("finds the one piece that changed, so Undo takes back only that", () => {
    expect(changedRange("Fund the ratio now", "Fund **the ratio** now")).toEqual({ from: 5, to: 14, text: "**the ratio**" });
    expect(changedRange("abc", "abc")).toEqual({ from: 3, to: 3, text: "" });
    expect(changedRange("aXXb", "ab")).toEqual({ from: 1, to: 3, text: "" });
  });
});

describe("before scripts run", () => {
  it("is a plain textarea that posts its text, with a Markdown hint", () => {
    const html = renderToStaticMarkup(<MarkdownEditor name="notes" id="n" defaultValue="Hello **there**" limit={2000} />);
    expect(html).toContain('<textarea name="notes" id="n" rows="4" class="md-field">Hello **there**</textarea>');
    expect(html).not.toContain('role="toolbar"');
    expect(html).not.toContain("Preview");
    expect(html).toContain("Markdown:");
    // The count changes as one types, so it waits for scripts.
    expect(html).not.toContain("of 2,000");
  });

  it("passes the form's own attributes through", () => {
    const html = renderToStaticMarkup(
      <MarkdownEditor name="body" id="comment" required maxLength={4000} aria-label="Comment" aria-invalid />,
    );
    expect(html).toMatch(/<textarea[^>]* required=""/);
    expect(html).toContain('maxLength="4000"');
    expect(html).toContain('aria-label="Comment"');
    expect(html).toContain('aria-invalid="true"');
  });

  it("drops the Markdown hint for plain text", () => {
    const html = renderToStaticMarkup(<MarkdownEditor id="effect" markdown={false} value="x" onValueChange={() => {}} />);
    expect(html).toContain('<textarea id="effect" rows="4" class="md-field">x</textarea>');
    expect(html).not.toContain("Markdown");
  });
});
