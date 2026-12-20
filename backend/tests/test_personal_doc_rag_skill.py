from __future__ import annotations

import dataclasses
import json
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest
from fastapi import HTTPException
from starlette.requests import Request

from app.config import Settings
from app.main import request_owner

REPO_ROOT = Path(__file__).resolve().parents[2]
SKILL_DIR = REPO_ROOT / "skills" / "personal-doc-rag"
SCRIPTS_DIR = SKILL_DIR / "scripts"

pytestmark = pytest.mark.skipif(
    not SKILL_DIR.exists(),
    reason="skills/personal-doc-rag directory is not present in this build context",
)


def _load_script_modules():
    if str(SCRIPTS_DIR) not in sys.path:
        sys.path.insert(0, str(SCRIPTS_DIR))
    import _client
    import ragbot_dossier
    import ragbot_ingest
    import ragbot_list
    import ragbot_query

    return _client, ragbot_list, ragbot_query, ragbot_ingest, ragbot_dossier


class _MockRAGbotServer:
    """Minimal stdlib HTTP server recording requests and returning canned responses."""

    def __init__(self) -> None:
        self.requests: list[dict[str, Any]] = []
        self.routes: dict[tuple[str, str], tuple[int, Any]] = {}
        server_ref = self

        class Handler(BaseHTTPRequestHandler):
            def _handle(self) -> None:
                length = int(self.headers.get("Content-Length", "0") or "0")
                raw_body = self.rfile.read(length) if length > 0 else b""
                path_only = self.path.split("?", 1)[0]
                server_ref.requests.append(
                    {
                        "method": self.command,
                        "path": self.path,
                        "path_only": path_only,
                        "headers": {k.lower(): v for k, v in self.headers.items()},
                        "body": raw_body,
                    }
                )
                status, payload = server_ref.routes.get(
                    (self.command, path_only),
                    (404, {"detail": "Not found"}),
                )
                encoded = json.dumps(payload).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(encoded)))
                self.end_headers()
                self.wfile.write(encoded)

            def do_GET(self) -> None:  # noqa: N802
                self._handle()

            def do_POST(self) -> None:  # noqa: N802
                self._handle()

            def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
                return

        self._httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.base_url = f"http://127.0.0.1:{self._httpd.server_port}"
        self._thread = threading.Thread(target=self._httpd.serve_forever, daemon=True)

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._httpd.shutdown()
        self._httpd.server_close()
        self._thread.join(timeout=2)


@pytest.fixture()
def mock_server():
    srv = _MockRAGbotServer()
    srv.start()
    try:
        yield srv
    finally:
        srv.stop()


def test_skill_markdown_frontmatter_and_contract_references() -> None:
    skill_md = (SKILL_DIR / "SKILL.md").read_text(encoding="utf-8")
    assert skill_md.startswith("---\n")
    parts = skill_md.split("---\n", 2)
    assert len(parts) == 3, "SKILL.md must contain YAML frontmatter delimited by ---"
    frontmatter, body = parts[1], parts[2]

    fields = {}
    for line in frontmatter.strip().splitlines():
        key, value = line.split(":", 1)
        fields[key.strip()] = value.strip()

    assert fields.get("name") == "personal-doc-rag"
    assert len(fields.get("description", "")) > 40
    assert "POST /api/people/{name}/dossier" in body
    assert "GET /api/people/{name}/timeline" in body
    assert "AUTH_PROXY_SECRET" in body
    assert "RAGBOT_OWNER" in body
    assert (SKILL_DIR / "references" / "api-contract.md").is_file()


def test_auth_headers_match_backend_request_owner(tmp_path: Path) -> None:
    _client, *_ = _load_script_modules()
    secret = "super-secret-proxy-key"
    now = int(time.time())
    signed_headers = _client.build_auth_headers(
        auth_secret=secret,
        owner_identity="alice@example.com",
        timestamp=now,
    )
    assert set(signed_headers.keys()) == {
        "x-personagraph-owner",
        "x-personagraph-owner-timestamp",
        "x-personagraph-owner-signature",
    }

    settings = Settings.from_env(data_dir=tmp_path)
    auth_settings = dataclasses.replace(settings, auth_proxy_secret=secret)
    scope = {
        "type": "http",
        "method": "GET",
        "path": "/api/documents",
        "query_string": b"",
        "headers": [
            (k.encode("latin-1"), v.encode("latin-1"))
            for k, v in signed_headers.items()
        ],
    }
    resolved_owner = request_owner(Request(scope), auth_settings)
    assert resolved_owner == signed_headers["x-personagraph-owner"]

    # Missing RAGBOT_OWNER when secret is set must fail cleanly on client side.
    with pytest.raises(_client.RagbotAPIError, match="RAGBOT_OWNER"):
        _client.build_auth_headers(auth_secret=secret, owner_identity="")

    # Tampered signature must still be rejected by backend request_owner.
    bad_scope = {
        "type": "http",
        "method": "GET",
        "path": "/api/documents",
        "query_string": b"",
        "headers": [
            (b"x-personagraph-owner", signed_headers["x-personagraph-owner"].encode()),
            (
                b"x-personagraph-owner-timestamp",
                signed_headers["x-personagraph-owner-timestamp"].encode(),
            ),
            (b"x-personagraph-owner-signature", b"0" * 64),
        ],
    }
    with pytest.raises(HTTPException) as exc_info:
        request_owner(Request(bad_scope), auth_settings)
    assert exc_info.value.status_code == 401


