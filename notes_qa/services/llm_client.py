import re
from dataclasses import dataclass

import requests
from django.conf import settings

from .prompt_builder import NOT_IN_NOTES_PREFIX
from .retriever import RetrievedChunk, tokenize


class LLMClientError(Exception):
    pass


class LLMConfigurationError(LLMClientError):
    pass


@dataclass(frozen=True)
class LLMResponse:
    text: str
    provider: str
    model: str


def _require_api_key(api_key: str, provider: str) -> str:
    if not api_key or api_key in {"your-api-key-here", "changeme"}:
        raise LLMConfigurationError(
            f"LLM_API_KEY is not configured for provider '{provider}'. "
            "Add your API key to .env (or set LLM_PROVIDER=local_extractive for offline extractive testing)."
        )
    return api_key


def _call_openai_compatible(
    messages: list[dict[str, str]],
    endpoint: str,
    api_key: str,
    model: str,
    timeout: int,
    max_tokens: int,
    temperature: float,
    provider_name: str,
) -> LLMResponse:
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    payload = {
        "model": model,
        "messages": messages,
        "temperature": temperature,
        "max_tokens": max_tokens,
    }

    try:
        resp = requests.post(endpoint, headers=headers, json=payload, timeout=timeout)
    except requests.RequestException as exc:
        raise LLMClientError(
            f"Could not reach {provider_name} API. Please check your network connection and settings."
        ) from exc

    if resp.status_code >= 400:
        raise LLMClientError(
            f"{provider_name} API request failed with HTTP {resp.status_code}."
        )

    try:
        data = resp.json()
        text = data["choices"][0]["message"]["content"].strip()
    except (ValueError, KeyError, IndexError, TypeError) as exc:
        raise LLMClientError(
            f"Unexpected JSON response format from {provider_name} API."
        ) from exc

    return LLMResponse(text=text, provider=provider_name, model=model)


def _call_gemini(
    messages: list[dict[str, str]],
    api_key: str,
    model: str,
    timeout: int,
    max_tokens: int,
    temperature: float,
) -> LLMResponse:
    system_parts = [m["content"] for m in messages if m["role"] == "system"]
    contents = []
    for msg in messages:
        if msg["role"] == "system":
            continue
        gemini_role = "model" if msg["role"] == "assistant" else "user"
        contents.append({"role": gemini_role, "parts": [{"text": msg["content"]}]})

    endpoint = (
        f"https://generativelanguage.googleapis.com/v1beta/models/"
        f"{model}:generateContent"
    )
    payload: dict = {
        "contents": contents,
        "generationConfig": {
            "temperature": temperature,
            "maxOutputTokens": max_tokens,
        },
    }
    if system_parts:
        payload["systemInstruction"] = {"parts": [{"text": "\n\n".join(system_parts)}]}

    try:
        resp = requests.post(
            endpoint,
            headers={
                "Content-Type": "application/json",
                "x-goog-api-key": api_key,
            },
            json=payload,
            timeout=timeout,
        )
    except requests.RequestException as exc:
        raise LLMClientError(
            "Could not reach Gemini API. Please check your network connection and try again."
        ) from exc

    if resp.status_code >= 400:
        raise LLMClientError(
            f"Gemini API request failed with HTTP {resp.status_code}."
        )

    try:
        data = resp.json()
        parts = data["candidates"][0]["content"]["parts"]
        text = "".join(part.get("text", "") for part in parts).strip()
    except (ValueError, KeyError, IndexError, TypeError) as exc:
        raise LLMClientError("Unexpected JSON response format from Gemini API.") from exc

    return LLMResponse(text=text, provider="gemini", model=model)


