from django.db import models


class Document(models.Model):
    # Scoped to session_key so each browser session gets its own private notes store
    session_key = models.CharField(max_length=64, db_index=True, blank=True)
    title = models.CharField(max_length=255)
    file = models.FileField(upload_to="documents/")
    file_type = models.CharField(max_length=16)
    file_size = models.PositiveIntegerField(default=0)
    word_count = models.PositiveIntegerField(default=0)
    chunk_count = models.PositiveIntegerField(default=0)
    uploaded_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-uploaded_at"]

    def __str__(self) -> str:
        return f"{self.title} ({self.file_type}, {self.chunk_count} chunks)"


class DocumentChunk(models.Model):
    document = models.ForeignKey(
        Document,
        on_delete=models.CASCADE,
        related_name="chunks",
    )
    chunk_index = models.PositiveIntegerField()
    section_label = models.CharField(max_length=120, blank=True)
    content = models.TextField()
    word_count = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ["document", "chunk_index"]
        unique_together = ("document", "chunk_index")

    def __str__(self) -> str:
        label = self.section_label or f"Chunk {self.chunk_index + 1}"
        return f"{self.document.title} - {label}"


class Conversation(models.Model):
    session_key = models.CharField(max_length=64, db_index=True)
    title = models.CharField(max_length=255, default="Ask My Notes")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-updated_at"]

    def __str__(self) -> str:
        return f"{self.title} ({self.session_key[:8]})"


class ChatMessage(models.Model):
    ROLE_USER = "user"
    ROLE_ASSISTANT = "assistant"
    ROLE_CHOICES = [
        (ROLE_USER, "User"),
        (ROLE_ASSISTANT, "Assistant"),
    ]

    conversation = models.ForeignKey(
        Conversation,
        on_delete=models.CASCADE,
        related_name="messages",
    )
    role = models.CharField(max_length=16, choices=ROLE_CHOICES)
    content = models.TextField()
    sources_json = models.JSONField(default=list, blank=True)
    status = models.CharField(max_length=32, default="answered")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["created_at", "id"]

    def __str__(self) -> str:
        return f"[{self.role}] {self.content[:50]}"
