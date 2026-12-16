"""Read and search bounded text snapshots from the current Windows workspace grant."""

import os
import re
from contextlib import ExitStack
from io import BytesIO
from pathlib import Path
from xml.parsers import expat
from zipfile import BadZipFile, ZipFile
from zlib import error as CompressionError

from automation.files import Files, Search, Target, parts
from tools.registry import Action, Permission, Tool, ToolError

MAX_BYTES = 4 * 1024 * 1024
MAX_TEXT = 65536
MAX_PAGES = 50
MAX_DOCUMENTS = 64
MAX_VISITS = 4096
MAX_DEPTH = 8
MAX_HITS = 25
FORMATS = {".pdf", ".docx", ".txt"}
WORD_NS = {
    "http://schemas.openxmlformats.org/wordprocessingml/2006/main",
    "http://purl.oclc.org/ooxml/wordprocessingml/main",
}


class DocumentError(ToolError):
    """Public explanation for an individual skipped document."""


def _word_text(raw):
    # Read only the main document part. Never expand paths or resolve relationships.
    paragraphs = []
    in_text = False
    parser = expat.ParserCreate(namespace_separator="|")

    def doctype(*_):
        raise DocumentError("DOCX contains an unsupported document type declaration.")

    def element(name):
        ns, _, tag = name.rpartition("|")
        return tag if ns in WORD_NS else ""

    def start(name, attrs):
        nonlocal in_text
        tag = element(name)
        in_text = tag == "t"
        if tag == "tab":
            paragraphs.append("\t")
        elif tag in ("br", "cr"):
            paragraphs.append("\n")

    def end(name):
        nonlocal in_text
        in_text = False
        if element(name) == "p":
            paragraphs.append("\n")

    parser.StartDoctypeDeclHandler = doctype
    parser.StartElementHandler = start
    parser.EndElementHandler = end
    parser.CharacterDataHandler = lambda data: paragraphs.append(data) if in_text else None
    try:
        with ZipFile(BytesIO(raw)) as archive:
            entry = archive.getinfo("word/document.xml")
            if entry.file_size > MAX_BYTES or entry.flag_bits & 1:
                raise DocumentError("DOCX main text exceeds the limit or requires a password.")
            with archive.open(entry) as xml:
                data = xml.read(MAX_BYTES + 1)
                if len(data) > MAX_BYTES:
                    raise DocumentError("DOCX main text exceeds the size limit.")
                parser.Parse(data, True)
    except (
        BadZipFile,
        KeyError,
        expat.ExpatError,
        NotImplementedError,
        OSError,
        EOFError,
        CompressionError,
    ) as error:
        raise DocumentError("Could not decode the DOCX main document.") from error
    return "".join(paragraphs).strip()


def _pdf_text(raw, run):
    try:
        from PySide6.QtCore import QBuffer, QIODevice
        from PySide6.QtPdf import QPdfDocument
    except ImportError:
        raise DocumentError("Install the desktop extra with QtPdf for PDF extraction.") from None
    buffer = QBuffer()
    buffer.setData(raw)
    buffer.open(QIODevice.OpenModeFlag.ReadOnly)
    document = QPdfDocument()
    try:
        document.load(buffer)
        if document.status() != QPdfDocument.Status.Ready:
            raise DocumentError("Could not read the PDF. It may require a password.")
        count = document.pageCount()
        pages = []
        available = MAX_TEXT
        for page in range(min(count, MAX_PAGES)):
            run.check()
            content = document.getAllText(page).text()
            if page:
                content = "\n" + content
            pages.append(content[:available])
            if len(content) > available:
                return "".join(pages), True
            available -= len(content)
        return "".join(pages), count > MAX_PAGES
    finally:
        document.close()
        buffer.close()


def _extract(raw, suffix, run):
    if suffix == ".pdf":
        return _pdf_text(raw, run)
    if suffix == ".docx":
        text = _word_text(raw)
    else:
        try:
            encoding = "utf-16" if raw.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8-sig"
            text = raw.decode(encoding)
            if "\0" in text:
                raise DocumentError("TXT must contain UTF-8 or BOM-marked UTF-16 text.")
        except UnicodeDecodeError:
            raise DocumentError("TXT must contain UTF-8 or BOM-marked UTF-16 text.") from None
    return text[:MAX_TEXT], len(text) > MAX_TEXT


