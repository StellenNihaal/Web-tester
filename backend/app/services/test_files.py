"""Files that tests may upload to the website, for example a picture for a profile. Each project has its own folder.

A test names a file; it never gives a path. So a test, also one written by the AI, cannot send any other file of this
computer to the tested website.
"""
import re
import shutil
from pathlib import Path

from app.config import settings

MAX_FILE_BYTES = 10 * 1024 * 1024
MAX_FILES = 20
_RESERVED = re.compile(r"(?i)^(con|prn|aux|nul|com\d|lpt\d)(\.|$)")


class TestFileError(ValueError):
    """Shown to the user as it is."""

    __test__ = False  # no test class for pytest


def folder_of(project_id: int) -> Path:
    return Path(settings.STORAGE_DIR).resolve() / "test-files" / str(int(project_id))


def clean_name(name: str) -> str:
    """A plain file name that is safe on every system."""
    base = re.sub(r"[^\w .()\-]", "_", name.replace("\\", "/").rsplit("/", 1)[-1]).strip(" .")
    if not base or _RESERVED.match(base):
        raise TestFileError("Give the file a normal name, for example photo.png.")
    stem, dot, ending = base.rpartition(".")
    return f"{stem[:80]}.{ending[:10]}" if dot and stem else base[:90]


def list_test_files(project_id: int) -> list[Path]:
    folder = folder_of(project_id)
    return sorted((f for f in folder.iterdir() if f.is_file()), key=lambda f: f.name.lower()) if folder.is_dir() else []


def save_test_file(project_id: int, name: str, data: bytes) -> Path:
    if not data:
        raise TestFileError("The file is empty.")
    if len(data) > MAX_FILE_BYTES:
        raise TestFileError(f"The file is larger than {MAX_FILE_BYTES // 1024 // 1024} MB.")
    path = folder_of(project_id) / clean_name(name)
    if not path.exists() and len(list_test_files(project_id)) >= MAX_FILES:
        raise TestFileError(f"A project can hold {MAX_FILES} test files. Delete one first.")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


def find_test_file(project_id: int | None, name: str) -> Path | None:
    """The file with exactly this name, or None. Never anything outside the project's folder."""
    if project_id is None:
        return None
    return next((f for f in list_test_files(project_id) if f.name == name.strip()), None)


def delete_test_files(project_id: int) -> None:
    shutil.rmtree(folder_of(project_id), ignore_errors=True)


