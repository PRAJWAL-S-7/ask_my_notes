import json
import shutil
import tempfile
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import requests
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from docx import Document as DocxBuilder

from .models import ChatMessage, Document, DocumentChunk
from .services.chunker import chunk_sections
from .services.extractor import ExtractedSection
from .services.prompt_builder import build_grounded_messages, parse_grounding_response
from .services.retriever import retrieve_relevant_chunks


class ChunkerAndRetrieverTests(TestCase):
    def test_chunk_sections_splits_with_overlap(self):
        words = [f"word{i}" for i in range(120)]
        sections = [ExtractedSection(label="Page 1", text=" ".join(words))]

        chunks = chunk_sections(sections, chunk_size_words=50, overlap_words=10)

        self.assertEqual(len(chunks), 3)
        self.assertEqual(chunks[0].word_count, 50)
        # Last 10 words of chunk 0 should carry over to the start of chunk 1
        c0_words = chunks[0].content.split()
        c1_words = chunks[1].content.split()
        self.assertEqual(c0_words[-10:], c1_words[:10])

    def test_retrieve_relevant_chunks_ranks_best_match_and_handles_empty(self):
        fake_doc = SimpleNamespace(id=1, title="architecture.md")
        chunks = [
            SimpleNamespace(
                id=1,
                document_id=1,
                document=fake_doc,
                section_label="Section 1",
                chunk_index=0,
                content="Django views handle HTTP requests and persist uploaded notes in SQLite.",
                word_count=11,
            ),
            SimpleNamespace(
                id=2,
                document_id=1,
                document=fake_doc,
                section_label="Section 2",
                chunk_index=1,
                content="Baking sourdough bread requires flour, water, salt, and fermentation time.",
                word_count=10,
            ),
        ]

        hits = retrieve_relevant_chunks("How does Django handle uploaded notes?", chunks, top_k=2)
        self.assertEqual(len(hits), 1)
        self.assertEqual(hits[0].chunk_id, 1)

        empty_hits = retrieve_relevant_chunks("quantum entanglement astrophysics", chunks, top_k=2)
        self.assertEqual(empty_hits, [])

    def test_single_shared_word_in_unrelated_chunk_is_filtered_out(self):
        fake_doc = SimpleNamespace(id=1, title="baking.txt")
        long_unrelated = (
            "Sourdough baking begins with mixing flour and filtered water in a large bowl "
            "before autolyse rests on the counter. Folding dough gently builds gluten strength "
            "while bulk fermentation develops flavor over time inside a warm kitchen. Shaping "
            "boules carefully preserves gas bubbles prior to cold proofing overnight inside "
            "banneton baskets dusted with rice flour. Preheating a Dutch oven ensures crisp "
            "crusts and open crumb structure once loaves bake under steam during early oven spring."
        )
        chunks = [
            SimpleNamespace(
                id=1,
                document_id=1,
                document=fake_doc,
                section_label="Section 1",
                chunk_index=0,
                content=long_unrelated,
                word_count=len(long_unrelated.split()),
            )
        ]

        hits = retrieve_relevant_chunks(
            "What is the refund policy deadline time limit?",
            chunks,
            top_k=4,
            min_score=0.18,
        )
        self.assertEqual(hits, [])

    def test_prompt_builder_respects_context_budget_and_grounding_parser(self):
        fake_doc = SimpleNamespace(id=1, title="notes.txt")
        chunks = [
            SimpleNamespace(
                chunk_id=1,
                document_id=1,
                document_title=fake_doc.title,
                section_label="Section 1",
                chunk_index=0,
                content=" ".join(["alpha"] * 60),
                word_count=60,
                score=0.9,
            ),
            SimpleNamespace(
                chunk_id=2,
                document_id=1,
                document_title=fake_doc.title,
                section_label="Section 2",
                chunk_index=1,
                content=" ".join(["beta"] * 60),
                word_count=60,
                score=0.8,
            ),
        ]

        messages, used = build_grounded_messages(
            question="What is alpha?",
            chunks=chunks,
            max_context_words=80,
        )
        self.assertEqual(len(used), 1)
        self.assertIn("alpha", messages[-1]["content"])
        self.assertNotIn("beta", messages[-1]["content"])

        answerable, text = parse_grounding_response("NOT_IN_NOTES: Budget figures are not mentioned.")
        self.assertFalse(answerable)
        self.assertIn("Budget figures are not mentioned.", text)


