#!/usr/bin/env python3
"""Query Personagraph (RAGbot) via POST /api/chat and print grounded, cited answers."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from _client import RagbotAPIError, add_common_args, emit_error, request_json  # noqa: E402


def _validate_top_k(raw: str) -> int:
    try:
        value = int(raw)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("top-k must be an integer between 1 and 8.") from exc
    if not 1 <= value <= 8:
        raise argparse.ArgumentTypeError("top-k must be between 1 and 8.")
    return value


def build_payload(args: argparse.Namespace) -> dict[str, Any]:
    message = args.message.strip()
    if len(message) < 2 or len(message) > 2000:
        raise RagbotAPIError(
            f"Query message length must be between 2 and 2000 characters (got {len(message)})."
        )
    payload: dict[str, Any] = {
        "message": message,
        "top_k": args.top_k,
        "stream": False,
    }
    if args.person:
        payload["person"] = args.person
    if args.collection:
        payload["collection_id"] = args.collection
    if args.document_id:
        payload["document_ids"] = args.document_id
    if args.model:
        payload["model"] = args.model
    if args.provider:
        payload["provider"] = args.provider
    if args.session_id:
        payload["session_id"] = args.session_id
    if args.client_message_id:
        payload["client_message_id"] = args.client_message_id
    return payload


def format_chat_response(data: dict[str, Any]) -> str:
    answer = (data.get("answer") or "").strip()
    mode = data.get("mode", "unknown")
    retrieval_mode = data.get("retrieval_mode", "unknown")
    session_id = data.get("session_id")
    sources = data.get("sources") or []

    lines: list[str] = [answer or "(No answer returned.)", ""]
    meta_parts = [f"mode={mode}", f"retrieval={retrieval_mode}"]
    if session_id:
        meta_parts.append(f"session_id={session_id}")
    lines.append(f"_Metadata: {', '.join(meta_parts)}_")

    lines.append("")
    if not sources:
        lines.append("### Sources")
        lines.append("No supporting document excerpts were returned.")
        return "\n".join(lines)

    lines.append("### Sources")
    for src in sources:
        idx = src.get("index", "?")
        filename = src.get("filename", "document")
        page = src.get("page")
        page_label = f", p.{page}" if page is not None else ""
        score = src.get("score")
        score_label = f" (score: {score})" if score is not None else ""
        doc_id = src.get("document_id", "")
        id_label = f" [{doc_id}]" if doc_id else ""
        excerpt = " ".join(str(src.get("excerpt") or "").split())
        if len(excerpt) > 280:
            excerpt = f"{excerpt[:277]}..."
        lines.append(f"- [{idx}] **{filename}**{page_label}{score_label}{id_label}: {excerpt}")
    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Query Personagraph (RAGbot) documents with bracketed citations (POST /api/chat)."
    )
    parser.add_argument("message", help="Question to ask (2–2000 characters).")
    parser.add_argument("--person", default=None, help="Optional person/entity filter.")
    parser.add_argument("--collection", default=None, help="Optional collection_id scope.")
    parser.add_argument(
        "--document-id",
        action="append",
        default=None,
        help="Optional document_id scope (repeatable).",
    )
    parser.add_argument("--model", default=None, help="Optional model override (e.g. gpt-4o-mini or provider:model).")
    parser.add_argument("--provider", default=None, help="Optional LLM provider override (e.g. openai, ollama, cerebras).")
    parser.add_argument(
        "--top-k",
        type=_validate_top_k,
        default=4,
        help="Number of retrieved sources (1–8, default: 4).",
    )
    parser.add_argument("--session-id", default=None, help="Optional existing chat session_id for follow-ups.")
    parser.add_argument("--client-message-id", default=None, help="Optional idempotency key (8–128 chars).")
    add_common_args(parser)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    try:
        payload = build_payload(args)
        data = request_json(
            "POST",
            "/api/chat",
            body=payload,
            base_url=args.base_url,
            timeout=args.timeout,
        )
    except RagbotAPIError as exc:
        return emit_error(exc)

    if args.json:
        print(json.dumps(data, indent=2))
    else:
        print(format_chat_response(data))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
