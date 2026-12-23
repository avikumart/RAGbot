from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

import pytest
from starlette.requests import Request

from app.config import Settings
from app.main import opaque_owner_id as backend_opaque_owner_id
from app.main import request_owner
from app.mcp.client import (
    MAX_UPLOAD_BYTES,
    RagbotAPIError,
    RagbotClient,
    build_auth_headers,
    get_base_url,
    get_timeout,
    opaque_owner_id,
)
from app.mcp.server import create_mcp_server


class MockRagbotServer:
    """Thread-safe local HTTP server capturing requests for MCP contract tests."""

    def __init__(self) -> None:
        self.requests: list[dict[str, Any]] = []
        self.responses: dict[tuple[str, str], tuple[int, Any]] = {}
        self.default_status = 200
        self._lock = threading.Lock()
        self._httpd = ThreadingHTTPServer(("127.0.0.1", 0), self._make_handler())
        self.base_url = f"http://127.0.0.1:{self._httpd.server_address[1]}"
        self._thread = threading.Thread(target=self._httpd.serve_forever, daemon=True)

    def _make_handler(self):
        parent = self

        class Handler(BaseHTTPRequestHandler):
            def _handle(self) -> None:
                parsed = urlparse(self.path)
                content_length = int(self.headers.get("Content-Length", "0") or 0)
                raw_body = self.rfile.read(content_length) if content_length else b""
                record = {
                    "method": self.command,
                    "path": parsed.path,
                    "query": parse_qs(parsed.query),
                    "headers": {k.lower(): v for k, v in self.headers.items()},
                    "raw_body": raw_body,
                }
                with parent._lock:
                    parent.requests.append(record)
                    status, payload = parent.responses.get(
                        (self.command, parsed.path),
                        (parent.default_status, {"ok": True}),
                    )

                if isinstance(payload, bytes):
                    body = payload
                    content_type = "text/plain"
                else:
                    body = json.dumps(payload).encode("utf-8")
                    content_type = "application/json"

                self.send_response(status)
                self.send_header("Content-Type", content_type)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self) -> None:
                self._handle()

            def do_POST(self) -> None:
                self._handle()

            def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
                return

        return Handler

    def __enter__(self) -> "MockRagbotServer":
        self._thread.start()
        return self

    def __exit__(self, *_: Any) -> None:
        self._httpd.shutdown()
        self._httpd.server_close()
        self._thread.join(timeout=5)


def test_hmac_headers_match_backend_request_owner(monkeypatch: pytest.MonkeyPatch) -> None:
    secret = "shared-mcp-proxy-secret"
    identity = "alice@example.com"
    monkeypatch.setenv("AUTH_PROXY_SECRET", secret)
    monkeypatch.setenv("RAGBOT_OWNER", identity)

    headers = build_auth_headers(timestamp=int(time.time()))
    assert headers["x-personagraph-owner"] == backend_opaque_owner_id(identity)
    assert opaque_owner_id(identity) == backend_opaque_owner_id(identity)

    expected_sig = hmac.new(
        secret.encode("utf-8"),
        f"{headers['x-personagraph-owner']}:{headers['x-personagraph-owner-timestamp']}".encode(
            "utf-8"
        ),
        hashlib.sha256,
    ).hexdigest()
    assert headers["x-personagraph-owner-signature"] == expected_sig

    scope = {
        "type": "http",
        "method": "GET",
        "path": "/api/documents",
        "headers": [(k.encode("latin-1"), v.encode("latin-1")) for k, v in headers.items()],
    }
    request = Request(scope)
    settings = Settings.from_env()
    assert request_owner(request, settings) == backend_opaque_owner_id(identity)


