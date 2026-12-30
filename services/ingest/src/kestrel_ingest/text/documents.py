"""Bill text from versions published as HTML pages or Word files (decision 0091).

South Carolina, Minnesota, Virginia, West Virginia and Puerto Rico publish some or all of their
bill versions only as an HTML page or a Word document. These have no printed page and line, so
a version read here has no line table and no page count, like a PDF with no margin numbers
(decision 0077). Kestrel never invents line numbers.

- `extract_html`: the bill text of a legislature's HTML page. Navigation, the status sheet, and
  other boilerplate are left out: the text is read from the page's bill text element when it
  has one Kestrel knows (`_content_root`). A bare fragment with no `<html>` or `<body>`
  (Virginia's version files) is all bill text. South Carolina's pages that are not Word exports
  have no such element; their text is what follows the "(Text matches printed bills ...)" note,
  up to the page footer (`_after_marker`, K-251). Any other full page with no known bill text
  element reads as no text, so the job fails it for good rather than store a site's menus as a
  bill. Inside the text, scripts, forms, and screen-reader-only labels are dropped. Each
  paragraph-level element (p, div, li, a table row, a heading) is one paragraph; spaces inside
  a paragraph collapse. Inside a bill text element, each line of a `<pre>` is one paragraph,
  and Alaska's printed line numbers are dropped (K-251).
- `extract_docx`: the paragraphs of a .docx main document (`word/document.xml`), read with
  `zipfile` and the stdlib XML parser, each with its automatic number ("DD.", "(a)") from
  `word/numbering.xml`. Text a tracked change deletes is left out.
- `extract_doc`: the main document text of a Word 97-2003 .doc, read from its piece table. The
  compound file is read by `_Cfb` below, so no dependency is needed. A .doc keeps its
  automatic paragraph numbers in list tables this reader does not read, so they are missing.

All three return the text with paragraphs separated by newlines, the shape `sections.split`
expects. The bytes decide the format, not the media type the source lists.
"""

from __future__ import annotations

import io
import re
import struct
import zipfile
from collections.abc import Iterator
from html.parser import HTMLParser
from xml.etree import ElementTree

from kestrel_ingest.text.pdf_lines import BillText

_SPACE = re.compile(r"\s+")

# Elements whose start and end break a paragraph.
_BLOCKS = frozenset(
    "address article aside blockquote body center dd div dl dt fieldset figcaption figure h1 h2"
    " h3 h4 h5 h6 hr html li main ol p pre section table tbody td tfoot th thead tr ul".split()
)
# Elements never part of the bill text, with everything inside them.
_SKIP = frozenset(
    "button form head header footer iframe nav noscript object script select style svg"
    " template textarea title".split()
)
# Classes and ids of elements that are not bill text, with everything inside them: Bootstrap's
# screen-reader-only labels (Minnesota's "new text begin"), print-hidden page chrome, and
# Minnesota's column of printed line numbers, which repeats the numbers outside the text, and
# South Carolina's legend for stricken and new matter ("Indicates Matter Stricken", K-251).
_SKIP_CLASSES = frozenset(
    {
        "sr-only",
        "d-print-none",
        "statusCoverSheet",
        "sc_coversheet_stricken",
        "sc_coversheet_underline",
    }
)
_SKIP_IDS = frozenset({"line_numbers"})
# Void elements: no end tag, so they never enter the open-element stack.
_VOID = frozenset("area base br col embed hr img input link meta param source track wbr".split())


_WORD_SECTION = re.compile(r"^WordSection\d+$")


# Alaska's bill text page (`/basis/Bill/Text/<session>?Hsid=HB0002A`) prints the bill as a `<pre>`
# inside `div#draftOverlay`, one printed line per line, each opening with its two-digit line
# number: in a `span.unselectable` ("02 "), or bare at the top of a page ("01from consuming").
_NUMBERED_ROOT_IDS = frozenset({"draftOverlay"})
_LINE_NUMBER = re.compile(r"^\d\d ?")
_LINE_BREAK = re.compile(r"\r\n|\r|\n")