def _call_ollama(
    messages: list[dict[str, str]],
    base_url: str,
    model: str,
    timeout: int,
    temperature: float,
) -> LLMResponse:
    endpoint = base_url or "http://localhost:11434/api/chat"
    payload = {
        "model": model or "llama3.2",
        "messages": messages,
        "stream": False,
        "options": {"temperature": temperature},
    }

    try:
        resp = requests.post(
            endpoint,
            headers={"Content-Type": "application/json"},
            json=payload,
            timeout=timeout,
        )
    except requests.RequestException as exc:
        raise LLMClientError(
            "Could not reach Ollama. Please verify that the local Ollama server is running."
        ) from exc

    if resp.status_code >= 400:
        raise LLMClientError(f"Ollama request failed with HTTP {resp.status_code}.")

    try:
        data = resp.json()
        text = data["message"]["content"].strip()
    except (ValueError, KeyError, TypeError) as exc:
        raise LLMClientError("Unexpected JSON response format from Ollama.") from exc

    return LLMResponse(text=text, provider="ollama", model=model)


def _local_extractive_answer(question: str, chunks: list[RetrievedChunk]) -> LLMResponse:
    # Offline fallback: pull the sentences with the highest query-term overlap
    query_terms = set(tokenize(question, remove_stopwords=True))
    if not query_terms:
        query_terms = set(tokenize(question, remove_stopwords=False))

    scored_sentences: list[tuple[int, int, str]] = []
    for idx, chunk in enumerate(chunks, start=1):
        sentences = re.split(r"(?<=[.!?])\s+", chunk.content.strip())
        for sentence in sentences:
            sent_terms = set(tokenize(sentence, remove_stopwords=True))
            overlap = len(query_terms & sent_terms)
            if overlap > 0:
                scored_sentences.append((overlap, idx, sentence.strip()))

    if not scored_sentences:
        return LLMResponse(
            text=f"{NOT_IN_NOTES_PREFIX} None of the retrieved sentences directly address your question.",
            provider="local_extractive",
            model="extractive-v1",
        )

    scored_sentences.sort(key=lambda item: item[0], reverse=True)
    top_sentences = scored_sentences[:3]
    lines = [f"{sentence} [Source {src_idx}]" for _, src_idx, sentence in top_sentences]
    answer = " ".join(lines)
    return LLMResponse(
        text=answer,
        provider="local_extractive",
        model="extractive-v1",
    )


def generate_grounded_answer(
    messages: list[dict[str, str]],
    question: str,
    chunks: list[RetrievedChunk],
) -> LLMResponse:
    provider = getattr(settings, "LLM_PROVIDER", "openai").lower()
    api_key = getattr(settings, "LLM_API_KEY", "")
    model = getattr(settings, "LLM_MODEL", "gpt-4o-mini")
    base_url = getattr(settings, "LLM_BASE_URL", "")
    timeout = getattr(settings, "LLM_TIMEOUT_SECONDS", 30)
    max_tokens = getattr(settings, "LLM_MAX_TOKENS", 600)
    temperature = getattr(settings, "LLM_TEMPERATURE", 0.1)

    if provider == "local_extractive":
        return _local_extractive_answer(question, chunks)

    if provider == "openai":
        key = _require_api_key(api_key, provider)
        endpoint = base_url or "https://api.openai.com/v1/chat/completions"
        return _call_openai_compatible(
            messages=messages,
            endpoint=endpoint,
            api_key=key,
            model=model or "gpt-4o-mini",
            timeout=timeout,
            max_tokens=max_tokens,
            temperature=temperature,
            provider_name="openai",
        )

    if provider == "openai_compatible":
        if not base_url:
            raise LLMConfigurationError(
                "LLM_BASE_URL must be set when using LLM_PROVIDER=openai_compatible."
            )
        return _call_openai_compatible(
            messages=messages,
            endpoint=base_url,
            api_key=api_key,
            model=model,
            timeout=timeout,
            max_tokens=max_tokens,
            temperature=temperature,
            provider_name="openai_compatible",
        )

    if provider == "gemini":
        key = _require_api_key(api_key, provider)
        return _call_gemini(
            messages=messages,
            api_key=key,
            model=model or "gemini-3.8-flash",
            timeout=timeout,
            max_tokens=max_tokens,
            temperature=temperature,
        )

    if provider == "ollama":
        return _call_ollama(
            messages=messages,
            base_url=base_url,
            model=model or "llama3.2",
            timeout=timeout,
            temperature=temperature,
        )

    raise LLMConfigurationError(
        f"Unsupported LLM_PROVIDER '{provider}'. "
        "Choose one of: openai, gemini, openai_compatible, ollama, local_extractive."
    )