def test_ragbot_query_contract_and_formatting(
    mock_server: _MockRAGbotServer,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _client, _, ragbot_query, _, _ = _load_script_modules()
    monkeypatch.setenv("AUTH_PROXY_SECRET", "test-secret")
    monkeypatch.setenv("RAGBOT_OWNER", "alice")

    mock_server.routes[("POST", "/api/chat")] = (
        200,
        {
            "session_id": "sess-123",
            "answer": "Alice leads the platform team [1].",
            "mode": "openai:gpt-4o-mini",
            "retrieval_mode": "hybrid",
            "sources": [
                {
                    "index": 1,
                    "document_id": "doc-abc",
                    "filename": "team-notes.pdf",
                    "page": 2,
                    "score": 0.94,
                    "excerpt": "Alice Chen leads the platform migration team.",
                }
            ],
        },
    )

    rc = ragbot_query.main(
        [
            "Who leads the platform team?",
            "--person",
            "Alice Chen",
            "--collection",
            "col-1",
            "--document-id",
            "doc-abc",
            "--provider",
            "openai",
            "--model",
            "gpt-4o-mini",
            "--top-k",
            "6",
            "--base-url",
            mock_server.base_url,
        ]
    )
    assert rc == 0
    captured = capsys.readouterr()
    assert "Alice leads the platform team [1]." in captured.out
    assert "[1] **team-notes.pdf**, p.2" in captured.out
    assert "mode=openai:gpt-4o-mini" in captured.out

    assert len(mock_server.requests) == 1
    req = mock_server.requests[0]
    assert req["method"] == "POST"
    assert req["path"] == "/api/chat"
    assert req["headers"]["x-personagraph-owner-signature"]
    body = json.loads(req["body"].decode("utf-8"))
    assert body == {
        "message": "Who leads the platform team?",
        "top_k": 6,
        "stream": False,
        "person": "Alice Chen",
        "collection_id": "col-1",
        "document_ids": ["doc-abc"],
        "model": "gpt-4o-mini",
        "provider": "openai",
    }

    # top-k bounds enforced client-side.
    with pytest.raises(SystemExit) as exc:
        ragbot_query.main(["valid query", "--top-k", "9"])
    assert exc.value.code == 2


def test_ragbot_list_discovery_and_json_flag_before_subcommand(
    mock_server: _MockRAGbotServer,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _, ragbot_list, _, _, _ = _load_script_modules()
    monkeypatch.delenv("AUTH_PROXY_SECRET", raising=False)
    monkeypatch.delenv("RAGBOT_OWNER", raising=False)

    mock_server.routes[("GET", "/api/health")] = (
        200,
        {"status": "ok", "service": "personagraph-api", "components": {"api": {"status": "ready"}}},
    )
    mock_server.routes[("GET", "/api/documents")] = (200, [{"id": "d1", "filename": "a.md", "chunk_count": 3}])
    mock_server.routes[("GET", "/api/collections")] = (200, [{"id": "c1", "name": "Specs", "document_ids": ["d1"]}])
    mock_server.routes[("GET", "/api/people")] = (200, [{"name": "Alice Chen", "mentions": 4, "document_count": 1}])
    mock_server.routes[("GET", "/api/models")] = (
        200,
        {"active_model_id": "local:grounded", "models": [{"id": "local:grounded", "provider": "local", "model": "grounded", "is_local": True, "available": True}]},
    )
    mock_server.routes[("GET", "/api/graph")] = (
        200,
        {"nodes": [{"id": "n1", "label": "Alice Chen"}], "edges": []},
    )

    assert ragbot_list.main(["--json", "--base-url", mock_server.base_url, "health"]) == 0
    health_json = json.loads(capsys.readouterr().out)
    assert health_json["status"] == "ok"

    assert ragbot_list.main(["documents", "--base-url", mock_server.base_url]) == 0
    assert "a.md" in capsys.readouterr().out

    assert ragbot_list.main(["collections", "--base-url", mock_server.base_url]) == 0
    assert "Specs" in capsys.readouterr().out

    assert ragbot_list.main(["people", "--collection", "c1", "--document-id", "d1", "--base-url", mock_server.base_url]) == 0
    assert "Alice Chen" in capsys.readouterr().out
    assert "collection_id=c1" in mock_server.requests[-1]["path"]
    assert "document_id=d1" in mock_server.requests[-1]["path"]

    assert ragbot_list.main(["models", "--base-url", mock_server.base_url]) == 0
    assert "local:grounded" in capsys.readouterr().out

    assert ragbot_list.main(["graph", "--person", "Alice Chen", "--base-url", mock_server.base_url]) == 0
    assert "Entity graph: 1 nodes, 0 edges" in capsys.readouterr().out


def test_ragbot_dossier_uses_post_and_timeline_uses_get(
    mock_server: _MockRAGbotServer,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _, _, _, _, ragbot_dossier = _load_script_modules()

    mock_server.routes[("POST", "/api/people/Alice%20Chen/dossier")] = (
        200,
        {
            "entity_name": "Alice Chen",
            "markdown": "# Executive Briefing: Alice Chen\nGrounded summary [1].",
        },
    )
    mock_server.routes[("GET", "/api/people/Alice%20Chen/timeline")] = (
        200,
        [
            {
                "event_date": "2024-05",
                "event_text": "Joined platform team.",
                "filename": "bio.pdf",
                "page": 1,
            }
        ],
    )

    rc = ragbot_dossier.main(
        [
            "dossier",
            "Alice Chen",
            "--collection",
            "col-1",
            "--document-id",
            "doc-1",
            "--base-url",
            mock_server.base_url,
        ]
    )
    assert rc == 0
    assert "# Executive Briefing: Alice Chen" in capsys.readouterr().out
    dossier_req = mock_server.requests[-1]
    assert dossier_req["method"] == "POST"
    assert dossier_req["path"] == "/api/people/Alice%20Chen/dossier"
    assert json.loads(dossier_req["body"].decode("utf-8")) == {
        "collection_id": "col-1",
        "document_id": "doc-1",
        "document_ids": ["doc-1"],
    }

    rc = ragbot_dossier.main(
        ["timeline", "Alice Chen", "--collection", "col-1", "--base-url", mock_server.base_url]
    )
    assert rc == 0
    out = capsys.readouterr().out
    assert "2024-05" in out
    assert "Joined platform team." in out
    timeline_req = mock_server.requests[-1]
    assert timeline_req["method"] == "GET"
    assert timeline_req["path"] == "/api/people/Alice%20Chen/timeline?collection_id=col-1"


def test_ragbot_ingest_file_and_url(
    mock_server: _MockRAGbotServer,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _, _, _, ragbot_ingest, _ = _load_script_modules()

    note = tmp_path / "notes.md"
    note.write_text("# Notes\nAlice Chen built the RAGbot skill.", encoding="utf-8")

    mock_server.routes[("POST", "/api/documents")] = (
        201,
        {"id": "doc-file", "filename": "notes.md", "chunk_count": 1, "size_bytes": 42, "index_status": "ready", "people": ["Alice Chen"]},
    )
    mock_server.routes[("POST", "/api/documents/url")] = (
        201,
        {"id": "doc-url", "filename": "example.html", "chunk_count": 2, "size_bytes": 120, "index_status": "ready", "people": []},
    )

    assert ragbot_ingest.main(["file", str(note), "--base-url", mock_server.base_url]) == 0
    assert "id: doc-file" in capsys.readouterr().out
    file_req = mock_server.requests[-1]
    assert file_req["method"] == "POST"
    assert "multipart/form-data; boundary=" in file_req["headers"]["content-type"]
    assert b'filename="notes.md"' in file_req["body"]

    assert ragbot_ingest.main(["url", "https://example.com/post", "--base-url", mock_server.base_url]) == 0
    assert "id: doc-url" in capsys.readouterr().out
    url_req = mock_server.requests[-1]
    assert url_req["method"] == "POST"
    assert json.loads(url_req["body"].decode("utf-8")) == {"url": "https://example.com/post"}


@pytest.mark.parametrize(
    ("status_code", "detail", "expected_hint"),
    [
        (401, "Authenticated session required.", "AUTH_PROXY_SECRET"),
        (404, "Collection not found.", "ragbot_list.py"),
        (409, "Upload a document before asking a question.", "ragbot_ingest.py"),
    ],
)
def test_ragbot_query_error_hints(
    mock_server: _MockRAGbotServer,
    capsys: pytest.CaptureFixture[str],
    status_code: int,
    detail: str,
    expected_hint: str,
) -> None:
    _, _, ragbot_query, _, _ = _load_script_modules()
    mock_server.routes[("POST", "/api/chat")] = (status_code, {"detail": detail})

    rc = ragbot_query.main(["hello world", "--base-url", mock_server.base_url])
    assert rc == 1
    err = capsys.readouterr().err
    assert f"HTTP {status_code}" in err
    assert detail in err
    assert expected_hint in err


def test_ragbot_unreachable_backend_error(capsys: pytest.CaptureFixture[str]) -> None:
    _, ragbot_list, _, _, _ = _load_script_modules()
    # Port 1 on localhost should refuse connections immediately.
    rc = ragbot_list.main(["health", "--base-url", "http://127.0.0.1:1", "--timeout", "1"])
    assert rc == 1
    err = capsys.readouterr().err
    assert "Could not connect" in err
    assert "RAGBOT_API_URL" in err
