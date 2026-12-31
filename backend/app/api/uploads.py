"""Reads a file that is the body of a request, without trusting its announced size."""
from fastapi import HTTPException, Request, status

from app.services.requirement_documents import MAX_UPLOAD_BYTES, read_document


async def receive(request: Request, max_bytes: int) -> bytes:
    data = bytearray()
    async for part in request.stream():
        data += part
        if len(data) > max_bytes:
            raise HTTPException(
                status_code=status.HTTP_413_CONTENT_TOO_LARGE, detail=f"The file is larger than {max_bytes // 1024 // 1024} MB."
            )
    return bytes(data)


async def receive_document(request: Request, name: str) -> dict[str, object]:
    """The masked text of a requirement document. Raises DocumentError when it cannot be used."""
    return read_document(name, await receive(request, MAX_UPLOAD_BYTES))
