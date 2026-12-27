from dataclasses import dataclass

from django.conf import settings

from ..models import ChatMessage, Conversation, Document, DocumentChunk
from .chunker import chunk_sections
from .extractor import extract_text_sections
from .llm_client import LLMClientError, generate_grounded_answer
from .prompt_builder import build_grounded_messages, parse_grounding_response
from .retriever import RetrievedChunk, retrieve_relevant_chunks


@dataclass(frozen=True)
class RAGResult:
    answer: str
    status: str
    sources: list[dict]
    provider: str = ""
    model: str = ""


def ingest_uploaded_document(uploaded_file, session_key: str) -> Document:
    """Extract text, chunk it, and persist both the document and its chunks."""
    file_type, sections = extract_text_sections(uploaded_file)

    chunk_size = getattr(settings, "RAG_CHUNK_SIZE_WORDS", 220)
    overlap = getattr(settings, "RAG_CHUNK_OVERLAP_WORDS", 45)
    chunks = chunk_sections(sections, chunk_size_words=chunk_size, overlap_words=overlap)

    total_words = sum(len(s.text.split()) for s in sections)

    document = Document.objects.create(
        session_key=session_key,
        title=uploaded_file.name,
        file=uploaded_file,
        file_type=file_type,
        file_size=getattr(uploaded_file, "size", 0) or 0,
        word_count=total_words,
        chunk_count=len(chunks),
    )

    chunk_objects = [
        DocumentChunk(
            document=document,
            chunk_index=chunk.chunk_index,
            section_label=chunk.section_label,
            content=chunk.content,
            word_count=chunk.word_count,
        )
        for chunk in chunks
    ]
    DocumentChunk.objects.bulk_create(chunk_objects)

    return document


def _serialize_sources(chunks: list[RetrievedChunk]) -> list[dict]:
    serialized: list[dict] = []
    for idx, chunk in enumerate(chunks, start=1):
        excerpt = chunk.content[:240].strip()
        if len(chunk.content) > 240:
            excerpt += "..."
        serialized.append(
            {
                "source_number": idx,
                "document_id": chunk.document_id,
                "document_title": chunk.document_title,
                "section_label": chunk.section_label,
                "chunk_index": chunk.chunk_index,
                "score": chunk.score,
                "excerpt": excerpt,
            }
        )
    return serialized


def answer_question(
    session_key: str,
    question: str,
    conversation: Conversation,
    document_id: int | None = None,
    current_user_message_id: int | None = None,
) -> RAGResult:
    cleaned_question = (question or "").strip()
    if not cleaned_question:
        return RAGResult(
            answer="Please enter a question to ask about your uploaded notes.",
            status="invalid_question",
            sources=[],
        )

    chunk_qs = DocumentChunk.objects.select_related("document").filter(
        document__session_key=session_key
    )
    if document_id is not None:
        chunk_qs = chunk_qs.filter(document_id=document_id)

    if not chunk_qs.exists():
        return RAGResult(
            answer=(
                "Your knowledge base has no documents yet. "
                "Upload a .txt, .md, .pdf, or .docx file on the left, then ask your question!"
            ),
            status="no_documents",
            sources=[],
        )

    top_k = getattr(settings, "RAG_TOP_K", 4)
    min_score = getattr(settings, "RAG_MIN_RELEVANCE_SCORE", 0.18)
    max_context_words = getattr(settings, "RAG_MAX_CONTEXT_WORDS", 1000)

    retrieved = retrieve_relevant_chunks(
        query=cleaned_question,
        chunks=chunk_qs,
        top_k=top_k,
        min_score=min_score,
    )

    if not retrieved:
        return RAGResult(
            answer=(
                "I searched your uploaded documents, but none of the sections matched "
                "your question closely enough. Try rephrasing with keywords from your notes "
                "or upload a document covering that topic."
            ),
            status="empty_retrieval",
            sources=[],
        )

    msg_qs = conversation.messages.all()
    if current_user_message_id is not None:
        msg_qs = msg_qs.exclude(id=current_user_message_id)
    recent_messages = list(msg_qs.order_by("-created_at", "-id")[:8])
    recent_messages.reverse()

    # Keep complete (user question -> answered assistant reply) turns for follow-up context
    history: list[dict[str, str]] = []
    pending_user: dict[str, str] | None = None
    for msg in recent_messages:
        if msg.role == ChatMessage.ROLE_USER and msg.status == "asked":
            pending_user = {"role": "user", "content": msg.content}
        elif msg.role == ChatMessage.ROLE_ASSISTANT and msg.status == "answered":
            if pending_user is not None:
                history.append(pending_user)
                pending_user = None
            history.append({"role": "assistant", "content": msg.content})
        else:
            pending_user = None

    messages, used_chunks = build_grounded_messages(
        question=cleaned_question,
        chunks=retrieved,
        chat_history=history,
        max_context_words=max_context_words,
    )

    try:
        llm_response = generate_grounded_answer(
            messages=messages,
            question=cleaned_question,
            chunks=used_chunks,
        )
    except LLMClientError as exc:
        return RAGResult(
            answer=str(exc),
            status="llm_error",
            sources=_serialize_sources(used_chunks),
        )

    is_answerable, cleaned_answer = parse_grounding_response(llm_response.text)
    if not is_answerable:
        return RAGResult(
            answer=(
                "I couldn't find enough information in your uploaded notes to answer that reliably. "
                f"{cleaned_answer}"
            ),
            status="unanswerable",
            sources=_serialize_sources(used_chunks),
            provider=llm_response.provider,
            model=llm_response.model,
        )

    return RAGResult(
        answer=cleaned_answer,
        status="answered",
        sources=_serialize_sources(used_chunks),
        provider=llm_response.provider,
        model=llm_response.model,
    )
