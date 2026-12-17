from django.urls import path
from . import views

app_name = "notes_qa"

urlpatterns = [
    path("", views.index, name="index"),
    path("api/documents/upload/", views.upload_document, name="upload_document"),
    path("api/documents/<int:doc_id>/delete/", views.delete_document, name="delete_document"),
    path("api/chat/ask/", views.ask_question_view, name="ask_question"),
    path("api/chat/clear/", views.clear_chat, name="clear_chat"),
]
