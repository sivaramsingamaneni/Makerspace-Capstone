"""Deterministic, metadata-preserving document chunking (Phase 9.2).

Parses ``[Page N]`` and ``[Section: ...]`` markers emitted by Phase 9.1 extraction,
splits along paragraph/sentence boundaries before falling back to character slices,
and produces stable SHA-256 chunk IDs without mixing document versions.
"""

import hashlib
import re
import uuid
from dataclasses import dataclass

_PAGE_MARKER_RE = re.compile(r"^\[Page\s+(\d+)\]\s*$")
_SECTION_MARKER_RE = re.compile(r"^\[Section:\s*(.+?)\]\s*$")
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+")


@dataclass(frozen=True)
class ChunkSourceRef:
    document_id: str
    version_id: str
    version_number: int
    category: str
    source_filename: str
    content_sha256: str
    page_number: int | None = None
    section_title: str | None = None


@dataclass(frozen=True)
class TextChunk:
    chunk_id: str
    chunk_index: int
    text: str
    text_sha256: str
    source: ChunkSourceRef


def _split_oversized_text(text: str, max_chars: int, overlap: int) -> list[str]:
    """Split text along sentence boundaries, falling back to slices for very long segments."""
    sentences = [s.strip() for s in _SENTENCE_SPLIT_RE.split(text) if s.strip()]
    if not sentences:
        return []

    pieces: list[str] = []
    current = ""
    for sent in sentences:
        if len(sent) > max_chars:
            if current:
                pieces.append(current)
                current = ""
            step = max(1, max_chars - overlap)
            for start in range(0, len(sent), step):
                part = sent[start : start + max_chars].strip()
                if part:
                    pieces.append(part)
                if start + max_chars >= len(sent):
                    break
            continue

        candidate = f"{current} {sent}".strip() if current else sent
        if len(candidate) <= max_chars:
            current = candidate
        else:
            if current:
                pieces.append(current)
            if overlap > 0 and current:
                tail = current[-overlap:].lstrip()
                cand_with_tail = f"{tail} {sent}".strip()
                current = cand_with_tail if len(cand_with_tail) <= max_chars else sent
            else:
                current = sent
    if current:
        pieces.append(current)
    return pieces


def _make_chunk_id(
    document_id: uuid.UUID,
    version_id: uuid.UUID,
    chunk_index: int,
    text_sha256: str,
) -> str:
    raw = f"{document_id}:{version_id}:{chunk_index}:{text_sha256}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]


def chunk_document_text(
    *,
    document_id: uuid.UUID,
    version_id: uuid.UUID,
    version_number: int,
    category: str,
    source_filename: str,
    content_sha256: str,
    extracted_text: str | None,
    chunk_size: int = 800,
    chunk_overlap: int = 120,
) -> list[TextChunk]:
    """Deterministically chunk extracted text preserving page and section references."""
    if chunk_size <= 0:
        raise ValueError("chunk_size must be positive.")
    if chunk_overlap < 0 or chunk_overlap >= chunk_size:
        raise ValueError("chunk_overlap must satisfy 0 <= chunk_overlap < chunk_size.")
    if not extracted_text or not extracted_text.strip():
        return []

    blocks = [b.strip() for b in re.split(r"\n{2,}", extracted_text) if b.strip()]
    current_page: int | None = None
    current_section: str | None = None

    segments: list[tuple[int | None, str | None, str]] = []
    for block in blocks:
        lines = block.splitlines()
        first = lines[0].strip()
        pm = _PAGE_MARKER_RE.match(first)
        if pm:
            current_page = int(pm.group(1))
            rest = "\n".join(lines[1:]).strip()
            if not rest:
                continue
            block = rest
            lines = block.splitlines()
            first = lines[0].strip()

        sm = _SECTION_MARKER_RE.match(first)
        if sm:
            current_section = sm.group(1).strip()
            rest = "\n".join(lines[1:]).strip()
            if not rest:
                continue
            block = rest

        segments.append((current_page, current_section, block))

    chunks: list[TextChunk] = []
    buf = ""
    buf_page: int | None = None
    buf_section: str | None = None

    def _flush(text_val: str, page_val: int | None, sec_val: str | None) -> None:
        cleaned = text_val.strip()
        if not cleaned:
            return
        idx = len(chunks)
        t_hash = hashlib.sha256(cleaned.encode("utf-8")).hexdigest()
        src = ChunkSourceRef(
            document_id=str(document_id),
            version_id=str(version_id),
            version_number=version_number,
            category=category,
            source_filename=source_filename,
            content_sha256=content_sha256,
            page_number=page_val,
            section_title=sec_val,
        )
        chunks.append(
            TextChunk(
                chunk_id=_make_chunk_id(document_id, version_id, idx, t_hash),
                chunk_index=idx,
                text=cleaned,
                text_sha256=t_hash,
                source=src,
            )
        )

    for page_num, section, seg_text in segments:
        if len(seg_text) > chunk_size:
            if buf:
                _flush(buf, buf_page, buf_section)
                buf = ""
            for piece in _split_oversized_text(seg_text, chunk_size, chunk_overlap):
                _flush(piece, page_num, section)
            continue

        if not buf:
            buf = seg_text
            buf_page = page_num
            buf_section = section
            continue

        # Flush cleanly on page/section transition or when adding would exceed chunk_size
        candidate = f"{buf}\n\n{seg_text}"
        if (page_num != buf_page or section != buf_section) or len(candidate) > chunk_size:
            _flush(buf, buf_page, buf_section)
            if (
                chunk_overlap > 0
                and page_num == buf_page
                and section == buf_section
            ):
                tail = buf[-chunk_overlap:].lstrip()
                cand_tail = f"{tail}\n\n{seg_text}"
                buf = cand_tail if len(cand_tail) <= chunk_size else seg_text
            else:
                buf = seg_text
            buf_page = page_num
            buf_section = section
        else:
            buf = candidate

    if buf:
        _flush(buf, buf_page, buf_section)

    return chunks
