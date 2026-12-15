import hashlib
import re
from dataclasses import dataclass
from typing import Any

from app.security.rag_validator import ValidatedKnowledgeDocument, sanitize_rag_metadata

_HEADING_RE = re.compile(r"^(#{1,4})\s+(.+)$")


@dataclass(frozen=True)
class DocumentChunkDraft:
    chunk_index: int
    content: str
    token_count: int
    content_hash: str
    section_heading: str | None
    metadata_json: dict[str, Any]


def _estimate_tokens(text: str) -> int:
    return len(text.split())


def _split_blocks_preserving_lists(section_text: str) -> list[str]:
    """Split a section into paragraph/list blocks without breaking bullet or numbered lists mid-item."""
    lines = section_text.splitlines()
    blocks: list[str] = []
    current: list[str] = []
    for line in lines:
        stripped = line.strip()
        if not stripped:
            if current:
                blocks.append("\n".join(current).strip())
                current = []
        else:
            current.append(line.rstrip())
    if current:
        blocks.append("\n".join(current).strip())
    return [b for b in blocks if b]


def chunk_document(
    doc: ValidatedKnowledgeDocument,
    *,
    max_tokens: int = 320,
    overlap_tokens: int = 40,
) -> list[DocumentChunkDraft]:
    """Semantically chunk a validated document while preserving headings, lists, and provenance metadata."""
    max_tok = max(50, int(max_tokens))
    overlap_tok = max(0, min(int(overlap_tokens), max_tok // 2))

    # Parse into (heading, body_lines) sections
    sections: list[tuple[str | None, str]] = []
    cur_heading: str | None = None
    cur_lines: list[str] = []

    for line in doc.content.splitlines():
        m = _HEADING_RE.match(line.strip())
        if m:
            if cur_lines:
                body = "\n".join(cur_lines).strip()
                if body:
                    sections.append((cur_heading, body))
                cur_lines = []
            cur_heading = m.group(2).strip()
        else:
            cur_lines.append(line)
    if cur_lines:
        body = "\n".join(cur_lines).strip()
        if body:
            sections.append((cur_heading, body))

    if not sections:
        sections = [(None, doc.content.strip())]

    raw_chunks: list[tuple[str | None, str]] = []
    for heading, body in sections:
        blocks = _split_blocks_preserving_lists(body)
        if not blocks:
            continue
        acc_blocks: list[str] = []
        acc_tokens = 0
        prefix = f"[{heading}]\n" if heading else ""

        for blk in blocks:
            blk_tokens = _estimate_tokens(blk)
            if acc_blocks and (acc_tokens + blk_tokens > max_tok):
                chunk_body = f"{prefix}" + "\n\n".join(acc_blocks)
                raw_chunks.append((heading, chunk_body.strip()))

                # Keep trailing overlap words from last block(s)
                if overlap_tok > 0:
                    tail_words = " ".join(acc_blocks).split()[-overlap_tok:]
                    overlap_text = " ".join(tail_words).strip()
                    acc_blocks = [overlap_text] if overlap_text else []
                    acc_tokens = _estimate_tokens(overlap_text)
                else:
                    acc_blocks = []
                    acc_tokens = 0

            # If single block exceeds max_tok, split cleanly by sentences/words
            if blk_tokens > max_tok and not acc_blocks:
                words = blk.split()
                step = max(1, max_tok - overlap_tok)
                for i in range(0, len(words), step):
                    piece = " ".join(words[i : i + max_tok])
                    raw_chunks.append((heading, f"{prefix}{piece}".strip()))
                continue

            acc_blocks.append(blk)
            acc_tokens += blk_tokens

        if acc_blocks:
            chunk_body = f"{prefix}" + "\n\n".join(acc_blocks)
            raw_chunks.append((heading, chunk_body.strip()))

    drafts: list[DocumentChunkDraft] = []
    for idx, (heading, chunk_text) in enumerate(raw_chunks):
        c_hash = hashlib.sha256(f"{doc.content_hash}:{idx}:{chunk_text}".encode("utf-8")).hexdigest()
        meta = sanitize_rag_metadata(
            {
                "title": doc.title,
                "category": doc.category,
                "source_name": doc.source_name,
                "source_ref": doc.source_ref,
                "version": doc.version,
                "applicable_scope": doc.applicable_scope,
                "trust_level": doc.trust_level,
                "tags": doc.tags,
                "section_heading": heading or "",
                "chunk_index": idx,
            }
        )
        drafts.append(
            DocumentChunkDraft(
                chunk_index=idx,
                content=chunk_text,
                token_count=_estimate_tokens(chunk_text),
                content_hash=c_hash,
                section_heading=heading,
                metadata_json=meta,
            )
        )
    return drafts
