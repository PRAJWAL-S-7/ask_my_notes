import re
from dataclasses import dataclass

from .extractor import ExtractedSection


@dataclass(frozen=True)
class TextChunk:
    chunk_index: int
    section_label: str
    content: str
    word_count: int


def _normalize_whitespace(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def _split_words_with_overlap(
    words: list[str],
    chunk_size_words: int,
    overlap_words: int,
) -> list[str]:
    if not words:
        return []
    if len(words) <= chunk_size_words:
        return [" ".join(words)]

    step = max(1, chunk_size_words - overlap_words)
    slices: list[str] = []
    start = 0
    while start < len(words):
        end = min(len(words), start + chunk_size_words)
        slices.append(" ".join(words[start:end]))
        if end >= len(words):
            break
        start += step
    return slices


def chunk_sections(
    sections: list[ExtractedSection],
    chunk_size_words: int = 220,
    overlap_words: int = 45,
) -> list[TextChunk]:
    """Split sections into overlapping word windows so sentences at boundaries aren't cut in half."""
    safe_chunk_size = max(30, chunk_size_words)
    safe_overlap = max(0, min(overlap_words, safe_chunk_size - 10))

    chunks: list[TextChunk] = []
    chunk_idx = 0

    for section in sections:
        cleaned = _normalize_whitespace(section.text)
        if not cleaned:
            continue

        words = cleaned.split(" ")
        text_slices = _split_words_with_overlap(words, safe_chunk_size, safe_overlap)

        for part_idx, text_slice in enumerate(text_slices, start=1):
            if len(text_slices) > 1 and section.label != "Document":
                label = f"{section.label} (Part {part_idx})"
            elif section.label != "Document":
                label = section.label
            else:
                label = f"Section {chunk_idx + 1}"

            chunks.append(
                TextChunk(
                    chunk_index=chunk_idx,
                    section_label=label,
                    content=text_slice,
                    word_count=len(text_slice.split()),
                )
            )
            chunk_idx += 1

    return chunks