class EndToEndRAGWorkflowTests(TestCase):
    def setUp(self):
        self.temp_media = tempfile.mkdtemp()
        self.media_override = override_settings(MEDIA_ROOT=self.temp_media)
        self.media_override.enable()
        self.client = Client()

    def tearDown(self):
        self.media_override.disable()
        shutil.rmtree(self.temp_media, ignore_errors=True)

    def test_index_page_renders_conversational_ui(self):
        response = self.client.get(reverse("notes_qa:index"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Ask My Notes")
        self.assertContains(response, "Upload Documents")

    def test_ask_without_documents_returns_helpful_message(self):
        response = self.client.post(
            reverse("notes_qa:ask_question"),
            data=json.dumps({"question": "What is the deadline?"}),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["assistant_message"]["status"], "no_documents")
        self.assertIn("no documents yet", payload["assistant_message"]["content"].lower())

    def test_unsupported_and_empty_file_uploads_are_rejected_cleanly(self):
        bad_file = SimpleUploadedFile("image.png", b"fake-png-bytes", content_type="image/png")
        resp_bad = self.client.post(reverse("notes_qa:upload_document"), {"file": bad_file})
        self.assertEqual(resp_bad.status_code, 400)
        self.assertFalse(resp_bad.json()["ok"])
        self.assertIn("Unsupported file type", resp_bad.json()["error"])

        empty_file = SimpleUploadedFile("empty.txt", b"   \n  ", content_type="text/plain")
        resp_empty = self.client.post(reverse("notes_qa:upload_document"), {"file": empty_file})
        self.assertEqual(resp_empty.status_code, 400)
        self.assertFalse(resp_empty.json()["ok"])

    def test_docx_upload_extracts_and_chunks_correctly(self):
        buf = BytesIO()
        doc = DocxBuilder()
        doc.add_paragraph("Project Phoenix launches on October 15 with three engineering squads.")
        doc.save(buf)
        buf.seek(0)

        docx_file = SimpleUploadedFile(
            "phoenix_plan.docx",
            buf.read(),
            content_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        )
        resp = self.client.post(reverse("notes_qa:upload_document"), {"file": docx_file})
        self.assertEqual(resp.status_code, 201)
        data = resp.json()
        self.assertTrue(data["ok"])
        self.assertEqual(data["document"]["file_type"], "DOCX")
        self.assertEqual(Document.objects.count(), 1)
        self.assertGreaterEqual(DocumentChunk.objects.count(), 1)

    @override_settings(LLM_PROVIDER="openai", LLM_API_KEY="test-key", LLM_MODEL="gpt-4o-mini")
    @patch("notes_qa.services.llm_client.requests.post")
    def test_full_rag_flow_grounded_answer_empty_retrieval_and_unanswerable(self, mock_post):
        notes_content = (
            b"Sprint 4 Release Notes:\n"
            b"The authentication service migrates to OAuth2 tokens on November 12.\n"
            b"Database backups run nightly at 02:00 UTC using encrypted snapshots.\n"
        )
        upload = SimpleUploadedFile("sprint4.txt", notes_content, content_type="text/plain")
        up_resp = self.client.post(reverse("notes_qa:upload_document"), {"file": upload})
        self.assertEqual(up_resp.status_code, 201)
        doc_id = up_resp.json()["document"]["id"]

        # Match should trigger one API call with grounded context
        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.json.return_value = {
            "choices": [
                {
                    "message": {
                        "content": "Database backups run nightly at 02:00 UTC using encrypted snapshots. [Source 1]"
                    }
                }
            ]
        }
        mock_post.return_value = mock_response

        ask_resp = self.client.post(
            reverse("notes_qa:ask_question"),
            data=json.dumps({"question": "When do database backups run?"}),
            content_type="application/json",
        )
        self.assertEqual(ask_resp.status_code, 200)
        ask_data = ask_resp.json()
        self.assertEqual(ask_data["assistant_message"]["status"], "answered")
        self.assertIn("02:00 UTC", ask_data["assistant_message"]["content"])
        self.assertEqual(len(ask_data["assistant_message"]["sources"]), 1)
        self.assertEqual(mock_post.call_count, 1)

        # Check that only retrieved excerpts are sent in the user message
        sent_payload = mock_post.call_args.kwargs["json"]
        self.assertEqual(sent_payload["model"], "gpt-4o-mini")
        self.assertIn("<retrieved_notes>", sent_payload["messages"][-1]["content"])

        # Unrelated query should short-circuit before calling the LLM
        empty_resp = self.client.post(
            reverse("notes_qa:ask_question"),
            data=json.dumps({"question": "What is the recipe for chocolate cake?"}),
            content_type="application/json",
        )
        self.assertEqual(empty_resp.status_code, 200)
        self.assertEqual(empty_resp.json()["assistant_message"]["status"], "empty_retrieval")
        self.assertEqual(mock_post.call_count, 1)

        # Keyword match without the actual answer should trigger the unanswerable flow
        mock_unanswerable = MagicMock()
        mock_unanswerable.status_code = 200
        mock_unanswerable.json.return_value = {
            "choices": [
                {
                    "message": {
                        "content": "NOT_IN_NOTES: The notes mention OAuth2 migration on November 12, but do not state who approved it."
                    }
                }
            ]
        }
        mock_post.return_value = mock_unanswerable

        unans_resp = self.client.post(
            reverse("notes_qa:ask_question"),
            data=json.dumps({"question": "Who approved the OAuth2 migration?"}),
            content_type="application/json",
        )
        self.assertEqual(unans_resp.status_code, 200)
        self.assertEqual(unans_resp.json()["assistant_message"]["status"], "unanswerable")
        self.assertIn("couldn't find enough information", unans_resp.json()["assistant_message"]["content"].lower())

        # Another session shouldn't see the first user's documents
        other_client = Client()
        other_resp = other_client.post(
            reverse("notes_qa:ask_question"),
            data=json.dumps({"question": "When do database backups run?"}),
            content_type="application/json",
        )
        self.assertEqual(other_resp.json()["assistant_message"]["status"], "no_documents")

        clear_resp = self.client.post(reverse("notes_qa:clear_chat"))
        self.assertEqual(clear_resp.status_code, 200)
        self.assertEqual(ChatMessage.objects.filter(conversation__session_key=self.client.session.session_key).count(), 0)

        del_resp = self.client.post(reverse("notes_qa:delete_document", args=[doc_id]))
        self.assertEqual(del_resp.status_code, 200)
        self.assertEqual(Document.objects.count(), 0)

    @override_settings(LLM_PROVIDER="gemini", LLM_API_KEY="secret-gemini-test-key", LLM_MODEL="gemini-3.8-flash")
    @patch("notes_qa.services.llm_client.requests.post")
    def test_gemini_header_auth_error_sanitization_and_http_error(self, mock_post):
        upload = SimpleUploadedFile(
            "handbook.md",
            b"# Vacation Policy\nEmployees receive 20 days of paid time off annually.\n",
            content_type="text/markdown",
        )
        self.client.post(reverse("notes_qa:upload_document"), {"file": upload})

        ok_resp = MagicMock()
        ok_resp.status_code = 200
        ok_resp.json.return_value = {
            "candidates": [{"content": {"parts": [{"text": "Employees receive 20 days of PTO annually. [Source 1]"}]}}]
        }
        mock_post.return_value = ok_resp

        res = self.client.post(
            reverse("notes_qa:ask_question"),
            data=json.dumps({"question": "How many paid time off days do employees receive?"}),
            content_type="application/json",
        )
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json()["assistant_message"]["status"], "answered")
        self.assertIn("20 days", res.json()["assistant_message"]["content"])

        # API key must travel in x-goog-api-key header, never in the URL
        called_url = mock_post.call_args.args[0]
        called_headers = mock_post.call_args.kwargs["headers"]
        self.assertNotIn("secret-gemini-test-key", called_url)
        self.assertNotIn("key=", called_url)
        self.assertEqual(called_headers.get("x-goog-api-key"), "secret-gemini-test-key")

        # Connection exceptions must not leak keys or raw URLs to users
        mock_post.side_effect = requests.ConnectionError(
            "Failed to connect to https://generativelanguage.googleapis.com?key=secret-gemini-test-key"
        )
        res_conn = self.client.post(
            reverse("notes_qa:ask_question"),
            data=json.dumps({"question": "What is the vacation policy?"}),
            content_type="application/json",
        )
        self.assertEqual(res_conn.status_code, 200)
        conn_msg = res_conn.json()["assistant_message"]
        self.assertEqual(conn_msg["status"], "llm_error")
        self.assertNotIn("secret-gemini-test-key", conn_msg["content"])
        self.assertNotIn("generativelanguage.googleapis.com", conn_msg["content"])

        mock_post.side_effect = None
        err_resp = MagicMock()
        err_resp.status_code = 503
        err_resp.text = "Service unavailable"
        mock_post.return_value = err_resp

        res_err = self.client.post(
            reverse("notes_qa:ask_question"),
            data=json.dumps({"question": "What is the vacation policy?"}),
            content_type="application/json",
        )
        self.assertEqual(res_err.status_code, 200)
        self.assertEqual(res_err.json()["assistant_message"]["status"], "llm_error")
        self.assertIn("503", res_err.json()["assistant_message"]["content"])

    @override_settings(LLM_PROVIDER="openai", LLM_API_KEY="test-key", LLM_MODEL="gpt-4o-mini")
    @patch("notes_qa.services.llm_client.requests.post")
    def test_followup_history_includes_prior_user_and_assistant_turns(self, mock_post):
        upload = SimpleUploadedFile(
            "ops.txt",
            b"Nightly database backups run at 02:00 UTC using AES-256 encrypted snapshots.",
            content_type="text/plain",
        )
        self.client.post(reverse("notes_qa:upload_document"), {"file": upload})

        first_resp = MagicMock()
        first_resp.status_code = 200
        first_resp.json.return_value = {
            "choices": [{"message": {"content": "Backups run nightly at 02:00 UTC. [Source 1]"}}]
        }
        second_resp = MagicMock()
        second_resp.status_code = 200
        second_resp.json.return_value = {
            "choices": [{"message": {"content": "Yes, they use AES-256 encrypted snapshots. [Source 1]"}}]
        }
        mock_post.side_effect = [first_resp, second_resp]

        self.client.post(
            reverse("notes_qa:ask_question"),
            data=json.dumps({"question": "When do database backups run?"}),
            content_type="application/json",
        )
        self.client.post(
            reverse("notes_qa:ask_question"),
            data=json.dumps({"question": "Are those backups encrypted?"}),
            content_type="application/json",
        )

        sent_messages = mock_post.call_args.kwargs["json"]["messages"]
        roles_and_contents = [(m["role"], m["content"]) for m in sent_messages]
        self.assertIn(("user", "When do database backups run?"), roles_and_contents)
        self.assertIn(("assistant", "Backups run nightly at 02:00 UTC. [Source 1]"), roles_and_contents)
        self.assertEqual(sent_messages[-1]["role"], "user")
        self.assertIn("Are those backups encrypted?", sent_messages[-1]["content"])

    @override_settings(DEBUG=False)
    def test_static_css_served_when_debug_false(self):
        response = self.client.get("/static/notes_qa/css/styles.css")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, ".app-shell")

    @override_settings(LLM_PROVIDER="local_extractive")
    def test_local_extractive_fallback_works_offline(self):
        upload = SimpleUploadedFile(
            "notes.txt",
            b"The caching layer uses Redis with a 300 second TTL for user sessions.",
            content_type="text/plain",
        )
        self.client.post(reverse("notes_qa:upload_document"), {"file": upload})

        res = self.client.post(
            reverse("notes_qa:ask_question"),
            data=json.dumps({"question": "What does the caching layer use?"}),
            content_type="application/json",
        )
        self.assertEqual(res.status_code, 200)
        data = res.json()["assistant_message"]
        self.assertEqual(data["status"], "answered")
        self.assertIn("Redis", data["content"])
