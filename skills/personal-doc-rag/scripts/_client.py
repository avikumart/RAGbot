"""Zero-dependency HTTP and optional HMAC auth client for Personagraph (RAGbot)."""

from __future__ import annotations

import hashlib
import hmac
import json
import mimetypes
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any
from uuid import uuid4

DEFAULT_BASE_URL = "http://localhost:8000"
DEFAULT_TIMEOUT = 60.0
OWNER_PREFIX = "personagraph-owner:v1:"


class RagbotAPIError(RuntimeError):
    """Structured error raised when a RAGbot backend request fails."""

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


def get_base_url(override: str | None = None) -> str:
    """Resolve the Personagraph backend base URL."""
    raw = (override or os.getenv("RAGBOT_API_URL") or DEFAULT_BASE_URL).strip()
    return raw.rstrip("/")


def opaque_owner_id(identity: str) -> str:
    """Compute the SHA-256 owner header matching backend/app/main.py."""
    return hashlib.sha256(f"{OWNER_PREFIX}{identity}".encode("utf-8")).hexdigest()


def build_auth_headers(
    *,
    auth_secret: str | None = None,
    owner_identity: str | None = None,
    timestamp: int | None = None,
) -> dict[str, str]:
    """Build optional HMAC proxy headers when AUTH_PROXY_SECRET is configured."""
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
            "ragbot_list.py before retrying."
        )
    if status_code == 409:
        return (
            "The document library is empty. Ingest a file or URL first with "
            "ragbot_ingest.py."
        )
    if status_code == 413:
        return "The maximum supported upload size is 10 MB."
    if status_code == 422:
        return "Check request parameters and supported file formats (PDF, DOCX, TXT, MD, CSV, XLSX, HTML)."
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
        detail = _extract_error_detail(raw_err) or exc.reason or f"HTTP {exc.code}"
        raise RagbotAPIError(
            f"HTTP {exc.code} from {req.full_url}: {detail}",
            status_code=exc.code,
            detail=detail,
            hint=_hint_for_status(exc.code),
        ) from exc
    except urllib.error.URLError as exc:
        reason = getattr(exc, "reason", exc)
        raise RagbotAPIError(
            f"Could not connect to Personagraph backend at {base_url}: {reason}",
            hint=(
                "Confirm the backend is running (default http://localhost:8000) "
                "or set RAGBOT_API_URL."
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


def request_json(
    method: str,
    path: str,
    *,
    query: dict[str, Any] | list[tuple[str, Any]] | None = None,
    body: dict[str, Any] | None = None,
    base_url: str | None = None,
    timeout: float = DEFAULT_TIMEOUT,
    include_auth: bool = True,
) -> Any:
    """Send a JSON HTTP request to the Personagraph backend."""
    resolved_base = get_base_url(base_url)
    url = _build_url(resolved_base, path, query)
    headers: dict[str, str] = {"Accept": "application/json"}
    if include_auth:
        headers.update(build_auth_headers())

    data: bytes | None = None
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"

    req = urllib.request.Request(url, data=data, headers=headers, method=method.upper())
    return _send_request(req, base_url=resolved_base, timeout=timeout)


def _encode_multipart_file(field_name: str, filename: str, content_type: str, payload: bytes) -> tuple[bytes, str]:
    boundary = f"ragbot-{uuid4().hex}"
    safe_name = filename.replace("\\", "_").replace('"', "_").replace("\r", "").replace("\n", "")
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


def upload_file(
    file_path: str | Path,
    *,
    base_url: str | None = None,
    timeout: float = DEFAULT_TIMEOUT,
) -> Any:
    """Upload a local document to POST /api/documents as multipart/form-data."""
    path = Path(file_path).expanduser()
    if not path.exists():
        raise RagbotAPIError(f"File not found: {path}")
    if not path.is_file():
        raise RagbotAPIError(f"Path is not a regular file: {path}")

    payload = path.read_bytes()
    if not payload:
        raise RagbotAPIError(f"File is empty: {path}")

    resolved_base = get_base_url(base_url)
    url = _build_url(resolved_base, "/api/documents")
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
    headers.update(build_auth_headers())
    req = urllib.request.Request(url, data=body, headers=headers, method="POST")
    return _send_request(req, base_url=resolved_base, timeout=timeout)


def emit_error(exc: RagbotAPIError) -> int:
    """Print a concise error message (with optional remediation hint) to stderr."""
    print(f"Error: {exc}", file=sys.stderr)
    if exc.hint:
        print(f"Hint: {exc.hint}", file=sys.stderr)
    return 1


def add_common_args(parser: Any, *, suppress_defaults: bool = False) -> None:
    """Register standard --base-url, --timeout, and --json flags."""
    if suppress_defaults:
        parser.add_argument(
            "--base-url",
            default=argparse_suppress(),
            help=f"Personagraph API base URL (default: $RAGBOT_API_URL or {DEFAULT_BASE_URL})",
        )
        parser.add_argument(
            "--timeout",
            type=float,
            default=argparse_suppress(),
            help=f"HTTP request timeout in seconds (default: {int(DEFAULT_TIMEOUT)})",
        )
        parser.add_argument(
            "--json",
            action="store_true",
            default=argparse_suppress(),
            help="Output raw JSON response instead of formatted text.",
        )
        return
    parser.add_argument(
        "--base-url",
        default=None,
        help=f"Personagraph API base URL (default: $RAGBOT_API_URL or {DEFAULT_BASE_URL})",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=DEFAULT_TIMEOUT,
        help=f"HTTP request timeout in seconds (default: {int(DEFAULT_TIMEOUT)})",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Output raw JSON response instead of formatted text.",
    )


def argparse_suppress() -> Any:
    import argparse

    return argparse.SUPPRESS
