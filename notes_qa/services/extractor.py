from dataclasses import dataclass
from io import BytesIO
from pathlib import Path

from docx import Document as DocxDocument
from pypdf import PdfReader


class UnsupportedFileError(Exception):
    pass


class EmptyDocumentError(Exception):
    pass


@dataclass(frozen=True)
class ExtractedSection:
    label: str
    text: str


def _decode_text_bytes(raw_bytes: bytes) -> str:
    for encoding in ("utf-8-sig", "utf-8", "cp1252", "latin-1"):
        try:
            return raw_bytes.decode(encoding)
        except UnicodeDecodeError:
            continue
    return raw_bytes.decode("utf-8", errors="replace")


def _extract_pdf_sections(raw_bytes: bytes) -> list[ExtractedSection]:
    try:
        reader = PdfReader(BytesIO(raw_bytes))
        if reader.is_encrypted:
            raise UnsupportedFileError(
                "This PDF is password-protected. Please upload an unencrypted PDF."
            )
        sections: list[ExtractedSection] = []
        for idx, page in enumerate(reader.pages, start=1):
            page_text = (page.extract_text() or "").strip()
            if page_text:
                sections.append(ExtractedSection(label=f"Page {idx}", text=page_text))
        return sections
    except UnsupportedFileError:
        raise
    except Exception as exc:
        raise UnsupportedFileError(
            f"Could not read the PDF file ({exc}). Please ensure it is a valid PDF."
        ) from exc


def _extract_docx_sections(raw_bytes: bytes) -> list[ExtractedSection]:
    try:
        doc = DocxDocument(BytesIO(raw_bytes))
        parts: list[str] = []
        for paragraph in doc.paragraphs:
            text = paragraph.text.strip()
            if text:
                parts.append(text)
        for table in doc.tables:
            for row in table.rows:
                row_text = " | ".join(cell.text.strip() for cell in row.cells if cell.text.strip())
                if row_text:
                    parts.append(row_text)
        combined = "\n".join(parts).strip()
        return [ExtractedSection(label="Document", text=combined)] if combined else []
    except Exception as exc:
        raise UnsupportedFileError(
            f"Could not read the DOCX file ({exc}). Please ensure it is a valid Word document."
        ) from exc


def extract_text_sections(uploaded_file) -> tuple[str, list[ExtractedSection]]:
    """Read raw text from .txt, .md, .pdf, or .docx uploads into labeled sections."""
    filename = getattr(uploaded_file, "name", "")
    ext = Path(filename).suffix.lower()

    # Rewind before/after reading so Django's FileField still has the full stream to save
    if hasattr(uploaded_file, "seek"):
        uploaded_file.seek(0)
    raw_bytes = uploaded_file.read()
    if hasattr(uploaded_file, "seek"):
        uploaded_file.seek(0)

    if not raw_bytes:
        raise EmptyDocumentError("The uploaded file is empty.")

    if ext in {".txt", ".md"}:
        text = _decode_text_bytes(raw_bytes).strip()
        sections = [ExtractedSection(label="Document", text=text)] if text else []
        file_type = ext.lstrip(".")
    elif ext == ".pdf":
        sections = _extract_pdf_sections(raw_bytes)
        file_type = "pdf"
    elif ext == ".docx":
        sections = _extract_docx_sections(raw_bytes)
        file_type = "docx"
    else:
        raise UnsupportedFileError(
            f"Unsupported file format '{ext or 'unknown'}'. "
            "Supported formats are .txt, .md, .pdf, and .docx."
        )

    total_words = sum(len(section.text.split()) for section in sections)
    if total_words == 0:
        raise EmptyDocumentError(
            "No readable text was found in this file. "
            "If this is a scanned PDF without embedded text, please upload a text-based PDF or .txt/.docx file."
        )

    return file_type, sections