def test_auth_headers_omitted_without_secret(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("AUTH_PROXY_SECRET", raising=False)
    monkeypatch.delenv("RAGBOT_OWNER", raising=False)
    assert build_auth_headers() == {}


def test_auth_headers_require_owner_when_secret_set(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AUTH_PROXY_SECRET", "configured-secret")
    monkeypatch.delenv("RAGBOT_OWNER", raising=False)
    with pytest.raises(RagbotAPIError) as exc_info:
        build_auth_headers()
    assert exc_info.value.status_code == 401
    assert "RAGBOT_OWNER" in str(exc_info.value)


def test_base_url_and_timeout_validation(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RAGBOT_API_URL", "http://localhost:3000/")
    assert get_base_url() == "http://localhost:3000"
    assert get_base_url("https://rag.internal:8443/") == "https://rag.internal:8443"

    with pytest.raises(RagbotAPIError, match="Invalid RAGBOT_API_URL"):
        get_base_url("ftp://localhost:8000")

    monkeypatch.setenv("RAGBOT_TIMEOUT", "15.5")
    assert get_timeout() == 15.5

    monkeypatch.setenv("RAGBOT_TIMEOUT", "not-a-number")
    with pytest.raises(RagbotAPIError, match="Invalid RAGBOT_TIMEOUT"):
        get_timeout()

    with pytest.raises(RagbotAPIError, match="Timeout must be positive"):
        get_timeout(0)


def test_client_discovery_and_graph_endpoints() -> None:
    with MockRagbotServer() as server:
        server.responses[("GET", "/api/health")] = (200, {"status": "ok"})
        server.responses[("GET", "/api/documents")] = (200, [{"id": "doc-1"}])
        server.responses[("GET", "/api/collections")] = (200, [{"id": "col-1"}])
        server.responses[("GET", "/api/people")] = (200, [{"name": "Alice Chen"}])
        server.responses[("GET", "/api/models")] = (200, {"models": []})
        server.responses[("GET", "/api/graph")] = (200, {"nodes": [], "edges": []})

        client = RagbotClient(
            server.base_url,
            auth_secret="secret-123",
            owner_identity="alice@example.com",
        )
        assert client.health_check() == {"status": "ok"}
        assert client.list_documents() == [{"id": "doc-1"}]
        assert client.list_collections() == [{"id": "col-1"}]
        assert client.list_people(collection_id="col-1", document_ids=["doc-1", "doc-2"]) == [
            {"name": "Alice Chen"}
        ]
        assert client.list_available_models() == {"models": []}
        assert client.get_entity_graph(
            person="Alice Chen", collection_id="col-1", document_id="doc-1"
        ) == {"nodes": [], "edges": []}

        # /api/health must not require or attach HMAC headers
        assert "x-personagraph-owner" not in server.requests[0]["headers"]
        # Other endpoints must attach HMAC headers
        assert server.requests[1]["headers"]["x-personagraph-owner"] == opaque_owner_id(
            "alice@example.com"
        )
        # Repeatable document_id query parameter
        assert server.requests[3]["query"] == {
            "collection_id": ["col-1"],
            "document_id": ["doc-1", "doc-2"],
        }
        assert server.requests[5]["query"] == {
            "person": ["Alice Chen"],
            "collection_id": ["col-1"],
            "document_id": ["doc-1"],
        }


def test_client_query_dossier_timeline_and_encoding() -> None:
    with MockRagbotServer() as server:
        server.responses[("POST", "/api/chat")] = (
            200,
            {
                "answer": "Alice leads Phoenix [1].",
                "sources": [{"index": 1, "filename": "notes.txt", "page": 1, "score": 0.9}],
                "people": ["Alice Chen"],
                "mode": "local-grounded",
                "retrieval_mode": "hybrid",
                "session_id": "sess-12345678",
                "topic": "Phoenix",
                "graph_context": "",
                "user_message": {"content": "Who leads Phoenix?"},
                "assistant_message": {"content": "Alice leads Phoenix [1]."},
            },
        )
        server.responses[("GET", "/api/people/Alice%20Chen%20%2F%20Lead/timeline")] = (
            200,
            [{"date": "2023", "summary": "Joined Phoenix"}],
        )
        server.responses[("POST", "/api/people/Alice%20Chen%20%2F%20Lead/dossier")] = (
            200,
            {"person": "Alice Chen / Lead", "summary": "Executive summary [1]."},
        )

        client = RagbotClient(server.base_url)
        chat_res = client.query_documents(
            "Who leads Phoenix?",
            person="Alice Chen",
            collection_id="col-1",
            document_ids=["doc-1"],
            model="gpt-oss-120b",
            provider="cerebras",
            top_k=6,
            session_id="sess-12345678",
            client_message_id="msg-12345678",
        )
        assert chat_res["answer"] == "Alice leads Phoenix [1]."
        assert "user_message" not in chat_res
        assert "assistant_message" not in chat_res
        chat_body = json.loads(server.requests[0]["raw_body"].decode("utf-8"))
        assert chat_body == {
            "message": "Who leads Phoenix?",
            "top_k": 6,
            "stream": False,
            "person": "Alice Chen",
            "collection_id": "col-1",
            "document_ids": ["doc-1"],
            "model": "gpt-oss-120b",
            "provider": "cerebras",
            "session_id": "sess-12345678",
            "client_message_id": "msg-12345678",
        }

        timeline = client.get_person_timeline(
            "Alice Chen / Lead", collection_id="col-1", document_id="doc-1"
        )
        assert timeline == [{"date": "2023", "summary": "Joined Phoenix"}]
        assert server.requests[1]["method"] == "GET"
        assert server.requests[1]["query"] == {
            "collection_id": ["col-1"],
            "document_id": ["doc-1"],
        }

        dossier = client.get_person_dossier(
            "Alice Chen / Lead", collection_id="col-1", document_ids=["doc-1"]
        )
        assert dossier["person"] == "Alice Chen / Lead"
        assert server.requests[2]["method"] == "POST"
        assert json.loads(server.requests[2]["raw_body"].decode("utf-8")) == {
            "collection_id": "col-1",
            "document_ids": ["doc-1"],
        }


def test_client_ingest_document_and_url(tmp_path: Path) -> None:
    sample = tmp_path / "meeting-notes.txt"
    sample.write_text("Jordan Lee reviewed Q4 milestones.", encoding="utf-8")

    with MockRagbotServer() as server:
        server.responses[("POST", "/api/documents")] = (201, {"id": "doc-new"})
        server.responses[("POST", "/api/documents/url")] = (201, {"id": "doc-url"})
        client = RagbotClient(
            server.base_url,
            auth_secret="secret-xyz",
            owner_identity="bob@example.com",
        )

        doc = client.ingest_document(sample)
        assert doc == {"id": "doc-new"}
        upload_req = server.requests[0]
        assert upload_req["method"] == "POST"
        assert "multipart/form-data; boundary=" in upload_req["headers"]["content-type"]
        assert b'name="file"; filename="meeting-notes.txt"' in upload_req["raw_body"]
        assert b"Jordan Lee reviewed Q4 milestones." in upload_req["raw_body"]
        assert "x-personagraph-owner-signature" in upload_req["headers"]

        url_doc = client.ingest_url("https://example.com/article")
        assert url_doc == {"id": "doc-url"}
        assert json.loads(server.requests[1]["raw_body"].decode("utf-8")) == {
            "url": "https://example.com/article"
        }


def test_client_validation_and_error_hints(tmp_path: Path) -> None:
    client = RagbotClient("http://127.0.0.1:9")

    with pytest.raises(RagbotAPIError, match="message length"):
        client.query_documents("a")
    with pytest.raises(RagbotAPIError, match="message length"):
        client.query_documents("x" * 2001)
    with pytest.raises(RagbotAPIError, match="top_k"):
        client.query_documents("Valid question", top_k=0)
    with pytest.raises(RagbotAPIError, match="top_k"):
        client.query_documents("Valid question", top_k=9)
    with pytest.raises(RagbotAPIError, match="top_k"):
        client.query_documents("Valid question", top_k=True)  # type: ignore[arg-type]
    with pytest.raises(RagbotAPIError, match="person_name cannot be empty"):
        client.get_person_timeline("   ")
    with pytest.raises(RagbotAPIError, match="person_name cannot be empty"):
        client.get_person_dossier("")
    with pytest.raises(RagbotAPIError, match="Invalid URL"):
        client.ingest_url("file:///etc/passwd")

    with pytest.raises(RagbotAPIError, match="File not found"):
        client.ingest_document(tmp_path / "missing.txt")

    empty = tmp_path / "empty.txt"
    empty.write_bytes(b"")
    with pytest.raises(RagbotAPIError, match="File is empty"):
        client.ingest_document(empty)

    oversized = tmp_path / "big.txt"
    with oversized.open("wb") as handle:
        handle.truncate(MAX_UPLOAD_BYTES + 1)
    with pytest.raises(RagbotAPIError) as exc_info:
        client.ingest_document(oversized)
    assert exc_info.value.status_code == 413

    with MockRagbotServer() as server:
        server.responses[("GET", "/api/documents")] = (401, {"detail": "Authenticated session required."})
        server.responses[("GET", "/api/collections")] = (404, {"detail": "Collection not found."})
        server.responses[("POST", "/api/chat")] = (
            409,
            {"detail": "Upload a document before asking a question."},
        )
        server.responses[("POST", "/api/documents/url")] = (200, b"not-json")

        api = RagbotClient(server.base_url)
        with pytest.raises(RagbotAPIError) as err401:
            api.list_documents()
        assert err401.value.status_code == 401
        assert "AUTH_PROXY_SECRET" in err401.value.format_message()

        with pytest.raises(RagbotAPIError) as err404:
            api.list_collections()
        assert err404.value.status_code == 404
        assert "list_collections" in err404.value.format_message()

        with pytest.raises(RagbotAPIError) as err409:
            api.query_documents("Any notes about Alice?")
        assert err409.value.status_code == 409
        assert "ingest_document" in err409.value.format_message()

        with pytest.raises(RagbotAPIError, match="non-JSON payload"):
            api.ingest_url("https://example.com")

    with pytest.raises(RagbotAPIError, match="Unable to reach Personagraph backend"):
        RagbotClient("http://127.0.0.1:9", timeout=1.0).health_check()


def test_fastmcp_server_registration_and_tool_execution() -> None:
    pytest.importorskip("mcp")
    from mcp.server.fastmcp.exceptions import ToolError

    expected_tools = {
        "health_check",
        "query_documents",
        "ingest_document",
        "ingest_url",
        "get_person_dossier",
        "get_person_timeline",
        "list_available_models",
        "list_collections",
        "list_people",
        "list_documents",
        "get_entity_graph",
    }

    with MockRagbotServer() as server:
        server.responses[("GET", "/api/health")] = (200, {"status": "ok"})
        server.responses[("POST", "/api/chat")] = (
            200,
            {"answer": "Maya coordinates security [1].", "sources": [{"index": 1}]},
        )
        server.responses[("POST", "/api/people/Maya%20Patel/dossier")] = (
            200,
            {"person": "Maya Patel", "summary": "Security reviewer."},
        )
        server.responses[("GET", "/api/people/Maya%20Patel/timeline")] = (
            409,
            {"detail": "Upload a document before asking a question."},
        )

        mcp_server = create_mcp_server(RagbotClient(server.base_url))

        async def _exercise() -> None:
            tools = await mcp_server.list_tools()
            assert {tool.name for tool in tools} == expected_tools

            health_res = await mcp_server.call_tool("health_check", {})
            assert "ok" in str(health_res)

            query_res = await mcp_server.call_tool(
                "query_documents",
                {"message": "What does Maya do?", "top_k": 3},
            )
            assert "Maya coordinates security [1]." in str(query_res)

            dossier_res = await mcp_server.call_tool(
                "get_person_dossier",
                {"person_name": "Maya Patel"},
            )
            assert "Security reviewer." in str(dossier_res)

            with pytest.raises(ToolError, match="ingest_document"):
                await mcp_server.call_tool(
                    "get_person_timeline",
                    {"person_name": "Maya Patel"},
                )

        asyncio.run(_exercise())


def test_mcp_cli_help() -> None:
    pytest.importorskip("mcp")
    backend_dir = Path(__file__).resolve().parents[1]
    result = subprocess.run(
        [sys.executable, "-m", "app.mcp", "--help"],
        cwd=backend_dir,
        capture_output=True,
        text=True,
        check=True,
    )
    assert "--transport" in result.stdout
    assert "streamable-http" in result.stdout
    assert "--base-url" in result.stdout
