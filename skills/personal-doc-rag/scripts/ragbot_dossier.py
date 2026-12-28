#!/usr/bin/env python3
"""Fetch entity timelines (GET) and generate persona dossiers (POST) from Personagraph."""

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

from _client import RagbotAPIError, add_common_args, emit_error, request_json  # noqa: E402


def _format_timeline(name: str, events: list[dict[str, Any]]) -> str:
    if not events:
        return f"No timeline milestones found for '{name}'."
    lines = [f"### Timeline: {name} ({len(events)} events)"]
    for ev in events:
        date = ev.get("event_date") or "undated"
        filename = ev.get("filename", "document")
        page = ev.get("page")
        page_label = f", p.{page}" if page is not None else ""
        text = " ".join(str(ev.get("event_text") or "").split())
        lines.append(f"- **{date}** — {text} ({filename}{page_label})")
    return "\n".join(lines)


def _format_dossier(data: dict[str, Any]) -> str:
    markdown = data.get("markdown")
    if isinstance(markdown, str) and markdown.strip():
        return markdown.strip()
    entity = data.get("entity_name", "Unknown")
    summary = data.get("executive_summary", "")
    lines = [f"# Executive Briefing: {entity}", "", summary]
    for section in data.get("sections") or []:
        lines.extend(["", f"## {section.get('title', section.get('id', 'Section'))}", str(section.get("content", ""))])
    return "\n".join(lines).strip()


def build_parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    add_common_args(common)
    sub_common = argparse.ArgumentParser(add_help=False)
    add_common_args(sub_common, suppress_defaults=True)

    parser = argparse.ArgumentParser(
        description="Retrieve entity timelines and persona dossiers from Personagraph (RAGbot).",
        parents=[common],
    )
    sub = parser.add_subparsers(dest="command", required=True)

    dossier_p = sub.add_parser(
        "dossier",
        parents=[sub_common],
        help="Generate a grounded executive dossier (POST /api/people/{name}/dossier).",
    )
    dossier_p.add_argument("name", help="Person or entity name.")
    dossier_p.add_argument("--collection", default=None, help="Optional collection_id scope.")
    dossier_p.add_argument(
        "--document-id",
        action="append",
        default=None,
        help="Optional document_id scope (repeatable).",
    )

    timeline_p = sub.add_parser(
        "timeline",
        parents=[sub_common],
        help="Fetch chronological milestone timeline (GET /api/people/{name}/timeline).",
    )
    timeline_p.add_argument("name", help="Person or entity name.")
    timeline_p.add_argument("--collection", default=None, help="Optional collection_id scope.")
    timeline_p.add_argument("--document-id", default=None, help="Optional document_id scope.")

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    clean_name = args.name.strip()
    if not clean_name:
        return emit_error(RagbotAPIError("Person name cannot be empty."))
    encoded_name = urllib.parse.quote(clean_name, safe="")

    try:
        if args.command == "dossier":
            body: dict[str, Any] = {}
            if args.collection:
                body["collection_id"] = args.collection
            if args.document_id:
                if len(args.document_id) == 1:
                    body["document_id"] = args.document_id[0]
                body["document_ids"] = args.document_id
            data = request_json(
                "POST",
                f"/api/people/{encoded_name}/dossier",
                body=body,
                base_url=args.base_url,
                timeout=args.timeout,
            )
            if args.json:
                print(json.dumps(data, indent=2))
            else:
                print(_format_dossier(data))
        elif args.command == "timeline":
            query: dict[str, Any] = {}
            if args.collection:
                query["collection_id"] = args.collection
            if args.document_id:
                query["document_id"] = args.document_id
            data = request_json(
                "GET",
                f"/api/people/{encoded_name}/timeline",
                query=query or None,
                base_url=args.base_url,
                timeout=args.timeout,
            )
            if args.json:
                print(json.dumps(data, indent=2))
            else:
                print(_format_timeline(clean_name, data))
        else:
            parser.error(f"Unsupported command: {args.command}")
            return 2
    except RagbotAPIError as exc:
        return emit_error(exc)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
