# Ask My Notes

A full-stack Django web app where you can upload your own documents (`.txt`, `.md`, `.pdf`, `.docx`) into a private knowledge base and ask questions about them in plain English.

## How it works

1. **Upload & Extract**: Uploaded files are validated and parsed into text sections (page by page for PDFs, paragraphs/tables for DOCX, plain text for TXT/MD).
2. **Chunking**: Each document is split into overlapping word windows so context isn't lost across boundaries.
3. **Retrieval**: Questions are matched against your stored chunks using a TF-IDF cosine + Okapi BM25 hybrid scorer, picking only the top relevant excerpts.
4. **Grounded LLM Answer**: Only those retrieved chunks are sent to the configured LLM API over REST/JSON, with system instructions to stick strictly to the provided notes and cite sources.
5. **Edge-case handling**: Unsupported or empty files, empty retrieval results, API errors, and unanswerable questions (`NOT_IN_NOTES`) all return clear messages instead of guessing or failing.

## Running locally

```powershell
# 1. Create your local config from the example
copy .env.example .env

# 2. Edit .env and set your LLM_PROVIDER and LLM_API_KEY
#    (or set LLM_PROVIDER=local_extractive to test offline without a key)

# 3. Run migrations and tests
.\venv\Scripts\python.exe manage.py migrate
.\venv\Scripts\python.exe manage.py test

# 4. Start the development server
.\venv\Scripts\python.exe manage.py runserver
```

Open `http://127.0.0.1:8000/` in your browser.

## Deploying on Vercel

This repo includes [vercel.json](vercel.json) and Vercel-ready settings (`WhiteNoise`, `app` in `ask_my_notes/wsgi.py`, `/tmp` media fallback, and `DATABASE_URL` support):

1. Push this repo to GitHub and import it on [vercel.com](https://vercel.com).
2. Add these **Environment Variables** in your Vercel project settings:
   - `DJANGO_SECRET_KEY` = *(any long random string)*
   - `DJANGO_DEBUG` = `False`
   - `LLM_PROVIDER` = `local_extractive` *(or `gemini` / `openai` with `LLM_API_KEY`)*
   - `DATABASE_URL` = *(recommended: free PostgreSQL URL from Neon/Supabase so uploaded chunks & sessions persist across serverless instances; without it, Vercel uses ephemeral `/tmp/db.sqlite3`)*
3. Click **Deploy**.

## Project structure

- `ask_my_notes/` — Django settings, URL routing, and Vercel-ready WSGI entrypoint (`app`)
- `notes_qa/models.py` — Session-scoped `Document`, `DocumentChunk`, `Conversation`, and `ChatMessage` models
- `notes_qa/services/` — Modular RAG pipeline (`extractor.py`, `chunker.py`, `retriever.py`, `prompt_builder.py`, `llm_client.py`, `rag_pipeline.py`)
- `notes_qa/views.py` & `notes_qa/templates/` — Conversational Q&A UI and JSON endpoints
- `notes_qa/tests.py` — Unit and end-to-end integration tests
