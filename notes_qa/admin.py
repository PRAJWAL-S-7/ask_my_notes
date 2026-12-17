from django.contrib import admin
from .models import ChatMessage, Conversation, Document, DocumentChunk


@admin.register(Document)
class DocumentAdmin(admin.ModelAdmin):
    list_display = ("title", "file_type", "word_count", "chunk_count", "uploaded_at")
    search_fields = ("title", "file_type")
    list_filter = ("file_type", "uploaded_at")


@admin.register(DocumentChunk)
class DocumentChunkAdmin(admin.ModelAdmin):
    list_display = ("document", "chunk_index", "section_label", "word_count")
    search_fields = ("document__title", "content")


@admin.register(Conversation)
class ConversationAdmin(admin.ModelAdmin):
    list_display = ("title", "session_key", "created_at", "updated_at")


@admin.register(ChatMessage)
class ChatMessageAdmin(admin.ModelAdmin):
    list_display = ("conversation", "role", "status", "created_at")
    list_filter = ("role", "status")
