# Personagraph (RAGbot) Skill API Contract

Reference for the HTTP endpoints wrapped by `skills/personal-doc-rag/scripts/`. Source of truth: `backend/app/main.py` and `backend/app/config.py`.

## Base URL

- Default: `http://localhost:8000`
- Override via `RAGBOT_API_URL` environment variable or `--base-url` flag.
- v1 is HTTP-only against the running FastAPI service (do not bypass the API with direct SQLite access; the backend defaults to PostgreSQL when `DATABASE_URL` is unset and `data_dir` is `None`).

## Optional HMAC Proxy Authentication

When the backend has `AUTH_PROXY_SECRET` configured, every `/api/*` endpoint except `/api/health` requires:

| Header | Computation |
| :--- | :--- |
| `x-personagraph-owner` | `sha256("personagraph-owner:v1:" + RAGBOT_OWNER).hexdigest()` |
| `x-personagraph-owner-timestamp` | Unix timestamp in integer seconds (valid within 300s clock skew) |
| `x-personagraph-owner-signature` | `hmac_sha256(AUTH_PROXY_SECRET, f"{owner}:{timestamp}").hexdigest()` |

When `AUTH_PROXY_SECRET` is unset, the backend defaults to `LOCAL_DEVELOPMENT_OWNER` and headers are omitted.

## Endpoints

| Script Command | Method & Path | Query / Body |
| :--- | :--- | :--- |
| `ragbot_list.py health` | `GET /api/health` | None |
| `ragbot_list.py documents` | `GET /api/documents` | None |
| `ragbot_list.py collections` | `GET /api/collections` | None |
| `ragbot_list.py people` | `GET /api/people` | Optional query: `collection_id`, repeatable `document_id` |
| `ragbot_list.py models` | `GET /api/models` | None |
| `ragbot_list.py graph` | `GET /api/graph` | Optional query: `person`, `collection_id`, `document_id` |
| `ragbot_query.py <message>` | `POST /api/chat` | JSON: `message` (2–2000 chars), `top_k` (1–8, default 4), `stream: false`, optional `person`, `collection_id`, `document_ids`, `model`, `provider`, `session_id`, `client_message_id` |
| `ragbot_ingest.py file <path>` | `POST /api/documents` | `multipart/form-data` field `file` (`.pdf`, `.docx`, `.txt`, `.md`, `.csv`, `.xlsx`, `.html`, `.htm`, max 10 MB) |
| `ragbot_ingest.py url <url>` | `POST /api/documents/url` | JSON: `{"url": "https://..."}` (3–2048 chars) |
| `ragbot_dossier.py timeline <name>` | `GET /api/people/{name}/timeline` | Optional query: `collection_id`, `document_id` |
| `ragbot_dossier.py dossier <name>` | `POST /api/people/{name}/dossier` | Optional JSON: `collection_id`, `document_id`, `document_ids` |

`{name}` in `/api/people/{name}/...` is URL-encoded with `urllib.parse.quote(name, safe="")`.
