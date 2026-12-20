#!/usr/bin/env python3
"""Discovery CLI for Personagraph (RAGbot) health, documents, collections, people, models, and graph."""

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


def _format_health(data: dict[str, Any]) -> str:
    lines = [
        f"Status: {data.get('status', 'unknown')} (service: {data.get('service', 'personagraph-api')})"
    ]
    components = data.get("components") or {}
    for name, info in components.items():
        if isinstance(info, dict):
            status = info.get("status", "unknown")
            error = info.get("error")
            suffix = f" ({error})" if error else ""
            lines.append(f"- {name}: {status}{suffix}")
    return "\n".join(lines)


def _format_documents(items: list[dict[str, Any]]) -> str:
    if not items:
        return "No documents found."
    lines = [f"Documents ({len(items)}):"]
    for doc in items:
        people = ", ".join(doc.get("people") or []) or "none"
        lines.append(
            f"- {doc.get('filename', 'document')} | id={doc.get('id')} | "
            f"chunks={doc.get('chunk_count', 0)} | status={doc.get('index_status', 'unknown')} | "
            f"people={people}"
        )
    return "\n".join(lines)


def _format_collections(items: list[dict[str, Any]]) -> str:
    if not items:
        return "No collections found."
    lines = [f"Collections ({len(items)}):"]
    for col in items:
        doc_ids = col.get("document_ids") or []
        desc = f" — {col['description']}" if col.get("description") else ""
        lines.append(
            f"- {col.get('name', 'unnamed')} | id={col.get('id')} | "
            f"documents={len(doc_ids)}{desc}"
        )
    return "\n".join(lines)


def _format_people(items: list[dict[str, Any]]) -> str:
    if not items:
        return "No people/entities found."
    lines = [f"People ({len(items)}):"]
    for person in items:
        lines.append(
            f"- {person.get('name', '')} | mentions={person.get('mentions', 0)} | "
            f"documents={person.get('document_count', 0)}"
        )
    return "\n".join(lines)


def _format_models(data: dict[str, Any]) -> str:
    active_id = data.get("active_model_id", "unknown")
    models = data.get("models") or []
    lines = [f"Active model: {active_id}", f"Models ({len(models)}):"]
    for model in models:
        avail = "available" if model.get("available") else "unavailable"
        kind = "local" if model.get("is_local") else "cloud"
        lines.append(
            f"- {model.get('id')} | provider={model.get('provider')} | "
            f"model={model.get('model')} | {kind} | {avail}"
        )
    return "\n".join(lines)


def _format_graph(data: dict[str, Any]) -> str:
    nodes = data.get("nodes") or []
    edges = data.get("edges") or []
    lines = [f"Entity graph: {len(nodes)} nodes, {len(edges)} edges"]
    if nodes:
        node_preview = ", ".join(
            str(n.get("label") or n.get("name") or n.get("id")) for n in nodes[:25]
        )
        lines.append(f"Nodes (up to 25): {node_preview}")
    for edge in edges[:25]:
        src = edge.get("source") or edge.get("from") or ""
        dst = edge.get("target") or edge.get("to") or ""
        rel = edge.get("relation") or edge.get("label") or edge.get("type") or "related_to"
        lines.append(f"- {src} --[{rel}]--> {dst}")
    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    add_common_args(common)
    sub_common = argparse.ArgumentParser(add_help=False)
    add_common_args(sub_common, suppress_defaults=True)

    parser = argparse.ArgumentParser(
        description="Discover Personagraph (RAGbot) health, documents, collections, people, models, and entity graph.",
        parents=[common],
    )
    sub = parser.add_subparsers(dest="resource", required=True)

    sub.add_parser("health", parents=[sub_common], help="Check backend health (GET /api/health).")
    sub.add_parser("documents", parents=[sub_common], help="List uploaded documents (GET /api/documents).")
    sub.add_parser("collections", parents=[sub_common], help="List collections (GET /api/collections).")

    people_p = sub.add_parser("people", parents=[sub_common], help="List extracted people/entities (GET /api/people).")
    people_p.add_argument("--collection", default=None, help="Optional collection_id scope.")
    people_p.add_argument(
        "--document-id",
        action="append",
        default=None,
        help="Optional document_id scope (repeatable).",
    )

    sub.add_parser("models", parents=[sub_common], help="List available cloud and local models (GET /api/models).")

    graph_p = sub.add_parser("graph", parents=[sub_common], help="Fetch entity graph (GET /api/graph).")
    graph_p.add_argument("--person", default=None, help="Optional person name filter.")
    graph_p.add_argument("--collection", default=None, help="Optional collection_id scope.")
    graph_p.add_argument("--document-id", default=None, help="Optional document_id scope.")

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    try:
        if args.resource == "health":
            data = request_json(
                "GET",
                "/api/health",
                base_url=args.base_url,
                timeout=args.timeout,
                include_auth=False,
            )
            formatter = _format_health
        elif args.resource == "documents":
            data = request_json("GET", "/api/documents", base_url=args.base_url, timeout=args.timeout)
            formatter = _format_documents
        elif args.resource == "collections":
            data = request_json("GET", "/api/collections", base_url=args.base_url, timeout=args.timeout)
            formatter = _format_collections
        elif args.resource == "people":
            query: dict[str, Any] = {}
            if args.collection:
                query["collection_id"] = args.collection
            if args.document_id:
                query["document_id"] = args.document_id
            data = request_json(
                "GET",
                "/api/people",
                query=query or None,
                base_url=args.base_url,
                timeout=args.timeout,
            )
            formatter = _format_people
        elif args.resource == "models":
            data = request_json("GET", "/api/models", base_url=args.base_url, timeout=args.timeout)
            formatter = _format_models
        elif args.resource == "graph":
            query = {}
            if args.person:
                query["person"] = args.person
            if args.collection:
                query["collection_id"] = args.collection
            if args.document_id:
                query["document_id"] = args.document_id
            data = request_json(
                "GET",
                "/api/graph",
                query=query or None,
                base_url=args.base_url,
                timeout=args.timeout,
            )
            formatter = _format_graph
        else:
            parser.error(f"Unsupported resource: {args.resource}")
            return 2
    except RagbotAPIError as exc:
        return emit_error(exc)

    if args.json:
        print(json.dumps(data, indent=2))
    else:
        print(formatter(data))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
