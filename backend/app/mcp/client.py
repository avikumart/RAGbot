"""Zero-dependency HTTP and optional HMAC auth client for the Personagraph MCP server.

Targets the running Personagraph FastAPI backend (or its same-origin frontend proxy)
using only the Python 3 standard library so the MCP server can run directly via
``uv run --with 'mcp>=1.2.0,<2.0.0' python -m app.mcp`` without installing the full
backend dependency stack.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import mimetypes
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any
from uuid import uuid4

DEFAULT_BASE_URL = "http://localhost:8000"
DEFAULT_TIMEOUT = 60.0
MAX_UPLOAD_BYTES = 10 * 1024 * 1024
OWNER_PREFIX = "personagraph-owner:v1:"
MIN_MESSAGE_LENGTH = 2
MAX_MESSAGE_LENGTH = 2000
MIN_TOP_K = 1
MAX_TOP_K = 8
MIN_URL_LENGTH = 3
MAX_URL_LENGTH = 2048


class RagbotAPIError(RuntimeError):
    """Structured error raised when a Personagraph backend request fails."""

    def __init__(
        self,
        message: str,
        *,
        status_code: int | None = None,
        detail: str | None = None,
        hint: str | None = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.detail = detail or message
        self.hint = hint

    def format_message(self) -> str:
        """Return a concise error message with optional remediation hint."""
        if self.hint:
            return f"{self}\nHint: {self.hint}"
        return str(self)


def get_base_url(override: str | None = None) -> str:
    """Resolve and validate the Personagraph API base URL."""
    raw = (override or os.getenv("RAGBOT_API_URL") or DEFAULT_BASE_URL).strip()
    if not raw:
        raw = DEFAULT_BASE_URL
    parsed = urllib.parse.urlparse(raw)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise RagbotAPIError(
            f"Invalid RAGBOT_API_URL: {raw!r}",
            hint="Use an http:// or https:// base URL such as http://localhost:8000 or http://localhost:3000.",
        )
    return raw.rstrip("/")


def get_timeout(override: float | None = None) -> float:
    """Resolve the HTTP request timeout in seconds."""
    if override is not None:
        timeout = float(override)
    else:
        raw = os.getenv("RAGBOT_TIMEOUT", "").strip()
        if not raw:
            return DEFAULT_TIMEOUT
        try:
            timeout = float(raw)
        except ValueError as exc:
            raise RagbotAPIError(
                f"Invalid RAGBOT_TIMEOUT value: {raw!r}",
                hint="Set RAGBOT_TIMEOUT to a positive number of seconds (default: 60).",
            ) from exc
    if timeout <= 0:
        raise RagbotAPIError(
            f"Timeout must be positive, got {timeout}.",
            hint="Use a timeout greater than 0 seconds (default: 60).",
        )
    return timeout


def opaque_owner_id(identity: str) -> str:
    """Compute the SHA-256 owner header digest matching backend/app/main.py."""
    return hashlib.sha256(f"{OWNER_PREFIX}{identity}".encode("utf-8")).hexdigest()


def build_auth_headers(
    *,
    auth_secret: str | None = None,
    owner_identity: str | None = None,
    timestamp: int | None = None,
) -> dict[str, str]:
    """Build optional HMAC-SHA256 proxy headers when AUTH_PROXY_SECRET is set."""
    secret = (
        os.getenv("AUTH_PROXY_SECRET", "") if auth_secret is None else auth_secret
    ).strip()
    if not secret:
        return {}

    identity = (
        os.getenv("RAGBOT_OWNER", "") if owner_identity is None else owner_identity
    ).strip()
    if not identity:
        raise RagbotAPIError(
            "AUTH_PROXY_SECRET is set, but RAGBOT_OWNER is missing.",
            status_code=401,
            hint="Set RAGBOT_OWNER to the user identity matching the backend owner scope.",
        )

    owner = opaque_owner_id(identity)
    ts = str(int(time.time()) if timestamp is None else int(timestamp))
    signature = hmac.new(
        secret.encode("utf-8"),
        f"{owner}:{ts}".encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    return {
        "x-personagraph-owner": owner,
        "x-personagraph-owner-timestamp": ts,
        "x-personagraph-owner-signature": signature,
    }


def _extract_error_detail(body: bytes) -> str:
    text = body.decode("utf-8", errors="replace").strip()
    if not text:
        return ""
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        return text
    if isinstance(parsed, dict) and "detail" in parsed:
        detail = parsed["detail"]
        return detail if isinstance(detail, str) else json.dumps(detail)
    return text


def _hint_for_status(status_code: int) -> str | None:
    if status_code == 401:
        return (
            "Ensure AUTH_PROXY_SECRET and RAGBOT_OWNER match the backend "
            "(and check system clock skew within 300s)."
        )
    if status_code == 404:
        return (
            "Verify the scoped document_id, collection_id, or person name using "
            "list_documents, list_collections, or list_people before retrying."
        )
    if status_code == 409:
        return (
            "The document library is empty. Ingest a file or URL first with "
            "ingest_document or ingest_url."
        )
    if status_code == 413:
        return "The maximum supported upload size is 10 MB."
    if status_code == 422:
        return (
            "Check request parameters and supported file formats "
            "(PDF, DOCX, TXT, MD, CSV, XLSX, HTML)."
        )
    return None


def _build_url(
    base_url: str,
    path: str,
    query: dict[str, Any] | list[tuple[str, Any]] | None = None,
) -> str:
    normalized_path = path if path.startswith("/") else f"/{path}"
    url = f"{base_url}{normalized_path}"
    if not query:
        return url
    pairs: list[tuple[str, str]] = []
    items = query.items() if isinstance(query, dict) else query
    for key, value in items:
        if value is None:
            continue
        if isinstance(value, (list, tuple)):
            for entry in value:
                if entry is not None:
                    pairs.append((key, str(entry)))
        else:
            pairs.append((key, str(value)))
    if not pairs:
        return url
    return f"{url}?{urllib.parse.urlencode(pairs)}"


def _encode_multipart_file(
    field_name: str,
    filename: str,
    content_type: str,
    payload: bytes,
) -> tuple[bytes, str]:
    boundary = f"ragbot-{uuid4().hex}"
    safe_name = (
        filename.replace("\\", "_").replace('"', "_").replace("\r", "").replace("\n", "")
    )
    parts = [
        f"--{boundary}\r\n".encode("utf-8"),
        (
            f'Content-Disposition: form-data; name="{field_name}"; '
            f'filename="{safe_name}"\r\n'
        ).encode("utf-8"),
        f"Content-Type: {content_type}\r\n\r\n".encode("utf-8"),
        payload,
        f"\r\n--{boundary}--\r\n".encode("utf-8"),
    ]
    return b"".join(parts), f"multipart/form-data; boundary={boundary}"


def _send_request(
    req: urllib.request.Request,
    *,
    base_url: str,
    timeout: float,
) -> Any:
    try:
        with urllib.request.urlopen(req, timeout=timeout) as response:
            raw = response.read()
    except urllib.error.HTTPError as exc:
        raw_err = exc.read()
        detail = _extract_error_detail(raw_err) or str(exc.reason)
        raise RagbotAPIError(
            f"HTTP {exc.code} from {req.full_url}: {detail}",
            status_code=exc.code,
            detail=detail,
            hint=_hint_for_status(exc.code),
        ) from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        reason = getattr(exc, "reason", exc)
        raise RagbotAPIError(
            f"Unable to reach Personagraph backend at {base_url}: {reason}",
            hint=(
                "Confirm Personagraph is running and RAGBOT_API_URL is correct "
                "(use http://localhost:3000 with default Docker Compose, or "
                "http://localhost:8000 for standalone FastAPI)."
            ),
        ) from exc

    if not raw:
        return None
    text = raw.decode("utf-8", errors="replace")
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        raise RagbotAPIError(
            f"Expected JSON response from {req.full_url}, got non-JSON payload.",
            detail=text[:300],
        ) from exc


class RagbotClient:
    """HTTP client encapsulating all Personagraph endpoints exposed over MCP."""

    def __init__(
        self,
        base_url: str | None = None,
        *,
        timeout: float | None = None,
        auth_secret: str | None = None,
        owner_identity: str | None = None,
    ) -> None:
        self.base_url = get_base_url(base_url)
        self.timeout = get_timeout(timeout)
        self._auth_secret = auth_secret
        self._owner_identity = owner_identity

    def _auth_headers(self) -> dict[str, str]:
        return build_auth_headers(
            auth_secret=self._auth_secret,
            owner_identity=self._owner_identity,
        )

    def _request_json(
        self,
        method: str,
        path: str,
        *,
        query: dict[str, Any] | list[tuple[str, Any]] | None = None,
        body: dict[str, Any] | None = None,
        include_auth: bool = True,
    ) -> Any:
        url = _build_url(self.base_url, path, query)
        headers: dict[str, str] = {"Accept": "application/json"}
        if include_auth:
            headers.update(self._auth_headers())

        data: bytes | None = None
        if body is not None:
            data = json.dumps(body).encode("utf-8")
            headers["Content-Type"] = "application/json"

        req = urllib.request.Request(
            url,
            data=data,
            headers=headers,
            method=method.upper(),
        )
        return _send_request(req, base_url=self.base_url, timeout=self.timeout)

    def health_check(self) -> dict[str, Any]:
        """Check backend health via GET /api/health (unauthenticated)."""
        return self._request_json("GET", "/api/health", include_auth=False)

    def list_documents(self) -> list[dict[str, Any]]:
        """List ingested documents via GET /api/documents."""
        return self._request_json("GET", "/api/documents")

    def list_collections(self) -> list[dict[str, Any]]:
        """List document collections via GET /api/collections."""
        return self._request_json("GET", "/api/collections")

    def list_people(
        self,
        *,
        collection_id: str | None = None,
        document_ids: list[str] | None = None,
    ) -> list[dict[str, Any]]:
        """List detected people via GET /api/people with optional scoping."""
        query: list[tuple[str, Any]] = []
        if collection_id:
            query.append(("collection_id", collection_id))
        if document_ids:
            for doc_id in document_ids:
                if doc_id:
                    query.append(("document_id", doc_id))
        return self._request_json("GET", "/api/people", query=query or None)

    def list_available_models(self) -> dict[str, Any]:
        """List configured and auto-discovered LLM models via GET /api/models."""
        return self._request_json("GET", "/api/models")

    def get_entity_graph(
        self,
        *,
        person: str | None = None,
        collection_id: str | None = None,
        document_id: str | None = None,
    ) -> dict[str, Any]:
        """Retrieve entity relationship graph nodes and edges via GET /api/graph."""
        query: dict[str, Any] = {}
        if person:
            query["person"] = person
        if collection_id:
            query["collection_id"] = collection_id
        if document_id:
            query["document_id"] = document_id
        return self._request_json("GET", "/api/graph", query=query or None)

    def get_person_timeline(
        self,
        person_name: str,
        *,
        collection_id: str | None = None,
        document_id: str | None = None,
    ) -> list[dict[str, Any]]:
        """Retrieve a person's chronological timeline via GET /api/people/{name}/timeline."""
        clean_name = person_name.strip()
        if not clean_name:
            raise RagbotAPIError(
                "person_name cannot be empty.",
                hint="Pass a person name discovered via list_people.",
            )
        encoded = urllib.parse.quote(clean_name, safe="")
        query: dict[str, Any] = {}
        if collection_id:
            query["collection_id"] = collection_id
        if document_id:
            query["document_id"] = document_id
        return self._request_json(
            "GET",
            f"/api/people/{encoded}/timeline",
            query=query or None,
        )

    def get_person_dossier(
        self,
        person_name: str,
        *,
        collection_id: str | None = None,
        document_ids: list[str] | None = None,
    ) -> dict[str, Any]:
        """Generate a structured person dossier via POST /api/people/{name}/dossier."""
        clean_name = person_name.strip()
        if not clean_name:
            raise RagbotAPIError(
                "person_name cannot be empty.",
                hint="Pass a person name discovered via list_people.",
            )
        encoded = urllib.parse.quote(clean_name, safe="")
        body: dict[str, Any] = {}
        if collection_id:
            body["collection_id"] = collection_id
        if document_ids:
            body["document_ids"] = document_ids
        return self._request_json(
            "POST",
            f"/api/people/{encoded}/dossier",
            body=body or None,
        )

    def query_documents(
        self,
        message: str,
        *,
        person: str | None = None,
        collection_id: str | None = None,
        document_ids: list[str] | None = None,
        model: str | None = None,
        provider: str | None = None,
        top_k: int = 4,
        session_id: str | None = None,
        client_message_id: str | None = None,
    ) -> dict[str, Any]:
        """Query documents using hybrid retrieval via POST /api/chat (stream: false)."""
        clean_message = message.strip()
        if len(clean_message) < MIN_MESSAGE_LENGTH or len(clean_message) > MAX_MESSAGE_LENGTH:
            raise RagbotAPIError(
                f"message length must be between {MIN_MESSAGE_LENGTH} and {MAX_MESSAGE_LENGTH} characters "
                f"(got {len(clean_message)})."
            )
        if not isinstance(top_k, int) or isinstance(top_k, bool) or top_k < MIN_TOP_K or top_k > MAX_TOP_K:
            raise RagbotAPIError(
                f"top_k must be an integer between {MIN_TOP_K} and {MAX_TOP_K} (got {top_k!r})."
            )

        body: dict[str, Any] = {
            "message": clean_message,
            "top_k": top_k,
            "stream": False,
        }
        if person:
            body["person"] = person
        if collection_id:
            body["collection_id"] = collection_id
        if document_ids is not None:
            body["document_ids"] = document_ids
        if model:
            body["model"] = model
        if provider:
            body["provider"] = provider
        if session_id:
            body["session_id"] = session_id
        if client_message_id:
            body["client_message_id"] = client_message_id

        response = self._request_json("POST", "/api/chat", body=body)
        if not isinstance(response, dict):
            return response
        # Omit user_message/assistant_message duplicates to save agent context tokens.
        return {
            key: value
            for key, value in response.items()
            if key not in {"user_message", "assistant_message"}
        }

    def ingest_document(self, file_path: str | Path) -> dict[str, Any]:
        """Upload a local document to POST /api/documents as multipart/form-data."""
        path = Path(file_path).expanduser()
        if not path.exists():
            raise RagbotAPIError(f"File not found: {path}")
        if not path.is_file():
            raise RagbotAPIError(f"Path is not a regular file: {path}")
        size = path.stat().st_size
        if size == 0:
            raise RagbotAPIError(f"File is empty: {path}")
        if size > MAX_UPLOAD_BYTES:
            raise RagbotAPIError(
                f"File exceeds the 10 MB upload limit ({size} bytes): {path}",
                status_code=413,
                hint="The maximum supported upload size is 10 MB.",
            )

        payload = path.read_bytes()
        url = _build_url(self.base_url, "/api/documents")
        content_type, _ = mimetypes.guess_type(path.name)
        body, multipart_type = _encode_multipart_file(
            "file",
            path.name,
            content_type or "application/octet-stream",
            payload,
        )
        headers: dict[str, str] = {
            "Accept": "application/json",
            "Content-Type": multipart_type,
            "Content-Length": str(len(body)),
        }
        headers.update(self._auth_headers())
        req = urllib.request.Request(url, data=body, headers=headers, method="POST")
        return _send_request(req, base_url=self.base_url, timeout=self.timeout)

    def ingest_url(self, url: str) -> dict[str, Any]:
        """Ingest a web page or remote document URL via POST /api/documents/url."""
        clean_url = url.strip()
        if len(clean_url) < MIN_URL_LENGTH or len(clean_url) > MAX_URL_LENGTH:
            raise RagbotAPIError(
                f"url length must be between {MIN_URL_LENGTH} and {MAX_URL_LENGTH} characters "
                f"(got {len(clean_url)})."
            )
        parsed = urllib.parse.urlparse(clean_url)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise RagbotAPIError(
                f"Invalid URL: {clean_url!r}",
                hint="Provide an absolute http:// or https:// URL.",
            )
        return self._request_json("POST", "/api/documents/url", body={"url": clean_url})
