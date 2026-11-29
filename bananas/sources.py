"""Reading documents, links and pasted text into the knowledge base.

Everything is read on this PC. Personal details are removed by our own redaction code before any text
goes to Claude Code, and Claude Code only picks out the key facts. The whole document is also cut into
excerpts and embedded locally (no Claude, no size limit), so all of it is searchable.
"""

from __future__ import annotations

import io
import ipaddress
import json
import logging
import re
import socket
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from html.parser import HTMLParser
from typing import TYPE_CHECKING, Callable

from .areas import area_names

if TYPE_CHECKING:
    from .brain import ClaudeSession

log = logging.getLogger(__name__)

MAX_FILE_BYTES = 15 * 1024 * 1024
MAX_PAGE_BYTES = 5 * 1024 * 1024
TEXT_TYPES = (".txt", ".md", ".markdown", ".csv", ".text")


class SourceError(ValueError):
    pass


# ====================================================================== files
def text_from_file(filename: str, data: bytes) -> str:
    name = (filename or "").lower()
    if len(data) > MAX_FILE_BYTES:
        raise SourceError("That file is over 15 MB")
    if name.endswith(".pdf") or data[:5] == b"%PDF-":
        return _pdf_text(data)
    if name.endswith(".docx"):
        return _docx_text(data)
    if name.endswith(TEXT_TYPES) or "." not in name:
        return _decode(data)
    if name.endswith((".doc", ".rtf", ".pages", ".odt")):
        raise SourceError("Save it as .docx or PDF first (old .doc files can't be read)")
    raise SourceError("Bananas can read PDF, Word (.docx), .txt and .md files")


def _decode(data: bytes) -> str:
    for enc in ("utf-8-sig", "utf-16", "cp1252"):
        try:
            text = data.decode(enc)
            if "\x00" not in text:
                return text
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", "replace")


def _pdf_text(data: bytes) -> str:
    try:
        from pypdf import PdfReader
    except ImportError as exc:
        raise SourceError("PDF support is missing. Run setup.bat again to install it.") from exc
    try:
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted:
            try:
                reader.decrypt("")
            except Exception as exc:
                raise SourceError("That PDF is password-protected") from exc
        pages = [(p.extract_text() or "").strip() for p in reader.pages[:500]]
    except SourceError:
        raise
    except Exception as exc:
        raise SourceError(f"Couldn't read that PDF ({exc.__class__.__name__})") from exc
    text = "\n\n".join(p for p in pages if p)
    if not text.strip():
        raise SourceError("That PDF has no text in it (it may be scanned images)")
    return text


def _docx_text(data: bytes) -> str:
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
        info = z.getinfo("word/document.xml")
        if info.file_size > 50 * 1024 * 1024:
            raise SourceError("That Word file is too large")
        xml = z.read(info).decode("utf-8", "replace")
    except (zipfile.BadZipFile, KeyError) as exc:
        raise SourceError("That doesn't look like a Word .docx file") from exc
    xml = re.sub(r"<w:tab/>", "\t", xml)
    xml = re.sub(r"<w:br[^>]*/>", "\n", xml)
    paras = []
    for p in re.findall(r"<w:p[ >].*?</w:p>", xml, re.S):
        text = "".join(re.findall(r"<w:t(?: [^>]*)?>(.*?)</w:t>", p, re.S))
        paras.append(_unescape(text))
    return "\n\n".join(t for t in paras if t.strip())


def _unescape(s: str) -> str:
    import html

    return html.unescape(s)


