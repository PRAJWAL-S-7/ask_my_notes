import math
import re
from collections import Counter
from dataclasses import dataclass

STOP_WORDS = frozenset(
    {
        "a", "an", "and", "are", "as", "at", "be", "been", "by", "can", "could",
        "did", "do", "does", "for", "from", "had", "has", "have", "he", "her",
        "here", "hers", "him", "his", "how", "i", "if", "in", "into", "is", "it",
        "its", "may", "me", "might", "more", "most", "my", "no", "not", "of",
        "on", "or", "our", "ours", "out", "she", "should", "so", "some", "such",
        "than", "that", "the", "their", "theirs", "them", "then", "there",
        "these", "they", "this", "those", "to", "too", "us", "was", "we", "were",
        "what", "when", "where", "which", "who", "whom", "why", "will", "with",
        "would", "you", "your", "yours",
    }
)


@dataclass(frozen=True)
class RetrievedChunk:
    chunk_id: int
    document_id: int
    document_title: str
    section_label: str
    chunk_index: int
    content: str
    word_count: int
    score: float


def tokenize(text: str, remove_stopwords: bool = True) -> list[str]:
    raw_tokens = re.findall(r"[a-z0-9]+", text.lower())
    if not remove_stopwords:
        return raw_tokens
    return [tok for tok in raw_tokens if tok not in STOP_WORDS and len(tok) > 1]


def _compute_idf(doc_token_lists: list[list[str]]) -> dict[str, float]:
    num_docs = len(doc_token_lists)
    df: Counter[str] = Counter()
    for tokens in doc_token_lists:
        df.update(set(tokens))

    return {
        term: math.log((num_docs + 1) / (freq + 1)) + 1.0
        for term, freq in df.items()
    }


def _cosine_tfidf(
    query_tokens: list[str],
    doc_tokens: list[str],
    idf: dict[str, float],
) -> float:
    if not query_tokens or not doc_tokens:
        return 0.0

    q_tf = Counter(query_tokens)
    d_tf = Counter(doc_tokens)

    q_vec = {term: (1.0 + math.log(count)) * idf.get(term, 1.0) for term, count in q_tf.items()}
    d_vec = {term: (1.0 + math.log(count)) * idf.get(term, 1.0) for term, count in d_tf.items()}

    dot = sum(q_vec[t] * d_vec.get(t, 0.0) for t in q_vec)
    if dot == 0.0:
        return 0.0

    q_norm = math.sqrt(sum(v * v for v in q_vec.values()))
    d_norm = math.sqrt(sum(v * v for v in d_vec.values()))
    if q_norm == 0.0 or d_norm == 0.0:
        return 0.0
    return dot / (q_norm * d_norm)


def _bm25_score(
    query_tokens: list[str],
    doc_tokens: list[str],
    idf: dict[str, float],
    avg_doc_len: float,
    k1: float = 1.5,
    b: float = 0.75,
) -> float:
    if not query_tokens or not doc_tokens or avg_doc_len <= 0:
        return 0.0

    d_tf = Counter(doc_tokens)
    doc_len = len(doc_tokens)
    score = 0.0

    for term in set(query_tokens):
        freq = d_tf.get(term, 0)
        if freq == 0:
            continue
        term_idf = idf.get(term, 1.0)
        numerator = freq * (k1 + 1.0)
        denominator = freq + k1 * (1.0 - b + b * (doc_len / avg_doc_len))
        score += term_idf * (numerator / denominator)

    return score


def retrieve_relevant_chunks(
    query: str,
    chunks,
    top_k: int = 4,
    min_score: float = 0.18,
) -> list[RetrievedChunk]:
    """Rank chunks with TF-IDF cosine + bounded BM25 and drop anything below min_score."""
    chunk_list = list(chunks)
    if not chunk_list or not query.strip():
        return []

    query_tokens = tokenize(query, remove_stopwords=True)
    if not query_tokens:
        query_tokens = tokenize(query, remove_stopwords=False)
    if not query_tokens:
        return []

    doc_token_lists = [tokenize(chunk.content, remove_stopwords=True) for chunk in chunk_list]
    # Keep raw tokens if stop-word removal leaves a very short chunk empty
    doc_token_lists = [
        tokens if tokens else tokenize(chunk.content, remove_stopwords=False)
        for tokens, chunk in zip(doc_token_lists, chunk_list)
    ]

    idf = _compute_idf(doc_token_lists)
    avg_doc_len = sum(len(t) for t in doc_token_lists) / max(1, len(doc_token_lists))
    unique_query_terms = set(query_tokens)

    raw_bm25_scores = [
        _bm25_score(query_tokens, doc_tokens, idf, avg_doc_len)
        for doc_tokens in doc_token_lists
    ]

    # Normalize against an ideal multi-term match instead of max(raw_bm25_scores),
    # otherwise the top chunk always gets norm_bm25=1.0 even on a weak 1-word match.
    tf_ideal = 1.5
    ideal_bm25 = sum(
        idf.get(term, 1.0) * (tf_ideal * (1.5 + 1.0)) / (tf_ideal + 1.5)
        for term in unique_query_terms
    )

    scored: list[RetrievedChunk] = []
    normalized_query = " ".join(re.findall(r"[a-z0-9]+", query.lower()))

    for chunk, doc_tokens, bm25_val in zip(chunk_list, doc_token_lists, raw_bm25_scores):
        doc_term_set = set(doc_tokens)
        overlap_count = len(unique_query_terms & doc_term_set)
        if overlap_count == 0:
            continue

        cosine = _cosine_tfidf(query_tokens, doc_tokens, idf)
        norm_bm25 = min(1.0, bm25_val / ideal_bm25) if ideal_bm25 > 0 else 0.0
        coverage = overlap_count / len(unique_query_terms)

        # Bonus when multiple consecutive query words appear verbatim
        phrase_bonus = 0.0
        if len(query_tokens) >= 2:
            chunk_lower = chunk.content.lower()
            if normalized_query and normalized_query in chunk_lower:
                phrase_bonus = 0.15

        combined_score = min(1.0, (0.45 * cosine) + (0.35 * norm_bm25) + (0.20 * coverage) + phrase_bonus)
        if len(unique_query_terms) >= 2 and overlap_count == 1:
            combined_score *= 0.85

        if combined_score >= min_score:
            scored.append(
                RetrievedChunk(
                    chunk_id=chunk.id,
                    document_id=chunk.document_id,
                    document_title=chunk.document.title,
                    section_label=chunk.section_label or f"Chunk {chunk.chunk_index + 1}",
                    chunk_index=chunk.chunk_index,
                    content=chunk.content,
                    word_count=chunk.word_count,
                    score=round(combined_score, 4),
                )
            )

    scored.sort(key=lambda item: item.score, reverse=True)
    return scored[: max(1, top_k)]
