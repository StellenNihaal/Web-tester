"""Requirements that a user attaches to a conversation: plain text, Markdown or Word. Only the text is kept."""
import io
import re
import zipfile
from xml.etree import ElementTree

from app.services.code_source import mask_secrets

MAX_UPLOAD_BYTES = 5 * 1024 * 1024
MAX_XML_BYTES = 20 * 1024 * 1024
MAX_CHARS = 20_000  # of each document
MAX_DOCUMENTS = 5
_WORD = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_PASSWORD = re.compile(r"(?i)\b(password|passwort|passcode|pwd|pass|pin|token|secret|api[ _-]?key)\b(\s*(?:is|=|:)\s*|\s+)([^\s,;]{4,})")


class DocumentError(ValueError):
    pass


def hide_passwords(text: str) -> tuple[str, bool]:
    """Typed text without passwords or keys, and whether one was in it. Runs before anything is saved or sent to the AI."""
    masked, found = mask_secrets(text)

    def hide(match: re.Match[str]) -> str:
        value = match[3]
        # "password reset page" is no password; "password hunter2" and "password: secret" are.
        if not match[2].strip() and not re.search(r"\d|[^\w.'\"-]", value):
            return match[0]
        return f"{match[1]}{match[2]}[hidden]"

    hidden = _PASSWORD.sub(hide, masked)
    return hidden, bool(found) or hidden != masked


def read_document(name: str, data: bytes) -> dict[str, object]:
    clean_name = re.sub(r"[\x00-\x1f]", "", name.replace("\\", "/").rsplit("/", 1)[-1]).strip()[:120] or "document"
    ending = clean_name.rsplit(".", 1)[-1].lower()
    if len(data) > MAX_UPLOAD_BYTES:
        raise DocumentError("The file is larger than 5 MB.")
    if ending == "docx":
        text = _word_text(data)
    elif ending in ("txt", "md", "markdown"):
        if b"\x00" in data[:4000]:
            raise DocumentError("This does not look like a text file.")
        text = data.decode("utf-8-sig", errors="replace")
    else:
        raise DocumentError("Use a Word (.docx), Markdown (.md) or text (.txt) file. Save a PDF as one of these first.")
    text, _ = hide_passwords(re.sub(r"\n{3,}", "\n\n", text.replace("\r\n", "\n")).strip())
    if not text:
        raise DocumentError("There is no text in this file.")
    return {"name": clean_name, "text": text[:MAX_CHARS], "cut": len(text) > MAX_CHARS}


def _word_text(data: bytes) -> str:
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            info = archive.getinfo("word/document.xml")
            if info.file_size > MAX_XML_BYTES:
                raise DocumentError("The document is too large.")
            with archive.open(info) as handle:
                xml = handle.read(MAX_XML_BYTES + 1)
        if len(xml) > MAX_XML_BYTES or b"<!DOCTYPE" in xml[:2000] or b"<!ENTITY" in xml:
            raise DocumentError("The document cannot be read.")
        root = ElementTree.fromstring(xml)
    except (zipfile.BadZipFile, KeyError, ElementTree.ParseError, RuntimeError, NotImplementedError, OSError) as exc:
        raise DocumentError("The Word file cannot be read.") from exc
    return "\n".join("".join(t.text or "" for t in p.iter(f"{_WORD}t")) for p in root.iter(f"{_WORD}p"))


def requirements_text(documents: list[dict[str, object]], limit: int = 30_000) -> str | None:
    text = "\n\n".join(f"--- {d['name']}\n{d['text']}" for d in documents or [])
    return text[:limit] or None
