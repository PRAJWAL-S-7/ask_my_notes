import json

from django.conf import settings
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, render
from django.views.decorators.http import require_GET, require_POST

from .forms import DocumentUploadForm
from .models import ChatMessage, Conversation, Document
from .services.extractor import EmptyDocumentError, UnsupportedFileError
from .services.rag_pipeline import answer_question, ingest_uploaded_document


def _get_session_key(request) -> str:
    # Create a session upfront on first visit so uploads stay isolated per user
    if not request.session.session_key:
        request.session.create()
    return request.session.session_key


def _get_or_create_conversation(session_key: str) -> Conversation:
    conversation = Conversation.objects.filter(session_key=session_key).first()
    if conversation is None:
        conversation = Conversation.objects.create(
            session_key=session_key,
            title="Ask My Notes",
        )
    return conversation


def _serialize_document(doc: Document) -> dict:
    return {
        "id": doc.id,
        "title": doc.title,
        "file_type": doc.file_type.upper(),
        "file_size": doc.file_size,
        "word_count": doc.word_count,
        "chunk_count": doc.chunk_count,
        "uploaded_at": doc.uploaded_at.strftime("%b %d, %Y %H:%M"),
    }


def _serialize_message(msg: ChatMessage) -> dict:
    return {
        "id": msg.id,
        "role": msg.role,
        "content": msg.content,
        "sources": msg.sources_json or [],
        "status": msg.status,
        "created_at": msg.created_at.strftime("%H:%M"),
    }


@require_GET
def index(request):
    session_key = _get_session_key(request)
    documents = Document.objects.filter(session_key=session_key)
    conversation = _get_or_create_conversation(session_key)
    chat_messages = conversation.messages.all()

    provider = getattr(settings, "LLM_PROVIDER", "openai")
    api_key = getattr(settings, "LLM_API_KEY", "")
    model = getattr(settings, "LLM_MODEL", "gpt-4o-mini")
    needs_key = provider in {"openai", "gemini"}
    is_llm_configured = (not needs_key) or bool(api_key and api_key != "your-api-key-here")

    context = {
        "documents": documents,
        "chat_messages": chat_messages,
        "llm_provider": provider,
        "llm_model": model,
        "is_llm_configured": is_llm_configured,
        "max_upload_mb": getattr(settings, "MAX_UPLOAD_SIZE_MB", 10),
    }
    return render(request, "notes_qa/index.html", context)


@require_POST
def upload_document(request):
    session_key = _get_session_key(request)
    form = DocumentUploadForm(request.POST, request.FILES)
    if not form.is_valid():
        errors = [str(err) for err_list in form.errors.values() for err in err_list]
        return JsonResponse(
            {"ok": False, "error": " ".join(errors) or "Invalid file upload."},
            status=400,
        )

    uploaded_file = form.cleaned_data["file"]
    try:
        document = ingest_uploaded_document(uploaded_file, session_key=session_key)
    except (UnsupportedFileError, EmptyDocumentError) as exc:
        return JsonResponse({"ok": False, "error": str(exc)}, status=400)
    except Exception:
        return JsonResponse(
            {
                "ok": False,
                "error": "An unexpected error occurred while processing the document.",
            },
            status=500,
        )

    return JsonResponse(
        {"ok": True, "document": _serialize_document(document)},
        status=201,
    )


@require_POST
def delete_document(request, doc_id: int):
    session_key = _get_session_key(request)
    document = get_object_or_404(Document, id=doc_id, session_key=session_key)
    if document.file:
        document.file.delete(save=False)
    document.delete()
    return JsonResponse({"ok": True, "deleted_id": doc_id})


@require_POST
def ask_question_view(request):
    session_key = _get_session_key(request)
    conversation = _get_or_create_conversation(session_key)

    if request.content_type and "application/json" in request.content_type:
        try:
            payload = json.loads(request.body.decode("utf-8") or "{}")
        except (ValueError, UnicodeDecodeError):
            return JsonResponse(
                {"ok": False, "error": "Invalid JSON request body."},
                status=400,
            )
    else:
        payload = request.POST

    question = (payload.get("question") or "").strip()
    if not question:
        return JsonResponse(
            {"ok": False, "error": "Please enter a question before sending."},
            status=400,
        )

    raw_doc_id = payload.get("document_id")
    document_id = None
    if raw_doc_id not in (None, "", "all"):
        try:
            document_id = int(raw_doc_id)
        except (TypeError, ValueError):
            return JsonResponse(
                {"ok": False, "error": "Invalid document filter selected."},
                status=400,
            )
        if not Document.objects.filter(id=document_id, session_key=session_key).exists():
            return JsonResponse(
                {"ok": False, "error": "Selected document was not found in your knowledge base."},
                status=404,
            )

    user_msg = ChatMessage.objects.create(
        conversation=conversation,
        role=ChatMessage.ROLE_USER,
        content=question,
        status="asked",
    )

    result = answer_question(
        session_key=session_key,
        question=question,
        conversation=conversation,
        document_id=document_id,
        current_user_message_id=user_msg.id,
    )

    assistant_msg = ChatMessage.objects.create(
        conversation=conversation,
        role=ChatMessage.ROLE_ASSISTANT,
        content=result.answer,
        sources_json=result.sources,
        status=result.status,
    )

    return JsonResponse(
        {
            "ok": True,
            "user_message": _serialize_message(user_msg),
            "assistant_message": _serialize_message(assistant_msg),
            "provider": result.provider,
            "model": result.model,
        }
    )


@require_POST
def clear_chat(request):
    session_key = _get_session_key(request)
    conversation = _get_or_create_conversation(session_key)
    conversation.messages.all().delete()
    return JsonResponse({"ok": True})
