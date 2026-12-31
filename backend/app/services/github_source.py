"""Downloads a public GitHub repository as a ZIP file, which is then read like an uploaded one."""
import re
from pathlib import Path

import httpx

from app.services.code_source import MAX_UPLOAD_BYTES, CodeSourceError

# The only host that is ever contacted. The address the user typed only gives names for the path.
HOST = "https://codeload.github.com"
TIME_LIMIT = httpx.Timeout(30.0, connect=10.0)
_ADDRESS = re.compile(
    r"(?:https?://)?(?:www\.)?github\.com/(?P<owner>[A-Za-z0-9][A-Za-z0-9-]{0,38})/(?P<repo>[A-Za-z0-9._-]{1,100}?)(?:\.git)?"
    r"(?:/tree/(?P<ref>[A-Za-z0-9._/-]{1,200}?))?/?(?:[?#].*)?",
)


def parse_address(address: str) -> tuple[str, str, str]:
    """Owner, repository and branch."""
    match = _ADDRESS.fullmatch(address.strip())
    if match is None or match["repo"] in (".", "..") or ".." in (match["ref"] or ""):
        raise CodeSourceError("Give the address of a GitHub repository, for example github.com/you/app.")
    return match["owner"], match["repo"], match["ref"] or "HEAD"


def download(address: str, target: Path, *, transport: httpx.BaseTransport | None = None) -> str:
    """Saves the ZIP file and returns the name to show. Leaves nothing behind when it fails."""
    owner, repo, ref = parse_address(address)
    complete = False
    try:
        # No redirects: another host is never asked.
        with httpx.Client(timeout=TIME_LIMIT, follow_redirects=False, transport=transport) as client:
            with client.stream("GET", f"{HOST}/{owner}/{repo}/zip/{ref}", headers={"User-Agent": "website-testing-tool"}) as answer:
                if answer.status_code in (401, 403, 404):
                    raise CodeSourceError(
                        "GitHub does not show this repository or branch. It is private or does not exist. Upload a private one as a ZIP file."
                    )
                if answer.status_code != 200:
                    raise CodeSourceError(f"GitHub answered with status {answer.status_code}. Try again later, or upload a ZIP file.")
                size = 0
                with target.open("wb") as file:
                    for chunk in answer.iter_bytes():
                        size += len(chunk)
                        if size > MAX_UPLOAD_BYTES:
                            raise CodeSourceError(
                                f"The repository is larger than {MAX_UPLOAD_BYTES // 1024 // 1024} MB. Upload a ZIP file with only the code."
                            )
                        file.write(chunk)
        with target.open("rb") as file:
            if file.read(4) != b"PK\x03\x04":
                raise CodeSourceError("GitHub did not send a ZIP file. Try again later, or upload one.")
        complete = True
    except httpx.HTTPError as exc:
        raise CodeSourceError("GitHub could not be reached. Check the internet connection of the server, or upload a ZIP file.") from exc
    finally:
        if not complete:
            target.unlink(missing_ok=True)
    return f"{owner}/{repo}" + (f" ({ref})" if ref != "HEAD" else "")
