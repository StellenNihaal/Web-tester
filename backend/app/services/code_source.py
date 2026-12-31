"""Reads the source code of a website for the code analysis: from an uploaded ZIP file or from an allowed folder.

The code is only ever read as text. Nothing is unpacked to disk, imported, installed or run. Secrets are masked here,
before the code is analysed, stored or shown to an AI, so no later step can leak them.
"""
import io
import os
import re
import stat
import uuid
import zlib
import zipfile
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

from app.config import settings

MAX_UPLOAD_BYTES = 50 * 1024 * 1024
MAX_FILES = 4000
MAX_FILE_BYTES = 400_000
MAX_TOTAL_BYTES = 30 * 1024 * 1024
MAX_ENTRIES = 100_000

CODE_SUFFIXES = {
    ".py", ".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs", ".vue", ".svelte", ".php", ".html", ".twig",
}
MANIFESTS = {"package.json", "composer.json", "requirements.txt", "pyproject.toml", "artisan", "manage.py"}
SKIPPED_FOLDERS = {
    "node_modules", "vendor", "dist", "build", "venv", "env", "site-packages", "__pycache__", "coverage", "target",
    "bower_components", "migrations", "storage", "public/build", "logs", "tmp",
}


class CodeSourceError(ValueError):
    """The code cannot be read; the message is meant for the user."""


@dataclass
class SourceCode:
    files: dict[str, str] = field(default_factory=dict)  # path with "/" -> text with masked secrets
    secrets: list[tuple[str, int, str]] = field(default_factory=list)  # path, line, kind; never the value
    skipped: int = 0  # files of a known type that were too big, unreadable or over the limit
    total_bytes: int = 0

    def add(self, path: str, raw: bytes) -> None:
        if len(self.files) >= MAX_FILES or self.total_bytes + len(raw) > MAX_TOTAL_BYTES or len(raw) > MAX_FILE_BYTES:
            self.skipped += 1
            return
        try:
            text = raw.decode("utf-8-sig")
        except UnicodeDecodeError:
            text = raw.decode("latin-1")
        text = text.replace("\r\n", "\n").replace("\r", "\n")
        if "\x00" in text or len(text) > 5000 and len(text) / (text.count("\n") + 1) > 500:
            self.skipped += 1  # binary or minified
            return
        masked, found = mask_secrets(text)
        self.files[path] = masked
        self.secrets += [(path, line, kind) for line, kind in found]
        self.total_bytes += len(raw)


# --- Secrets ---------------------------------------------------------------------------------