def _read(files, revision, names, run):
    import win32file as wf

    with ExitStack() as stack:
        with files._scope_lock:
            run.check()
            files.check_scope(revision)
            base = files.directory(names[:-1], stack)
            handle = files.guard(base / names[-1], stack, False, access=0x80000000)
            size = wf.GetFileSize(handle)
            if size > MAX_BYTES:
                raise DocumentError("Document exceeds the 4 MiB size limit.")
            raw = wf.ReadFile(handle, size)[1] if size else b""
    return _extract(raw, Path(names[-1]).suffix.lower(), run)


def _search(files, revision, query, run):
    import pywintypes

    pattern = re.compile(re.escape(query), re.IGNORECASE)
    matches, skipped, pending = [], {}, [()]
    examined = visited = 0
    truncated = False

    def skip(reason):
        skipped[reason] = skipped.get(reason, 0) + 1

    while pending and visited < MAX_VISITS and examined < MAX_DOCUMENTS and len(matches) < MAX_HITS:
        names = pending.pop()
        with ExitStack() as stack:
            run.check()
            with files._scope_lock:
                files.check_scope(revision)
                try:
                    base = files.directory(names, stack)
                except (ToolError, OSError, pywintypes.error):
                    if not names:
                        raise
                    skip("Directory unavailable or outside grant.")
                    continue
            try:
                with os.scandir(base) as entries:
                    for entry in entries:
                        run.check()
                        if (
                            visited >= MAX_VISITS
                            or examined >= MAX_DOCUMENTS
                            or len(matches) >= MAX_HITS
                        ):
                            truncated = True
                            break
                        visited += 1
                        try:
                            parts(entry.name)
                        except ToolError:
                            continue
                        sub = (*names, entry.name)
                        try:
                            attributes = entry.stat(follow_symlinks=False).st_file_attributes
                            if attributes & 0x400:
                                continue
                            if attributes & 0x10:
                                if len(sub) < MAX_DEPTH:
                                    pending.append(sub)
                                else:
                                    truncated = True
                                continue
                            if Path(entry.name).suffix.lower() not in FORMATS:
                                continue
                            examined += 1
                            text, limited = _read(files, revision, sub, run)
                        except DocumentError as error:
                            skip(str(error))
                            continue
                        except (ToolError, OSError, pywintypes.error):
                            run.check()
                            files.check_scope(revision)
                            skip("Entry unavailable or outside grant.")
                            continue
                        truncated |= limited
                        hit = pattern.search(text)
                        if hit:
                            matches.append(
                                {
                                    "path": str(Path(*sub)),
                                    "excerpt": text[max(0, hit.start() - 60) : hit.end() + 100],
                                }
                            )
            except OSError:
                skip("Directory unavailable.")
    return {
        "matches": matches,
        "examined": examined,
        "skipped": skipped,
        "truncated": truncated or bool(pending) or bool(skipped),
    }


def catalog(files: Files) -> tuple[Tool, ...]:
    def prepare(params, run, stack):
        names = parts(params.path) if isinstance(params, Target) else ()
        if names and Path(names[-1]).suffix.lower() not in FORMATS:
            raise DocumentError("Choose a PDF, DOCX or TXT document.")
        with files._scope_lock:
            revision = files.revision
            files.directory((), stack)

        def execute():
            if names:
                text, truncated = _read(files, revision, names, run)
                result = {"path": str(Path(*names)), "text": text, "truncated": truncated}
            else:
                result = _search(files, revision, params.query, run)
            with files._scope_lock:
                run.check()
                files.check_scope(revision)
                return result

        return Action({}, execute)

    return (
        Tool(
            "documents.extract",
            "Extract local PDF, DOCX or TXT text.",
            Target,
            Permission.SAFE,
            prepare,
        ),
        Tool(
            "documents.search",
            "Search document text in the granted workspace.",
            Search,
            Permission.SAFE,
            prepare,
        ),
    )
