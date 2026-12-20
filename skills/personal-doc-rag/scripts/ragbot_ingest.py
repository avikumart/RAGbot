#!/usr/bin/env python3
"""Ingest local files (POST /api/documents) or web URLs (POST /api/documents/url) into Personagraph."""

from __future__ import annotations

import argparse
import json
import sys
import urllib.parse
from pathlib import Path
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from _client import RagbotAPIError, add_common_args, emit_error, request_json, upload_file  # noqa: E402


def _validate_url(raw_url: str) -> str:
    url = raw_url.strip()
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise RagbotAPIError(f"Invalid URL (expected http:// or https://): {raw_url}")
    if len(url) < 3 or len(url) > 2048:
        raise RagbotAPIError("URL length must be between 3 and 2048 characters.")
    return url


def format_document_record(doc: dict[str, Any]) -> str:
    people = ", ".join(doc.get("people") or []) or "none"
    lines = [
        f"Ingested: {doc.get('filename', 'document')}",
        f"- id: {doc.get('id')}",
        f"- chunks: {doc.get('chunk_count', 0)}",
        f"- size_bytes: {doc.get('size_bytes', 0)}",
        f"- index_status: {doc.get('index_status', 'unknown')}",
        f"- people: {people}",
    ]
    if doc.get("index_error"):
        lines.append(f"- index_error: {doc['index_error']}")
    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    add_common_args(common)
    sub_common = argparse.ArgumentParser(add_help=False)
    add_common_args(sub_common, suppress_defaults=True)

    parser = argparse.ArgumentParser(
        description="Ingest local files or web pages into Personagraph (RAGbot).",
        parents=[common],
    )
    sub = parser.add_subparsers(dest="source_type", required=True)

    file_p = sub.add_parser(
        "file",
        parents=[sub_common],
        help="Upload a local document (PDF, DOCX, TXT, MD, CSV, XLSX, HTML; max 10 MB).",
    )
    file_p.add_argument("path", help="Path to local file to upload.")

    url_p = sub.add_parser(
        "url",
        parents=[sub_common],
        help="Fetch and ingest a web page or supported document URL.",
    )
    url_p.add_argument("url", help="HTTP/HTTPS URL to ingest.")

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    try:
        if args.source_type == "file":
            data = upload_file(
                args.path,
                base_url=args.base_url,
                timeout=args.timeout,
            )
        elif args.source_type == "url":
            clean_url = _validate_url(args.url)
            data = request_json(
                "POST",
                "/api/documents/url",
                body={"url": clean_url},
                base_url=args.base_url,
                timeout=args.timeout,
            )
        else:
            parser.error(f"Unsupported subcommand: {args.source_type}")
            return 2
    except RagbotAPIError as exc:
        return emit_error(exc)

    if args.json:
        print(json.dumps(data, indent=2))
    else:
        print(format_document_record(data))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