def _content_root(tag: str, attrs: dict[str, str]) -> bool:
    """The element holding a page's bill text, when the page has one Kestrel knows:
    Minnesota's `div#document`, Alaska's `div#draftOverlay` (K-251), and a Word export (South
    Carolina's pages, West Virginia's amendments), whose text sits in `div.WordSection1`,
    `div.WordSection2`, and so on. South Carolina's bill page wraps its status sheet in a
    `statusCoverSheet` div with the same class, which `_SKIP_CLASSES` leaves out."""
    classes = set(attrs.get("class", "").split())
    if tag != "div":
        return False
    if attrs.get("id") in ("document", *_NUMBERED_ROOT_IDS):
        return True
    return any(_WORD_SECTION.match(c) for c in classes) and "statusCoverSheet" not in classes


# South Carolina prints this note between a page's status sheet and its bill text, on Word
# exports and on the pages that are not (older bill pages, newer earlier-version pages). The
# page footer follows the text.
_SC_MARKER = re.compile(
    r"^\(Text matches printed bills\. Document has been reformatted to meet World Wide Web"
    r" specifications\.\)$"
)
_SC_FOOTER = "This web page was last updated"


def _after_marker(paragraphs: list[str]) -> list[str]:
    """South Carolina's bill text on a page that is not a Word export: the paragraphs after
    the "(Text matches printed bills ...)" note, up to the page footer. No paragraphs without
    the note."""
    for i, para in enumerate(paragraphs):
        if _SC_MARKER.match(para):
            text = paragraphs[i + 1 :]
            for j, rest in enumerate(text):
                if rest.startswith(_SC_FOOTER):
                    return text[:j]
            return text
    return []


