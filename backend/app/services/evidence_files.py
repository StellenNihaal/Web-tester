"""Files of the evidence, such as screenshots and videos, in the storage folder."""
from pathlib import Path

from app.config import settings


def stored_file(path: str) -> Path | None:
    """The file with this path inside the storage folder. None when it is gone or would be outside of it."""
    root = Path(settings.STORAGE_DIR).resolve()
    found = (root / path).resolve()
    return found if found.is_relative_to(root) and found.is_file() else None
