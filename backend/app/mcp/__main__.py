"""CLI entrypoint for running the Personagraph (RAGbot) MCP server."""

from __future__ import annotations

import argparse
import logging
import sys

from .client import DEFAULT_BASE_URL, DEFAULT_TIMEOUT, RagbotAPIError, RagbotClient
from .server import create_mcp_server


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="python -m app.mcp",
        description="Run the Personagraph (RAGbot) Model Context Protocol (MCP) server.",
    )
    parser.add_argument(
        "--base-url",
        default=None,
        help=f"Personagraph API base URL (default: $RAGBOT_API_URL or {DEFAULT_BASE_URL})",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=None,
        help=f"HTTP request timeout in seconds (default: $RAGBOT_TIMEOUT or {int(DEFAULT_TIMEOUT)})",
    )
    parser.add_argument(
        "--transport",
        choices=("stdio", "sse", "streamable-http"),
        default="stdio",
        help="MCP transport protocol (default: stdio).",
    )
    parser.add_argument(
        "--host",
        default="127.0.0.1",
        help="Bind host for sse/streamable-http transports (default: 127.0.0.1).",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=8001,
        help="Bind port for sse/streamable-http transports (default: 8001).",
    )
    parser.add_argument(
        "--log-level",
        choices=("DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"),
        default="WARNING",
        help="Log level written to stderr (default: WARNING).",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    # Keep stdout strictly reserved for JSON-RPC messages in stdio mode.
    logging.basicConfig(
        level=getattr(logging, args.log_level),
        stream=sys.stderr,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    try:
        client = RagbotClient(base_url=args.base_url, timeout=args.timeout)
        server = create_mcp_server(
            client,
            host=args.host,
            port=args.port,
            log_level=args.log_level,
        )
    except (ImportError, RagbotAPIError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    server.run(transport=args.transport)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