# ====================================================================== links
class _TextParser(HTMLParser):
    SKIP = {"script", "style", "noscript", "svg", "nav", "footer", "header", "form", "aside", "template"}
    BLOCK = {"p", "div", "br", "li", "h1", "h2", "h3", "h4", "h5", "h6", "tr", "section", "article", "pre",
             "blockquote", "table", "ul", "ol"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.out: list[str] = []
        self.skip = 0
        self.title = ""
        self._in_title = False

    def handle_starttag(self, tag, attrs):
        if tag in self.SKIP:
            self.skip += 1
        if tag == "title":
            self._in_title = True
        if tag in self.BLOCK:
            self.out.append("\n\n" if tag in ("p", "h1", "h2", "h3", "li", "tr") else "\n")

    def handle_endtag(self, tag):
        if tag in self.SKIP and self.skip:
            self.skip -= 1
        if tag == "title":
            self._in_title = False

    def handle_data(self, data):
        if self._in_title:
            self.title += data
        elif not self.skip:
            self.out.append(data)

    def text(self) -> str:
        raw = "".join(self.out)
        raw = re.sub(r"[ \t\r\f\v]+", " ", raw)
        raw = re.sub(r" *\n *", "\n", raw)
        return re.sub(r"\n{3,}", "\n\n", raw).strip()


def html_to_text(html_text: str) -> tuple[str, str]:
    p = _TextParser()
    p.feed(html_text)
    return p.title.strip(), p.text()


def _check_public(url: str) -> None:
    """Links may only point at the public internet: never at this PC or the local network (so a web
    page can't redirect Bananas into reading the dashboard or a router)."""
    parts = urllib.parse.urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise SourceError("Only http:// and https:// links work")
    if parts.username or parts.password:
        raise SourceError("Links with a username or password aren't allowed")
    try:
        infos = socket.getaddrinfo(parts.hostname, parts.port or (443 if parts.scheme == "https" else 80))
    except socket.gaierror as exc:
        raise SourceError(f"Couldn't find {parts.hostname}") from exc
    for info in infos:
        ip = ipaddress.ip_address(info[4][0].split("%")[0])
        if not ip.is_global or ip.is_multicast:
            raise SourceError("That link points at this PC or your local network, which isn't allowed")


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def fetch_url(url: str, max_redirects: int = 5) -> tuple[str, str]:
    """Returns (title, text) of a web page or an online PDF."""
    opener = urllib.request.build_opener(_NoRedirect())
    for _ in range(max_redirects + 1):
        _check_public(url)
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (Bananas knowledge reader)",
                                                   "Accept": "text/html,application/pdf,text/plain;q=0.9,*/*;q=0.5"})
        try:
            res = opener.open(req, timeout=20)
        except urllib.error.HTTPError as exc:
            if exc.code in (301, 302, 303, 307, 308) and exc.headers.get("Location"):
                url = urllib.parse.urljoin(url, exc.headers["Location"])
                continue
            raise SourceError(f"The site answered {exc.code}") from exc
        except (urllib.error.URLError, OSError) as exc:
            raise SourceError(f"Couldn't open the link ({getattr(exc, 'reason', exc)})") from exc
        with res:
            ctype = (res.headers.get("Content-Type") or "").lower()
            data = res.read(MAX_PAGE_BYTES + 1)
        if len(data) > MAX_PAGE_BYTES:
            raise SourceError("That page is over 5 MB")
        if "pdf" in ctype or data[:5] == b"%PDF-":
            name = urllib.parse.urlsplit(url).path.rsplit("/", 1)[-1] or "document.pdf"
            return name, _pdf_text(data)
        charset = re.search(r"charset=([\w-]+)", ctype)
        html_text = data.decode(charset.group(1) if charset else "utf-8", "replace")
        if "html" in ctype or "<html" in html_text[:2000].lower():
            title, text = html_to_text(html_text)
            return title or urllib.parse.urlsplit(url).hostname or url, text
        return urllib.parse.urlsplit(url).hostname or url, html_text
    raise SourceError("Too many redirects")


# ====================================================================== facts
def extraction_prompt(text: str, title: str) -> str:
    areas = ", ".join(f"{k} ({v})" for k, v in area_names().items())
    return (
        "[EXTRACT KNOWLEDGE] Below is a document the team added to your knowledge base. Personal details are "
        "already replaced by placeholders like <PERSON_1>; keep them exactly as written.\n"
        "Pick out the key facts a co-founder should remember about the business: numbers, prices, customers, "
        "decisions, plans, constraints, who does what. Each fact is one short, self-contained sentence that makes "
        "sense without the document. Skip generic statements, boilerplate and marketing fluff. 5 to 40 facts.\n"
        f"Give each an area, one of: {areas}, or \"\" if none fits.\n"
        "Reply with ONLY a JSON array, no other text: "
        '[{"fact": "...", "area": "money"}, ...]\n\n'
        f"Document: {title}\n---\n{text}\n---"
    )


def parse_facts(reply: str) -> list[dict]:
    """Pulls the JSON array of facts out of Claude's reply (tolerates code fences and stray text)."""
    m = re.search(r"\[.*\]", reply or "", re.S)
    if not m:
        return []
    try:
        data = json.loads(m.group(0))
    except ValueError:
        return []
    keys = area_names()
    out = []
    for f in data if isinstance(data, list) else []:
        if isinstance(f, str):
            f = {"fact": f}
        if not isinstance(f, dict):
            continue
        fact = str(f.get("fact") or "").strip()
        if fact:
            area = str(f.get("area") or "")
            out.append({"fact": fact[:600], "area": area if area in keys else ""})
    return out


async def extract_facts(session: "ClaudeSession", text: str, title: str,
                        redact: Callable[[str], str], restore: Callable[[str], str]) -> tuple[list[dict], dict]:
    """Redacts the text with our own code, asks Claude for the facts, and puts real names back."""
    import asyncio

    redacted = await asyncio.to_thread(redact, text)
    result = await session.ask(extraction_prompt(redacted, redact(title)))
    facts = parse_facts(result.text)
    for f in facts:
        f["fact"] = restore(f["fact"])
    return facts, result.usage


def redact_long(redactor, text: str) -> str:
    """Redacts paragraph by paragraph (the name finder is happier with small pieces)."""
    return "\n\n".join(redactor.redact(p) if p.strip() else p for p in re.split(r"\n\s*\n", text))
