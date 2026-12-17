from .retriever import RetrievedChunk

NOT_IN_NOTES_PREFIX = "NOT_IN_NOTES:"

SYSTEM_PROMPT = """You are Ask My Notes, a precise document Q&A assistant.
Your job is to answer the user's question using ONLY the retrieved excerpts from their uploaded notes.

Strict Grounding Rules:
1. Base every claim strictly on the <retrieved_notes> excerpts provided in the user message.
2. Do NOT use outside/general world knowledge, assumptions, or facts not explicitly supported by the excerpts.
3. Cite your sources inline using the excerpt tag, such as [Source 1] or [Source 2].
4. If the retrieved excerpts do not contain enough information to answer the question, respond starting EXACTLY with:
NOT_IN_NOTES: <brief explanation of what information is missing from the uploaded notes>
5. Keep answers clear, concise, and directly responsive to the user's question."""


def select_chunks_within_budget(
    chunks: list[RetrievedChunk],
    max_context_words: int = 1000,
) -> list[RetrievedChunk]:
    """Always keep at least the top chunk, then pack as many more as fit the word cap."""
    selected: list[RetrievedChunk] = []
    used_words = 0

    for chunk in chunks:
        chunk_words = chunk.word_count or len(chunk.content.split())
        if selected and (used_words + chunk_words > max_context_words):
            break
        selected.append(chunk)
        used_words += chunk_words

    return selected


def build_grounded_messages(
    question: str,
    chunks: list[RetrievedChunk],
    chat_history: list[dict[str, str]] | None = None,
    max_context_words: int = 1000,
) -> tuple[list[dict[str, str]], list[RetrievedChunk]]:
    budgeted_chunks = select_chunks_within_budget(chunks, max_context_words=max_context_words)

    context_blocks: list[str] = []
    for idx, chunk in enumerate(budgeted_chunks, start=1):
        context_blocks.append(
            f"[Source {idx}] Document: {chunk.document_title} | Section: {chunk.section_label} | Relevance: {chunk.score:.2f}\n"
            f"{chunk.content}"
        )

    joined_context = "\n\n---\n\n".join(context_blocks)
    user_prompt = (
        "<retrieved_notes>\n"
        f"{joined_context}\n"
        "</retrieved_notes>\n\n"
        f"User Question: {question.strip()}\n\n"
        "Answer using ONLY <retrieved_notes>. If the answer is not in <retrieved_notes>, start with NOT_IN_NOTES:"
    )

    messages: list[dict[str, str]] = [{"role": "system", "content": SYSTEM_PROMPT}]

    # Pass a short window of prior turns for follow-up questions without bloating the prompt
    if chat_history:
        for msg in chat_history[-4:]:
            role = msg.get("role")
            content = (msg.get("content") or "").strip()
            if role in ("user", "assistant") and content:
                messages.append({"role": role, "content": content})

    messages.append({"role": "user", "content": user_prompt})
    return messages, budgeted_chunks


def parse_grounding_response(raw_answer: str) -> tuple[bool, str]:
    text = (raw_answer or "").strip()
    if not text:
        return False, "The model returned an empty response. Please try asking again."

    if text.upper().startswith(NOT_IN_NOTES_PREFIX):
        detail = text[len(NOT_IN_NOTES_PREFIX):].strip()
        if not detail:
            detail = "The uploaded documents do not contain enough information to answer that question."
        return False, detail

    return True, text