class _HtmlText(HTMLParser):
    """Collects paragraphs from the whole body (`body`) and from known bill text elements
    (`content`), so the caller can prefer the latter."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.stack: list[tuple[str, bool, bool]] = []  # tag, skipped, opens a content root
        self.skip = 0
        self.in_content = 0
        self.numbered = 0  # inside a root whose lines open with printed line numbers
        self.pre = 0  # inside a <pre>
        self.full_page = False  # an <html> or <body> tag was seen
        self.body: list[str] = []
        self.content: list[str] = []
        self._para: list[str] = []
        self._cpara: list[str] = []

    def _break(self) -> None:
        for buf, out in ((self._para, self.body), (self._cpara, self.content)):
            text = _SPACE.sub(" ", "".join(buf)).strip()
            if self.numbered and out is self.content:
                text = _LINE_NUMBER.sub("", text).strip()
            if text:
                out.append(text)
            buf.clear()

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        a = {k: v or "" for k, v in attrs}
        if tag in ("html", "body"):
            self.full_page = True
        if tag == "br":
            # Minnesota marks each printed line end with a <br> hidden on small screens: a
            # line wrap inside a paragraph, not a paragraph break.
            if not self.skip and "d-none" not in a.get("class", "").split():
                self._break()
            elif not self.skip:
                self._data(" ")
            return
        if tag in _VOID:
            if tag == "hr" and not self.skip:
                self._break()
            return
        skipped = (
            tag in _SKIP
            or bool(_SKIP_CLASSES & set(a.get("class", "").split()))
            or a.get("id") in _SKIP_IDS
            or a.get("aria-hidden") == "true"
        )
        root = not self.skip and not skipped and _content_root(tag, a)
        if tag in _BLOCKS and not self.skip:
            self._break()
        self.stack.append((tag, skipped, root))
        self.skip += skipped
        self.in_content += root
        if root and a.get("id") in _NUMBERED_ROOT_IDS:
            self.numbered += 1
        if tag == "pre":
            self.pre += 1

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.handle_starttag(tag, attrs)
        if tag not in _VOID:
            self.handle_endtag(tag)

    def handle_endtag(self, tag: str) -> None:
        if tag in _VOID or not any(t == tag for t, _, _ in self.stack):
            return  # a stray end tag
        # Close every element left open inside this one (HTML lets <p> and <li> go unclosed).
        while self.stack:
            t, skipped, root = self.stack.pop()
            if t in _BLOCKS and not self.skip:
                self._break()
            self.skip -= skipped
            if t == "pre":
                self.pre -= 1
            if root:
                self._break()
                self.in_content -= 1
                if self.numbered and not self.in_content:
                    self.numbered = 0
            if t == tag:
                break

    def _data(self, data: str) -> None:
        self._para.append(data)
        if self.in_content:
            self._cpara.append(data)

    def handle_data(self, data: str) -> None:
        if self.skip:
            return
        if self.pre and self.in_content:
            # Each line of a preformatted bill text is one paragraph.
            first, *rest = _LINE_BREAK.split(data)
            self._data(first)
            for line in rest:
                self._break()
                self._data(line)
        else:
            self._data(data)

    def close(self) -> None:
        super().close()
        self._break()


def _decode(body: bytes) -> str:
    if body.startswith(b"\xef\xbb\xbf"):
        body = body[3:]
    try:
        return body.decode("utf-8")
    except UnicodeDecodeError:
        return body.decode("cp1252", "replace")


def is_html(body: bytes) -> bool:
    """True when the bytes read as markup: the first character that is not a space is '<'."""
    head = body[:512].lstrip(b"\xef\xbb\xbf \t\r\n")
    return head.startswith(b"<")


def extract_html(body: bytes) -> BillText:
    parser = _HtmlText()
    parser.feed(_decode(body))
    parser.close()
    if parser.content:
        paragraphs = parser.content
    elif parser.full_page:
        paragraphs = _after_marker(parser.body)
    else:
        paragraphs = parser.body
    return BillText("\n".join(paragraphs), (), None)


# Word's main document namespace.
_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


def is_docx(body: bytes) -> bool:
    if not body.startswith(b"PK\x03\x04"):
        return False
    try:
        with zipfile.ZipFile(io.BytesIO(body)) as z:
            return "word/document.xml" in z.namelist()
    except zipfile.BadZipFile:
        return False


# Markup compatibility: a text box is stored twice, once in `mc:Choice` and once in its
# `mc:Fallback`; only the first is read.
_MC_FALLBACK = "{http://schemas.openxmlformats.org/markup-compatibility/2006}Fallback"


def _docx_runs(el: ElementTree.Element) -> Iterator[str]:
    """The text of one paragraph's own runs, in document order. A paragraph nested inside it (in
    a text box) is read on its own, so it is not entered here. A tracked deletion or move away
    (`w:del`, `w:moveFrom`) is skipped; field codes sit in `w:instrText`, which is not read."""
    for child in el:
        tag = child.tag
        if tag in (f"{_W}p", f"{_W}del", f"{_W}moveFrom", _MC_FALLBACK):
            continue
        if tag == f"{_W}t":
            yield child.text or ""
        elif tag in (f"{_W}tab", f"{_W}ptab"):
            yield " "
        elif tag in (f"{_W}br", f"{_W}cr"):
            yield "\n"
        elif tag == f"{_W}noBreakHyphen":
            yield "-"
        else:
            yield from _docx_runs(child)


def _roman(n: int) -> str:
    out = []
    for value, digits in (
        (1000, "m"), (900, "cm"), (500, "d"), (400, "cd"), (100, "c"), (90, "xc"),
        (50, "l"), (40, "xl"), (10, "x"), (9, "ix"), (5, "v"), (4, "iv"), (1, "i"),
    ):  # fmt: skip
        while n >= value:
            out.append(digits)
            n -= value
    return "".join(out)


def _letter(n: int) -> str:
    """Word's letter numbering: a to z, then aa to zz, and so on."""
    return chr(ord("a") + (n - 1) % 26) * ((n - 1) // 26 + 1)


def _format_number(n: int, fmt: str) -> str | None:
    if fmt in ("decimal", "decimalZero"):
        return f"{n:02d}" if fmt == "decimalZero" else str(n)
    if fmt == "lowerLetter":
        return _letter(n)
    if fmt == "upperLetter":
        return _letter(n).upper()
    if fmt == "lowerRoman":
        return _roman(n)
    if fmt == "upperRoman":
        return _roman(n).upper()
    return None  # a bullet, "none", or a format Kestrel does not print: no label


def _val(el: ElementTree.Element | None, tag: str) -> str | None:
    child = el.find(f"{_W}{tag}") if el is not None else None
    return child.get(f"{_W}val") if child is not None else None


class _Numbering:
    """Word's automatic paragraph numbers ("DD.", "(a)", "1."), which a .docx stores in
    `word/numbering.xml` and not in the paragraph's text. Each list counts its own levels; a
    level restarts when a higher level of the same list advances."""

    def __init__(self, z: zipfile.ZipFile) -> None:
        names = set(z.namelist())
        # level -> (start, format, label text) for each abstract list.
        abstract: dict[str, dict[int, tuple[int, str, str]]] = {}
        self.nums: dict[str, tuple[str, dict[int, int]]] = {}  # numId -> abstract, overrides
        if "word/numbering.xml" in names:
            root = ElementTree.fromstring(z.read("word/numbering.xml"))
            for a in root.iter(f"{_W}abstractNum"):
                levels: dict[int, tuple[int, str, str]] = {}
                for lvl in a.iter(f"{_W}lvl"):
                    levels[int(lvl.get(f"{_W}ilvl") or 0)] = (
                        int(_val(lvl, "start") or 1),
                        _val(lvl, "numFmt") or "decimal",
                        _val(lvl, "lvlText") or "",
                    )
                abstract[a.get(f"{_W}abstractNumId") or ""] = levels
            for num in root.iter(f"{_W}num"):
                overrides = {
                    int(o.get(f"{_W}ilvl") or 0): int(_val(o, "startOverride") or 1)
                    for o in num.iter(f"{_W}lvlOverride")
                    if o.find(f"{_W}startOverride") is not None
                }
                self.nums[num.get(f"{_W}numId") or ""] = (
                    _val(num, "abstractNumId") or "",
                    overrides,
                )
        self.abstract = abstract
        # Paragraph styles that number their paragraphs: style id -> (numId, level).
        self.styles: dict[str, tuple[str | None, int | None]] = {}
        if "word/styles.xml" in names:
            root = ElementTree.fromstring(z.read("word/styles.xml"))
            for st in root.iter(f"{_W}style"):
                num_pr = st.find(f"{_W}pPr/{_W}numPr")
                if num_pr is not None:
                    ilvl = _val(num_pr, "ilvl")
                    self.styles[st.get(f"{_W}styleId") or ""] = (
                        _val(num_pr, "numId"),
                        int(ilvl) if ilvl is not None else None,
                    )
        self.counts: dict[str, list[int | None]] = {}

    def label(self, p: ElementTree.Element) -> str | None:
        p_pr = p.find(f"{_W}pPr")
        num_id: str | None = None
        ilvl: int | None = None
        style = _val(p_pr, "pStyle")
        if style in self.styles:
            num_id, ilvl = self.styles[style]
        num_pr = p_pr.find(f"{_W}numPr") if p_pr is not None else None
        if num_pr is not None:
            num_id = _val(num_pr, "numId") or num_id
            own = _val(num_pr, "ilvl")
            ilvl = int(own) if own is not None else ilvl
        if not num_id or num_id == "0" or num_id not in self.nums:
            return None
        abstract_id, overrides = self.nums[num_id]
        levels = self.abstract.get(abstract_id, {})
        level = ilvl or 0
        if level not in levels:
            return None
        counts = self.counts.setdefault(num_id, [None] * 9)
        if level >= len(counts):
            return None
        start = overrides.get(level, levels[level][0])
        counts[level] = start if counts[level] is None else counts[level] + 1  # type: ignore[operator]
        for deeper in range(level + 1, len(counts)):
            counts[deeper] = None
        _start, fmt, text = levels[level]
        if _format_number(1, fmt) is None:
            return None

        def number(m: re.Match[str]) -> str:
            k = int(m.group(1)) - 1
            if k >= len(counts) or k not in levels:
                return ""
            n = counts[k] if counts[k] is not None else overrides.get(k, levels[k][0])
            return _format_number(n, levels[k][1]) or ""  # type: ignore[arg-type]

        return re.sub(r"%(\d)", number, text).strip() or None


def extract_docx(body: bytes) -> BillText:
    with zipfile.ZipFile(io.BytesIO(body)) as z:
        root = ElementTree.fromstring(z.read("word/document.xml"))
        numbering = _Numbering(z)
    body_el = root.find(f"{_W}body")
    paragraphs: list[str] = []
    if body_el is not None:
        fallbacks = {id(p) for fb in body_el.iter(_MC_FALLBACK) for p in fb.iter(f"{_W}p")}
        for p in body_el.iter(f"{_W}p"):
            if id(p) in fallbacks:
                continue
            label = numbering.label(p)
            lines = [_SPACE.sub(" ", line).strip() for line in "".join(_docx_runs(p)).split("\n")]
            lines = [line for line in lines if line]
            if label and lines:
                lines[0] = f"{label} {lines[0]}"
            paragraphs.extend(lines)
    return BillText("\n".join(paragraphs), (), None)


class DocError(ValueError):
    """A .doc that cannot be read: encrypted, or not a Word 97 file."""


_CFB_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
_END = 0xFFFFFFFE
_FREE = 0xFFFFFFFF


def is_doc(body: bytes) -> bool:
    return body.startswith(_CFB_MAGIC)


class _Cfb:
    """A minimal reader of the compound file format ([MS-CFB]) that holds a .doc: the streams
    in the root storage, by name."""

    def __init__(self, data: bytes) -> None:
        if not data.startswith(_CFB_MAGIC) or len(data) < 512:
            raise DocError("not a compound file")
        self.data = data
        self.sector = 1 << struct.unpack_from("<H", data, 0x1E)[0]
        self.mini = 1 << struct.unpack_from("<H", data, 0x20)[0]
        (n_fat, first_dir, _tx, self.cutoff, first_minifat, n_minifat, first_difat, n_difat) = (
            struct.unpack_from("<IIIIIIII", data, 0x2C)
        )
        difat = list(struct.unpack_from("<109I", data, 0x4C))
        s = first_difat
        for _ in range(n_difat):
            if s >= _END:
                break
            words = struct.unpack_from(f"<{self.sector // 4}I", self._sector(s))
            difat.extend(words[:-1])
            s = words[-1]
        self.fat: list[int] = []
        for s in difat[:n_fat]:
            self.fat.extend(struct.unpack_from(f"<{self.sector // 4}I", self._sector(s)))
        self.entries: dict[str, tuple[int, int]] = {}
        root_start, root_size = 0, 0
        dirs = self._chain(first_dir)
        for i in range(len(dirs) // 128):
            e = dirs[i * 128 : (i + 1) * 128]
            name_len = struct.unpack_from("<H", e, 0x40)[0]
            kind = e[0x42]
            start, size = struct.unpack_from("<II", e, 0x74)
            name = e[: max(name_len - 2, 0)].decode("utf-16-le", "replace")
            if kind == 5:
                root_start, root_size = start, size
            elif kind == 2:
                self.entries[name] = (start, size)
        self.ministream = self._chain(root_start)[:root_size] if root_size else b""
        self.minifat: list[int] = []
        if n_minifat:
            raw = self._chain(first_minifat)
            self.minifat = list(struct.unpack_from(f"<{len(raw) // 4}I", raw))

    def _sector(self, n: int) -> bytes:
        off = (n + 1) * self.sector
        if off >= len(self.data):
            raise DocError("a sector past the end of the file")
        return self.data[off : off + self.sector]

    def _chain(self, start: int) -> bytes:
        out: list[bytes] = []
        s, seen = start, 0
        while s < _END and s < len(self.fat):
            out.append(self._sector(s))
            s = self.fat[s]
            seen += 1
            if seen > len(self.fat):
                raise DocError("a sector chain loops")
        return b"".join(out)

    def stream(self, name: str) -> bytes:
        if name not in self.entries:
            raise DocError(f"no {name} stream")
        start, size = self.entries[name]
        if size < self.cutoff:
            out: list[bytes] = []
            s, seen = start, 0
            while s < _END and s < len(self.minifat):
                out.append(self.ministream[s * self.mini : (s + 1) * self.mini])
                s = self.minifat[s]
                seen += 1
                if seen > len(self.minifat):
                    raise DocError("a mini sector chain loops")
            return b"".join(out)[:size]
        return self._chain(start)[:size]


# Word's control characters in the main text ([MS-DOC] 2.8.25 and 2.16.19 to 2.16.21).
_PARA_MARKS = {"\r": "\n", "\x07": "\n", "\x0b": "\n", "\x0c": "\n", "\x0e": "\n"}
_DROP = {"\x01", "\x02", "\x03", "\x04", "\x05", "\x08", "\x1f"}


def _doc_chars(text: str) -> str:
    """The visible text: paragraph and cell marks become newlines, a field shows its result
    (between its separator and end marks), never its code, and objects and optional hyphens
    are dropped."""
    out: list[str] = []
    fields: list[bool] = []  # one per open field: True once its separator is passed
    for ch in text:
        if ch == "\x13":
            fields.append(False)
            continue
        if ch == "\x14":
            if fields:
                fields[-1] = True
            continue
        if ch == "\x15":
            if fields:
                fields.pop()
            continue
        if fields and not fields[-1]:
            continue  # inside a field code
        if ch in _PARA_MARKS:
            out.append("\n")
        elif ch == "\x1e":
            out.append("-")  # a non-breaking hyphen
        elif ch == "\t":
            out.append(" ")
        elif ch not in _DROP:
            out.append(ch)
    return "".join(out)


def extract_doc(body: bytes) -> BillText:
    cfb = _Cfb(body)
    word = cfb.stream("WordDocument")
    if len(word) < 0x1AA or struct.unpack_from("<H", word, 0)[0] != 0xA5EC:
        raise DocError("not a Word 97 document")
    flags = struct.unpack_from("<H", word, 0x0A)[0]
    if flags & 0x0100:
        raise DocError("the document is encrypted")
    table = cfb.stream("1Table" if flags & 0x0200 else "0Table")
    ccp_text = struct.unpack_from("<i", word, 0x4C)[0]
    fc_clx, lcb_clx = struct.unpack_from("<II", word, 0x1A2)
    clx = table[fc_clx : fc_clx + lcb_clx]
    # Skip the Prc entries (property modifiers) to reach the piece table, the Pcdt.
    i = 0
    while i < len(clx) and clx[i] == 0x01:
        i += 3 + struct.unpack_from("<H", clx, i + 1)[0]
    if i >= len(clx) or clx[i] != 0x02:
        raise DocError("no piece table")
    lcb = struct.unpack_from("<I", clx, i + 1)[0]
    plc = clx[i + 5 : i + 5 + lcb]
    n = (len(plc) - 4) // 12
    cps = struct.unpack_from(f"<{n + 1}I", plc, 0)
    pieces: list[str] = []
    for k in range(n):
        fc = struct.unpack_from("<I", plc, 4 * (n + 1) + 8 * k + 2)[0]
        count = cps[k + 1] - cps[k]
        if fc & 0x40000000:  # 8-bit text
            start = (fc & 0x3FFFFFFF) // 2
            pieces.append(word[start : start + count].decode("cp1252", "replace"))
        else:
            pieces.append(word[fc : fc + 2 * count].decode("utf-16-le", "replace"))
    main = "".join(pieces)[:ccp_text]
    paragraphs = [_SPACE.sub(" ", p).strip() for p in _doc_chars(main).split("\n")]
    return BillText("\n".join(p for p in paragraphs if p), (), None)