_KNOWN_KEYS = [
    ("AWS access key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("Google API key", re.compile(r"\bAIza[0-9A-Za-z_-]{35}")),
    ("GitHub token", re.compile(r"\bgh[pousr]_[0-9A-Za-z]{36,}|\bgithub_pat_[0-9A-Za-z_]{40,}")),
    ("API key", re.compile(r"\bsk[-_](?:live[-_]|test[-_]|ant[-_]|proj[-_]|or[-_])?[0-9A-Za-z_-]{20,}")),
    ("Slack token", re.compile(r"\bxox[abprs]-[0-9A-Za-z-]{10,}")),
    ("signed token", re.compile(r"\beyJ[0-9A-Za-z_-]{10,2000}\.eyJ[0-9A-Za-z_-]{10,4000}\.[0-9A-Za-z_-]{5,}")),
    ("database password", re.compile(r"(?<=://)[^\s:/@'\"\[\]()^\\<>{}$]{1,200}:[^\s@'\"\[\]()^\\<>{}$]{1,200}(?=@)")),
]
_NAMED_SECRET = re.compile(
    r"""(?P<head>(?<![\w-])[\w-]{0,60}?(?:password|passwd|pwd|secret|api_?key|access_?key|private_?key|auth_?token|access_?token|token)[\w-]{0,60}
        ['"]?\s*(?:=>|:=|[:=,])\s*)(?P<quote>['"`])(?P<value>[^'"`\n]{4,2000})(?P=quote)""",
    re.I | re.X,
)
_PRIVATE_KEY = re.compile(r"-----BEGIN [A-Z ]{0,30}PRIVATE KEY-----.{0,5000}?(?:-----END [A-Z ]{0,30}PRIVATE KEY-----|\Z)", re.S)
# Validation rules and texts such as 'password' => 'required|min:8' are no secrets, and useful for writing tests.
_VALIDATION_RULE = re.compile(r"^(?:required|nullable|sometimes|string|confirmed|min:\d|max:\d|current_password)(?:[|:].*)?$")
_PLACEHOLDER = re.compile(r"your|example|change|placeholder|xxx|\*\*\*|<|\{|\$|%|test|dummy|sample|^(?:password|secret|token|text|string)$", re.I)
MASK = "[REDACTED]"


def mask_secrets(text: str) -> tuple[str, list[tuple[int, str]]]:
    """The text with every secret replaced, on the same lines, and where a real-looking one was (line, kind)."""
    found: list[tuple[int, str]] = []

    def line_of(match: re.Match[str]) -> int:
        return match.string.count("\n", 0, match.start()) + 1

    def private_key(match: re.Match[str]) -> str:
        found.append((line_of(match), "private key"))
        return MASK + "\n" * match.group(0).count("\n")

    text = _PRIVATE_KEY.sub(private_key, text)
    for kind, pattern in _KNOWN_KEYS:
        def known(match: re.Match[str], kind: str = kind) -> str:
            found.append((line_of(match), kind))
            return MASK

        text = pattern.sub(known, text)

    def named(match: re.Match[str]) -> str:
        value = match["value"]
        if _VALIDATION_RULE.match(value) or MASK in value:
            return match.group(0)
        if len(value) >= 8 and not re.search(r"\s", value) and not _PLACEHOLDER.search(value) and re.search(r"[\d\W_]", value):
            if not re.fullmatch(r"[a-z_./:-]+", value):  # 'auth.token', '/reset-password', 'access_token'
                found.append((line_of(match), "password or key"))
        return f"{match['head']}{match['quote']}{MASK}{match['quote']}"

    return _NAMED_SECRET.sub(named, text), sorted(set(found))


# --- Reading ---------------------------------------------------------------------------------


def _wanted(path: PurePosixPath) -> bool:
    folders = [p.lower() for p in path.parts[:-1]]
    if any(p in SKIPPED_FOLDERS or p.startswith(".") for p in folders):
        return False
    name = path.name.lower()
    if name.startswith(".") or name.endswith((".min.js", ".bundle.js", ".d.ts")):
        return False
    return name in MANIFESTS or path.suffix.lower() in CODE_SUFFIXES


def read_zip(data: bytes | Path) -> SourceCode:
    """The code files in a ZIP. Sizes are measured while reading, so a file that lies about its size does no harm."""
    code = SourceCode()
    try:
        with zipfile.ZipFile(io.BytesIO(data) if isinstance(data, bytes) else data) as archive:
            entries = archive.infolist()
            if len(entries) > MAX_ENTRIES:
                raise CodeSourceError("The ZIP file has too many files. Leave out folders such as node_modules and vendor.")
            names = [PurePosixPath(e.filename.replace("\\", "/")) for e in entries]
            tops = {n.parts[0] for n in names if n.parts}
            nested = len(tops) == 1 and all(len(n.parts) > 1 or e.is_dir() for n, e in zip(names, entries))
            for entry, name in zip(entries, names):
                if entry.is_dir() or name.is_absolute() or ".." in name.parts or not name.parts:
                    continue
                if stat.S_ISLNK(entry.external_attr >> 16):
                    continue
                path = PurePosixPath(*name.parts[1:]) if nested else name  # "my-shop-main/app/x.py" -> "app/x.py"
                if not _wanted(path):
                    continue
                if len(code.files) >= MAX_FILES or code.total_bytes >= MAX_TOTAL_BYTES:
                    code.skipped += 1
                    continue
                if entry.flag_bits & 0x1:
                    raise CodeSourceError("The ZIP file is protected with a password.")
                with archive.open(entry) as file:
                    code.add(path.as_posix(), file.read(MAX_FILE_BYTES + 1))
    except (zipfile.BadZipFile, zlib.error, NotImplementedError, EOFError, OSError, RuntimeError) as exc:
        raise CodeSourceError("The file is not a readable ZIP file.") from exc
    return _checked(code)


def allowed_folder(folder: str) -> Path:
    """The folder, if it is inside one of CODE_FOLDERS. Otherwise anybody could read files of this computer."""
    roots = [Path(root).resolve() for root in settings.CODE_FOLDERS if root.strip()]
    if not roots:
        raise CodeSourceError("Reading a folder is switched off. Upload a ZIP file, or set CODE_FOLDERS in .env.")
    path = Path(folder.strip()).resolve()
    if not any(path.is_relative_to(root) for root in roots):
        raise CodeSourceError("This folder is not inside one of the folders allowed in CODE_FOLDERS.")
    if not path.is_dir():
        raise CodeSourceError("This folder does not exist.")
    return path


def read_folder(folder: str) -> SourceCode:
    root = allowed_folder(folder)
    code = SourceCode()
    for current, folders, names in os.walk(root, followlinks=False):
        here = Path(current)
        folders[:] = sorted(
            f for f in folders
            if f.lower() not in SKIPPED_FOLDERS and not f.startswith(".") and not (here / f).is_junction()
        )
        for name in sorted(names):
            file = here / name
            path = PurePosixPath(file.relative_to(root).as_posix())
            if not _wanted(path):
                continue
            try:
                if not file.is_file() or not file.resolve().is_relative_to(root):  # a link that leads elsewhere
                    continue
                with file.open("rb") as handle:
                    code.add(path.as_posix(), handle.read(MAX_FILE_BYTES + 1))
            except OSError:
                code.skipped += 1
    return _checked(code)


def _checked(code: SourceCode) -> SourceCode:
    if not code.files:
        raise CodeSourceError("No source code was found. Supported: Python, JavaScript, TypeScript, Vue, Svelte, PHP and HTML.")
    return code


# --- Files under storage/code/<project>/ -----------------------------------------------------


def project_folder(project_id: int) -> Path:
    return Path(settings.STORAGE_DIR).resolve() / "code" / str(int(project_id))


def upload_path(project_id: int, upload_id: str) -> Path:
    if not re.fullmatch(r"[0-9a-f]{32}", upload_id):
        raise CodeSourceError("The uploaded file was not found. Upload it again.")
    return project_folder(project_id) / f"upload-{upload_id}.zip"


def new_upload_id() -> str:
    return uuid.uuid4().hex


def save_snapshot(project_id: int, analysis_id: int, files: dict[str, str]) -> None:
    """Keep the masked code, so that a bug found later can be traced to it."""
    path = snapshot_path(project_id, analysis_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, text in files.items():
            archive.writestr(name, text)


def snapshot_path(project_id: int, analysis_id: int) -> Path:
    return project_folder(project_id) / f"analysis-{int(analysis_id)}.zip"


def load_snapshot(project_id: int, analysis_id: int) -> dict[str, str]:
    """The masked code of an analysis; empty when it was deleted."""
    try:
        with zipfile.ZipFile(snapshot_path(project_id, analysis_id)) as archive:
            return {name: archive.read(name).decode("utf-8") for name in archive.namelist()}
    except (OSError, zipfile.BadZipFile):
        return {}
