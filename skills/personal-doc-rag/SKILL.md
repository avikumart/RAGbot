---
name: personal-doc-rag
description: Query, ingest, and analyze personal documents, notes, resumes, research papers, internal specs, entity timelines, and executive dossiers using a running Personagraph (RAGbot) backend with strict bracketed citations ([1], [2]). Use when the user asks about personal/private document archives, employment history, project notes, people mentioned in uploaded files, or wants to ingest local files or web pages into RAGbot.
---

# Personal Document RAG (Personagraph / RAGbot)

Query and manage the user's Personagraph (RAGbot) knowledge base via zero-dependency Python 3 bridge scripts located in `scripts/` alongside this `SKILL.md` file.

See [references/api-contract.md](references/api-contract.md) for full HTTP endpoint schemas, auth header details, and parameter bounds.

## Prerequisites & Environment

- **Running backend:** Personagraph FastAPI API reachable at `RAGBOT_API_URL` (default: `http://localhost:8000`).
- **Python 3:** Scripts use only the Python standard library — no `pip install` required.
- **Optional HMAC auth:** When the backend sets `AUTH_PROXY_SECRET`, also export `AUTH_PROXY_SECRET` and `RAGBOT_OWNER` so the bridge scripts sign requests with `x-personagraph-owner`, `x-personagraph-owner-timestamp`, and `x-personagraph-owner-signature`. In local dev without `AUTH_PROXY_SECRET`, no auth env vars are needed.

Always resolve script paths relative to this skill directory (for example, `skills/personal-doc-rag/scripts/` inside the RAGbot repo, or the installed skill path in your agent config).

## Workflow

### 1. Health check before querying

Verify backend readiness before issuing retrieval or ingestion commands:

```bash
python3 skills/personal-doc-rag/scripts/ragbot_list.py health
```

If the backend is unreachable, report the connection error and ask the user to start Personagraph (or set `RAGBOT_API_URL`). Do not fabricate answers from memory.

### 2. Discover scope before filtering

List available documents, collections, people, or models instead of guessing IDs or names:

```bash
python3 skills/personal-doc-rag/scripts/ragbot_list.py documents
python3 skills/personal-doc-rag/scripts/ragbot_list.py collections
python3 skills/personal-doc-rag/scripts/ragbot_list.py people
python3 skills/personal-doc-rag/scripts/ragbot_list.py models
python3 skills/personal-doc-rag/scripts/ragbot_list.py graph --person "Alice Chen"
```

Add `--json` when you need structured output for programmatic filtering.

### 3. Query documents with citations

`ragbot_query.py` calls `POST /api/chat` with `stream: false` and prints bracketed citations with source metadata:

```bash
# Basic query across the entire library
python3 skills/personal-doc-rag/scripts/ragbot_query.py "What is Alice's role on the platform team?"

# Scoped query with explicit provider/model and top-k (1..8)
python3 skills/personal-doc-rag/scripts/ragbot_query.py \
  "Summarize the Q4 migration milestones" \
  --person "Alice Chen" \
  --collection "<collection_id>" \
  --provider openai \
  --model gpt-4o-mini \
  --top-k 6

# Scope to specific documents (repeatable) and emit JSON
python3 skills/personal-doc-rag/scripts/ragbot_query.py \
  "Compare the two architecture proposals" \
  --document-id "<doc_id_1>" \
  --document-id "<doc_id_2>" \
  --json
```

Constraints:
- `message`: 2–2,000 characters.
- `top_k`: integer `1..8` (default `4`).

### 4. Generate dossiers and timelines

Note that **dossier is `POST`** and **timeline is `GET`**:

```bash
# Chronological milestone timeline (GET /api/people/{name}/timeline)
python3 skills/personal-doc-rag/scripts/ragbot_dossier.py timeline "Alice Chen"
python3 skills/personal-doc-rag/scripts/ragbot_dossier.py timeline "Alice Chen" --collection "<collection_id>"

# Grounded executive briefing dossier (POST /api/people/{name}/dossier)
python3 skills/personal-doc-rag/scripts/ragbot_dossier.py dossier "Alice Chen"
python3 skills/personal-doc-rag/scripts/ragbot_dossier.py dossier "Alice Chen" --document-id "<doc_id>" --json
```

### 5. Ingest new documents or web pages

**Safety check:** Before uploading local files that may contain sensitive data (credentials, `.env`, private keys, tax/medical records, or files outside the user's explicit request), ask the user for confirmation.

Supported file formats (max 10 MB): `.pdf`, `.docx`, `.txt`, `.md`, `.csv`, `.xlsx`, `.html`, `.htm`.

```bash
# Upload a local file (POST /api/documents)
python3 skills/personal-doc-rag/scripts/ragbot_ingest.py file ./path/to/spec.pdf

# Ingest a web page or supported remote document URL (POST /api/documents/url)
python3 skills/personal-doc-rag/scripts/ragbot_ingest.py url "https://example.com/article"
```

### Direct `curl` fallbacks (local dev without `AUTH_PROXY_SECRET`)

```bash
curl -sS http://localhost:8000/api/health
curl -sS -X POST http://localhost:8000/api/chat \
  -H "Content-Type: application/json" \
  -d '{"message":"Summarize recent architecture notes","top_k":4,"stream":false}'
curl -sS -X POST http://localhost:8000/api/people/Alice%20Chen/dossier \
  -H "Content-Type: application/json" \
  -d '{}'
```

## Grounding & Citation Rules

- Preserve bracketed citation markers (`[1]`, `[2]`) from the backend response in your final answer.
- Include source provenance (filename and page number when present) for key claims.
- If no supporting excerpts are returned or evidence is insufficient, state that clearly instead of guessing or filling gaps with unverified facts.
- Never claim a claim came from the user's documents unless it maps to a returned source excerpt.

## Error Handling

| Condition | Meaning & Action |
| :--- | :--- |
| Connection refused / timeout | Backend is unreachable at `RAGBOT_API_URL`. Report it and ask the user to start the API or check `RAGBOT_API_URL`. |
| `HTTP 401` | Backend requires HMAC proxy auth. Export matching `AUTH_PROXY_SECRET` and `RAGBOT_OWNER`, and verify clock skew is within 300 seconds. |
| `HTTP 404` | Scoped `collection_id` or `document_id` does not exist for this owner. Re-run `ragbot_list.py` to discover valid IDs. |
| `HTTP 409` | Document library is empty (`"Upload a document before asking a question."`). Ask the user what to ingest with `ragbot_ingest.py`. |
| `HTTP 413` | File exceeds the 10 MB upload limit. |
| `HTTP 422` | Invalid request parameter (e.g., `top_k` outside `1..8`, message length) or unsupported file format. |
