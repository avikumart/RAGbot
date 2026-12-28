# MCP Server & Agent Skill Integration Guide

Personagraph (RAGbot) exposes its hybrid retrieval engine (BM25 + Qdrant dense vectors + Reciprocal Rank Fusion + reranking + GraphRAG), entity dossiers, chronological timelines, and document ingestion pipeline over the **Model Context Protocol (MCP)**—and pairs with the portable **`personal-doc-rag` Agent Skill (`SKILL.md`)** delivered in [PR #81](https://github.com/avikumart/RAGbot/pull/81) (Part of [#80](https://github.com/avikumart/RAGbot/issues/80)).

This guide covers:
- How the MCP server connects to Personagraph and signs authenticated requests
- Complete MCP tool reference and example payloads
- Copy-paste setup configurations for major coding agents and IDEs
- Verification with MCP Inspector and troubleshooting tips

---

## 1. Architecture Overview

Both integrations target the running Personagraph HTTP API rather than opening SQLite or Qdrant directly. This keeps vector search, GraphRAG expansion, PostgreSQL authority, and owner scoping identical across the web UI and every agent client.

```mermaid
flowchart TB
    subgraph Agents["Coding Agents & AI Clients"]
        AGY["Google Antigravity"]
        CC["Claude Code / Claude Desktop"]
        CUR["Cursor / Windsurf"]
        ZED["Zed / VS Code / Cline"]
        CDX["OpenAI Codex CLI"]
    end

    subgraph Bridges["Open Agent Standards"]
        MCP["MCP Server (backend/app/mcp)<br/>FastMCP · STDIO / Streamable HTTP / SSE"]
        SKILL["Agent Skill (skills/personal-doc-rag)<br/>SKILL.md + zero-dep Python CLI (PR #81)"]
    end

    subgraph API["Personagraph Backend"]
        PROXY["Web Proxy (:3000/api/*)<br/>Docker Compose default"]
        FASTAPI["FastAPI (:8000/api/*)<br/>Standalone / internal network"]
    end

    subgraph Core["Authoritative & Derived Stores"]
        PG["PostgreSQL / SQLite"]
        QD["Qdrant Vectors"]
        LLM["Configured LLM Providers"]
    end

    AGY --> MCP
    CC --> MCP
    CUR --> MCP
    ZED --> MCP
    CDX --> MCP
    AGY -.-> SKILL
    CC -.-> SKILL
    CDX -.-> SKILL

    MCP -->|"HTTP JSON + optional HMAC"| PROXY
    MCP -->|"HTTP JSON + optional HMAC"| FASTAPI
    SKILL -->|"HTTP JSON + optional HMAC"| PROXY
    SKILL -->|"HTTP JSON + optional HMAC"| FASTAPI
    PROXY --> FASTAPI
    FASTAPI --> PG
    FASTAPI --> QD
    FASTAPI --> LLM
```

> [!IMPORTANT]
> **Use the right `RAGBOT_API_URL` for your runtime:**
> - **Docker Compose (default):** `http://localhost:3000` — the `web` container publishes port `3000` and proxies every `/api/*` route to the internal `api` container. Port `8000` is intentionally isolated inside the Docker network (`expose`, not `ports`).
> - **Standalone FastAPI (Uvicorn):** `http://localhost:8000` — when running `uvicorn app.main:app --port 8000` locally or after publishing port `8000` in Compose.

---

## 2. Prerequisites & Configuration

### Start Personagraph

With Docker Compose:

```bash
cp .env.example .env
docker compose up --build
curl -s http://localhost:3000/api/health
```

With standalone FastAPI:

```bash
cd backend
pip install -r requirements.txt
uvicorn app.main:app --host 127.0.0.1 --port 8000
curl -s http://localhost:8000/api/health
```

### Environment Variables

The MCP HTTP client (`backend/app/mcp/client.py`) uses only the Python 3 standard library and reads the following environment variables:

| Variable | Default | Required | Purpose |
| :--- | :--- | :--- | :--- |
| `RAGBOT_API_URL` | `http://localhost:8000` | Recommended | Base URL of the Personagraph API. Set to `http://localhost:3000` when using default Docker Compose. |
| `AUTH_PROXY_SECRET` | `""` (unset) | Only if backend enforces HMAC | Shared HMAC-SHA256 secret matching the backend's `AUTH_PROXY_SECRET`. |
| `RAGBOT_OWNER` | `""` (unset) | When `AUTH_PROXY_SECRET` is set | User identity string hashed into `x-personagraph-owner`. Must match the backend owner scope. |
| `RAGBOT_TIMEOUT` | `60` | No | Positive HTTP request timeout in seconds (increase for large PDFs or slow local models). |

### Optional HMAC Proxy Authentication

When the FastAPI backend has `AUTH_PROXY_SECRET` configured, every `/api/*` request except `GET /api/health` requires signed headers matching `request_owner()` in `backend/app/main.py`:

| Header | Computation |
| :--- | :--- |
| `x-personagraph-owner` | `sha256("personagraph-owner:v1:" + RAGBOT_OWNER).hexdigest()` |
| `x-personagraph-owner-timestamp` | Integer Unix timestamp in seconds (300 s clock-skew window) |
| `x-personagraph-owner-signature` | `hmac_sha256(AUTH_PROXY_SECRET, f"{owner}:{timestamp}").hexdigest()` |

- **Calling `http://localhost:8000` directly with `AUTH_PROXY_SECRET` set:** set **both** `AUTH_PROXY_SECRET` and `RAGBOT_OWNER` in the MCP server's `env` block.
- **Calling `http://localhost:3000` (Docker Compose web proxy):** the Next.js/Vinext proxy signs requests server-side using `oai-authenticated-user-id`, `oai-authenticated-user-email`, or `LOCAL_DEVELOPMENT_OWNER`. For local Docker Compose without an external identity proxy, omit `AUTH_PROXY_SECRET` in the MCP server config.

> [!CAUTION]
> Never commit `AUTH_PROXY_SECRET` or LLM API keys into project-level config files (`.mcp.json`, `.cursor/mcp.json`, `.vscode/mcp.json`). Keep secrets in user-scoped configs or environment variables.

---

## 3. Installing & Running the MCP Server

The MCP package lives in `backend/app/mcp/`:

| File | Role |
| :--- | :--- |
| `backend/app/mcp/client.py` | Zero-dependency stdlib HTTP + optional HMAC client with input validation and remediation hints |
| `backend/app/mcp/server.py` | `FastMCP("personagraph")` server registering all 11 tools and grounding instructions |
| `backend/app/mcp/__main__.py` | CLI entrypoint supporting `stdio` (default), `streamable-http`, and `sse` transports |
| `backend/requirements-mcp.txt` | Optional dependency pin (`mcp>=1.2.0,<2.0.0`) so the core FastAPI image stays lean |

### Option A: Zero-install with `uv` (recommended for coding agents)

Because `backend/app/mcp/client.py` uses only the Python standard library, you do **not** need to install `backend/requirements.txt` (FastEmbed, Qdrant, SQLAlchemy, psycopg) to run the MCP server:

```bash
RAGBOT_API_URL=http://localhost:3000 \
  uv run --directory /path/to/RAGbot/backend \
  --python 3.12 \
  --with "mcp>=1.2.0,<2.0.0" \
  python -m app.mcp
```

### Option B: Dedicated Python virtualenv with `pip`

```bash
cd /path/to/RAGbot/backend
python3.12 -m venv .venv-mcp
.venv-mcp/bin/pip install -r requirements-mcp.txt
RAGBOT_API_URL=http://localhost:3000 .venv-mcp/bin/python -m app.mcp
```

### Option C: Existing backend virtualenv

```bash
cd /path/to/RAGbot/backend
pip install -r requirements-mcp.txt
RAGBOT_API_URL=http://localhost:3000 python -m app.mcp
```

### CLI Options & Transports

```text
python -m app.mcp [options]

  --base-url URL                         Personagraph API base URL (overrides $RAGBOT_API_URL)
  --timeout SECONDS                      HTTP timeout in seconds (overrides $RAGBOT_TIMEOUT)
  --transport {stdio,sse,streamable-http}  MCP transport protocol (default: stdio)
  --host HOST                            Bind host for HTTP/SSE transports (default: 127.0.0.1)
  --port PORT                            Bind port for HTTP/SSE transports (default: 8001)
  --log-level {DEBUG,INFO,WARNING,ERROR,CRITICAL}
                                         Log level written to stderr (default: WARNING)
```

> [!NOTE]
> In `stdio` mode, all logging is routed strictly to `stderr` so `stdout` carries only valid JSON-RPC 2.0 messages. The default `--port 8001` avoids colliding with FastAPI on port `8000`.

For remote or shared HTTP clients, launch Streamable HTTP mode (default endpoint path `/mcp`):

```bash
RAGBOT_API_URL=http://localhost:3000 \
  uv run --directory /path/to/RAGbot/backend \
  --python 3.12 \
  --with "mcp>=1.2.0,<2.0.0" \
  python -m app.mcp --transport streamable-http --host 127.0.0.1 --port 8001
```

---

## 4. MCP Tool Reference

The server registers **11 tools** under server name `personagraph` and attaches instructions guiding agents to discover scopes first, preserve `[1]`/`[2]` citations, refuse fabrication on empty results, and confirm before ingesting sensitive local files.

| Tool | HTTP Mapping | Description |
| :--- | :--- | :--- |
| `health_check()` | `GET /api/health` | Unauthenticated readiness check for API, database, embeddings, and Qdrant. |
| `query_documents(...)` | `POST /api/chat` (`stream: false`) | Grounded hybrid retrieval + synthesis with bracketed citations and source provenance. |
| `list_documents()` | `GET /api/documents` | Lists ingested documents, indexing status, and detected people. |
| `list_collections()` | `GET /api/collections` | Lists document collections for project-level query scoping. |
| `list_people(...)` | `GET /api/people` | Lists extracted people/entities (optionally filtered by collection or documents). |
| `list_available_models()` | `GET /api/models` | Lists configured cloud and auto-discovered local LLM models (Ollama/vLLM). |
| `get_entity_graph(...)` | `GET /api/graph` | Returns entity relationship graph nodes and edges. |
| `get_person_timeline(...)` | `GET /api/people/{name}/timeline` | Returns chronological milestones for a person. |
| `get_person_dossier(...)` | `POST /api/people/{name}/dossier` | Generates a structured executive dossier for a person. |
| `ingest_document(file_path)` | `POST /api/documents` | Uploads a local file (`multipart/form-data`, max 10 MB). |
| `ingest_url(url)` | `POST /api/documents/url` | Fetches, extracts, and indexes a web page or remote document URL. |

### Detailed Signatures & Constraints

#### `query_documents`
```python
query_documents(
    message: str,                          # Required, 2..2000 chars
    person: str | None = None,             # Optional person name to scope/boost
    collection_id: str | None = None,      # From list_collections()
    document_ids: list[str] | None = None, # From list_documents()
    model: str | None = None,              # From list_available_models()
    provider: str | None = None,           # cerebras | openai | ollama | gemini | anthropic | groq
    top_k: int = 4,                        # Integer 1..8
    session_id: str | None = None,         # Optional existing conversation ID
    client_message_id: str | None = None,  # Optional idempotency key (8..128 chars)
) -> dict
```
To reduce agent context usage, `user_message` and `assistant_message` duplicates are omitted from the returned dictionary while retaining `answer`, `sources`, `people`, `mode`, `retrieval_mode`, `session_id`, `topic`, and `graph_context`.

#### `get_person_dossier` (uses `POST`)
```python
get_person_dossier(
    person_name: str,                      # URL-encoded with quote(name, safe="")
    collection_id: str | None = None,
    document_ids: list[str] | None = None,
) -> dict
```

#### `get_person_timeline` (uses `GET`)
```python
get_person_timeline(
    person_name: str,                      # URL-encoded with quote(name, safe="")
    collection_id: str | None = None,
    document_id: str | None = None,
) -> list[dict]
```

#### `list_people` & `get_entity_graph`
```python
list_people(
    collection_id: str | None = None,
    document_ids: list[str] | None = None, # Sent as repeatable ?document_id=...
) -> list[dict]

get_entity_graph(
    person: str | None = None,
    collection_id: str | None = None,
    document_id: str | None = None,
) -> dict
```

#### `ingest_document` & `ingest_url`
```python
ingest_document(file_path: str) -> dict    # PDF, DOCX, TXT, MD, CSV, XLSX, HTML; 1 B..10 MB
ingest_url(url: str) -> dict               # Absolute http:// or https:// URL; 3..2048 chars
```

### Recommended Agent Workflow

1. **Readiness check:** Call `health_check()` if connection or index status is unknown.
2. **Discovery first:** Call `list_collections()`, `list_documents()`, `list_people()`, or `list_available_models()` before passing scoped IDs or model names—never guess IDs.
3. **Retrieve & cite:** Call `query_documents(...)` and preserve bracketed markers (`[1]`, `[2]`) along with each source's `filename` and `page`. If `sources` is empty or insufficient, state that explicitly instead of inventing facts.
4. **Confirm sensitive uploads:** Before calling `ingest_document()` on private local files, confirm the path with the user.

---

## 5. Installation Guides for Coding Agents

Replace `/ABS/PATH/TO/RAGbot` with the absolute path to your local clone of this repository, and adjust `RAGBOT_API_URL` if you run standalone FastAPI (`http://localhost:8000`) instead of Docker Compose (`http://localhost:3000`).

> [!TIP]
> If you prefer not to use `uv`, substitute `"command": "/ABS/PATH/TO/RAGbot/backend/.venv-mcp/bin/python"` and `"args": ["-m", "app.mcp"]` (with `"cwd"` set to `"/ABS/PATH/TO/RAGbot/backend"` or `"PYTHONPATH": "/ABS/PATH/TO/RAGbot/backend"` in `"env"`).

### 5.1 Google Antigravity

Add the MCP server in your Antigravity MCP configuration (`~/.gemini/antigravity/mcp_config.json` or via **MCP Servers → Manage MCP Servers → View raw config**):

```json
{
  "mcpServers": {
    "personagraph": {
      "command": "uv",
      "args": [
        "run",
        "--directory",
        "/ABS/PATH/TO/RAGbot/backend",
        "--python",
        "3.12",
        "--with",
        "mcp>=1.2.0,<2.0.0",
        "python",
        "-m",
        "app.mcp"
      ],
      "env": {
        "RAGBOT_API_URL": "http://localhost:3000"
      }
    }
  }
}
```

If you also want the standalone `personal-doc-rag` Agent Skill (from [PR #81](https://github.com/avikumart/RAGbot/pull/81)), copy it into your Antigravity skills directory once PR #81 is merged or checked out:

```bash
mkdir -p ~/.gemini/antigravity/skills
cp -R /ABS/PATH/TO/RAGbot/skills/personal-doc-rag ~/.gemini/antigravity/skills/
```

---

### 5.2 Anthropic Claude Code

**Quick CLI registration (user scope):**

```bash
claude mcp add personagraph \
  -e RAGBOT_API_URL=http://localhost:3000 \
  -- uv run --directory /ABS/PATH/TO/RAGbot/backend \
  --python 3.12 --with "mcp>=1.2.0,<2.0.0" python -m app.mcp
```

Verify registration with:

```bash
claude mcp list
```

**Or configure manually** in project-level `.mcp.json` (do not commit secrets) or `~/.claude.json`:

```json
{
  "mcpServers": {
    "personagraph": {
      "command": "uv",
      "args": [
        "run",
        "--directory",
        "/ABS/PATH/TO/RAGbot/backend",
        "--python",
        "3.12",
        "--with",
        "mcp>=1.2.0,<2.0.0",
        "python",
        "-m",
        "app.mcp"
      ],
      "env": {
        "RAGBOT_API_URL": "http://localhost:3000"
      }
    }
  }
}
```

**Optional Agent Skill (`SKILL.md` from PR #81):**

```bash
mkdir -p ~/.claude/skills
cp -R /ABS/PATH/TO/RAGbot/skills/personal-doc-rag ~/.claude/skills/
```

---

### 5.3 Claude Desktop

Edit the Claude Desktop configuration file:
- **macOS:** `~/Library/Application Support/Claude/claude_desktop_config.json`
- **Windows:** `%APPDATA%\Claude\claude_desktop_config.json`
- **Linux:** `~/.config/Claude/claude_desktop_config.json`

```json
{
  "mcpServers": {
    "personagraph": {
      "command": "uv",
      "args": [
        "run",
        "--directory",
        "/ABS/PATH/TO/RAGbot/backend",
        "--python",
        "3.12",
        "--with",
        "mcp>=1.2.0,<2.0.0",
        "python",
        "-m",
        "app.mcp"
      ],
      "env": {
        "RAGBOT_API_URL": "http://localhost:3000"
      }
    }
  }
}
```

> [!NOTE]
> Desktop GUI apps sometimes launch without `~/.local/bin` on `PATH`. If `uv` is not found, pass its full path (find it with `which uv`, commonly `/opt/homebrew/bin/uv` or `/Users/<you>/.local/bin/uv`). Restart Claude Desktop after saving.

---

### 5.4 Cursor

Add to global `~/.cursor/mcp.json` or project-level `.cursor/mcp.json`:

```json
{
  "mcpServers": {
    "personagraph": {
      "command": "uv",
      "args": [
        "run",
        "--directory",
        "/ABS/PATH/TO/RAGbot/backend",
        "--python",
        "3.12",
        "--with",
        "mcp>=1.2.0,<2.0.0",
        "python",
        "-m",
        "app.mcp"
      ],
      "env": {
        "RAGBOT_API_URL": "http://localhost:3000"
      }
    }
  }
}
```

Open **Cursor Settings → Tools & MCP** to confirm `personagraph` shows a green indicator with 11 tools enabled.

---

### 5.5 Windsurf

Edit `~/.codeium/windsurf/mcp_config.json` (or open **Cascade → MCP Servers → View raw config**):

```json
{
  "mcpServers": {
    "personagraph": {
      "command": "uv",
      "args": [
        "run",
        "--directory",
        "/ABS/PATH/TO/RAGbot/backend",
        "--python",
        "3.12",
        "--with",
        "mcp>=1.2.0,<2.0.0",
        "python",
        "-m",
        "app.mcp"
      ],
      "env": {
        "RAGBOT_API_URL": "http://localhost:3000"
      }
    }
  }
}
```

Click **Refresh** in the MCP pane to load the 11 Personagraph tools.

---

### 5.6 Zed

Add a `context_servers` entry to `~/.config/zed/settings.json`:

```json
{
  "context_servers": {
    "personagraph": {
      "command": {
        "path": "uv",
        "args": [
          "run",
          "--directory",
          "/ABS/PATH/TO/RAGbot/backend",
          "--python",
          "3.12",
          "--with",
          "mcp>=1.2.0,<2.0.0",
          "python",
          "-m",
          "app.mcp"
        ],
        "env": {
          "RAGBOT_API_URL": "http://localhost:3000"
        }
      },
      "settings": {}
    }
  }
}
```

---

### 5.7 OpenAI Codex CLI

**Quick CLI registration:**

```bash
codex mcp add personagraph \
  --env RAGBOT_API_URL=http://localhost:3000 \
  -- uv run --directory /ABS/PATH/TO/RAGbot/backend \
  --python 3.12 --with "mcp>=1.2.0,<2.0.0" python -m app.mcp
```

**Or edit `~/.codex/config.toml` directly:**

```toml
[mcp_servers.personagraph]
command = "uv"
args = [
  "run",
  "--directory",
  "/ABS/PATH/TO/RAGbot/backend",
  "--python",
  "3.12",
  "--with",
  "mcp>=1.2.0,<2.0.0",
  "python",
  "-m",
  "app.mcp",
]

[mcp_servers.personagraph.env]
RAGBOT_API_URL = "http://localhost:3000"
```

**Optional Agent Skill (`SKILL.md` from PR #81):**

```bash
mkdir -p ~/.codex/skills
cp -R /ABS/PATH/TO/RAGbot/skills/personal-doc-rag ~/.codex/skills/
```

For repository-scoped usage inside RAGbot itself, `.codex/skills/personal-doc-rag/` matches the existing `.codex/skills/*/SKILL.md` convention.

---

### 5.8 VS Code (GitHub Copilot Agent Mode)

Add `.vscode/mcp.json` in your workspace (or use **Command Palette → MCP: Add Server**):

```json
{
  "servers": {
    "personagraph": {
      "type": "stdio",
      "command": "uv",
      "args": [
        "run",
        "--directory",
        "/ABS/PATH/TO/RAGbot/backend",
        "--python",
        "3.12",
        "--with",
        "mcp>=1.2.0,<2.0.0",
        "python",
        "-m",
        "app.mcp"
      ],
      "env": {
        "RAGBOT_API_URL": "http://localhost:3000"
      }
    }
  }
}
```

If using a standalone backend with HMAC auth, prefer VS Code `inputs` prompts (`${input:auth_proxy_secret}`) instead of hardcoding secrets in `.vscode/mcp.json`.

---

### 5.9 Cline / Roo Code

Open the extension's **MCP Servers → Configure MCP Servers** view (`cline_mcp_settings.json` / `mcp_settings.json`) and add:

```json
{
  "mcpServers": {
    "personagraph": {
      "command": "uv",
      "args": [
        "run",
        "--directory",
        "/ABS/PATH/TO/RAGbot/backend",
        "--python",
        "3.12",
        "--with",
        "mcp>=1.2.0,<2.0.0",
        "python",
        "-m",
        "app.mcp"
      ],
      "env": {
        "RAGBOT_API_URL": "http://localhost:3000"
      },
      "disabled": false
    }
  }
}
```

---

### 5.10 Connecting via Streamable HTTP (Alternative)

For clients that prefer connecting to an already-running HTTP MCP server instead of spawning a subprocess:

```json
{
  "mcpServers": {
    "personagraph": {
      "url": "http://127.0.0.1:8001/mcp"
    }
  }
}
```

*(VS Code uses `"type": "http"` alongside `"url"`; Codex uses `url = "http://127.0.0.1:8001/mcp"` in `[mcp_servers.personagraph]`.)*

---

## 6. Agent Skill vs. MCP Server

| Aspect | Agent Skill (`skills/personal-doc-rag`, PR #81) | MCP Server (`backend/app/mcp`) |
| :--- | :--- | :--- |
| Dependencies | Zero (Python 3 stdlib only) | `mcp>=1.2.0,<2.0.0` (stdlib HTTP client) |
| Protocol | CLI scripts invoked via shell (`SKILL.md`) | JSON-RPC 2.0 (`stdio`, `streamable-http`, `sse`) |
| Best for | Agents with shell access & strict token budgets | IDE/desktop clients without shell access or preferring typed tool schemas |
| Auth & API contract | Identical HTTP + HMAC-SHA256 signing | Identical HTTP + HMAC-SHA256 signing |

Both can be installed side by side against the same running Personagraph instance.

---

## 7. Verification & Troubleshooting

### Interactive inspection with MCP Inspector

```bash
RAGBOT_API_URL=http://localhost:3000 \
  npx @modelcontextprotocol/inspector \
  uv run --directory /ABS/PATH/TO/RAGbot/backend \
  --python 3.12 --with "mcp>=1.2.0,<2.0.0" python -m app.mcp
```

### Run the automated contract tests

```bash
cd backend
uv run --python 3.12 --with-requirements requirements-dev.txt \
  --with-requirements requirements-mcp.txt \
  python -m pytest -q tests/test_mcp_server.py
```

Without `mcp` installed, the HTTP client, validation, and HMAC compatibility tests still run; only the `FastMCP` integration tests are skipped cleanly via `pytest.importorskip("mcp")`.

### Common Errors & Remediation

| Symptom / Status | Cause | Fix |
| :--- | :--- | :--- |
| `Unable to reach Personagraph backend at http://localhost:8000` | Docker Compose isolates port `8000` inside the Docker network, or backend is stopped. | Set `RAGBOT_API_URL=http://localhost:3000` for default Docker Compose, or verify `docker compose ps`. |
| `AUTH_PROXY_SECRET is set, but RAGBOT_OWNER is missing.` | `AUTH_PROXY_SECRET` was provided without an owner identity. | Add `RAGBOT_OWNER` matching the target user identity. |
| `HTTP 401` | Mismatched `AUTH_PROXY_SECRET`, wrong `RAGBOT_OWNER`, or system clock skew > 300 s. | Confirm secret/owner match the backend and sync system time (NTP). |
| `HTTP 404` | Invalid `collection_id`, `document_id`, or `person_name` scope. | Call `list_collections`, `list_documents`, or `list_people` first. |
| `HTTP 409` | Empty document library. | Ingest a file or URL with `ingest_document` or `ingest_url` before querying. |
| `HTTP 413` | File exceeds 10 MB upload limit. | Split or compress the document below 10 MB. |
| `HTTP 422` | Invalid parameter bounds or unsupported file extension. | Verify `message` is 2–2000 chars, `top_k` is 1–8, and format is PDF/DOCX/TXT/MD/CSV/XLSX/HTML. |
| `ImportError: The official Python 'mcp' package is required...` | Running `python -m app.mcp` without `mcp` installed. | Use `uv run --with "mcp>=1.2.0,<2.0.0"` or `pip install -r backend/requirements-mcp.txt`. |
| `spawn uv ENOENT` in GUI client | Desktop app `PATH` excludes `~/.local/bin` or Homebrew. | Replace `"command": "uv"` with the absolute path from `which uv`. |
| JSON parse error in `stdio` transport | Extra output written to `stdout`. | Keep `--log-level WARNING` (logs go to `stderr`); avoid print statements inside wrapper scripts. |

---

## 8. Privacy & Security Notes

- **Local-first retrieval:** Embedding generation (`BAAI/bge-small-en-v1.5`) and Qdrant search run locally inside your stack.
- **External LLM egress:** When a hosted provider (`cerebras`, `openai`, `gemini`, `anthropic`, `groq`) is configured, the question and retrieved source excerpts are sent to that provider. Use `provider="ollama"` (or leave API keys unset for deterministic local synthesis) to keep all data local.
- **Scoped access:** When exposing Personagraph beyond localhost, always configure a strong `AUTH_PROXY_SECRET` across `api`, `web`, and any direct MCP server clients.
- **Sensitive files:** `ingest_document` reads arbitrary local paths accessible to the MCP server process; confirm paths with the user before ingesting sensitive documents.
