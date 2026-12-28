"""FastMCP server exposing Personagraph (RAGbot) capabilities over MCP."""

from __future__ import annotations

from typing import Any

from .client import RagbotAPIError, RagbotClient

SERVER_NAME = "personagraph"
SERVER_INSTRUCTIONS = (
    "Access the user's Personagraph (RAGbot) knowledge base using hybrid retrieval "
    "(BM25 + Qdrant vectors + GraphRAG), entity dossiers, timelines, and document ingestion. "
    "Workflow: call health_check if readiness is uncertain, and call list_collections, "
    "list_documents, list_people, or list_available_models before passing scoped IDs or "
    "names. Always preserve bracketed citations ([1], [2]) with filename and page "
    "provenance returned by query_documents. Never fabricate facts when retrieved sources "
    "are empty or insufficient. Ask the user for confirmation before calling ingest_document "
    "on sensitive local files."
)


def _import_fastmcp() -> tuple[Any, Any]:
    try:
        from mcp.server.fastmcp import FastMCP
        from mcp.server.fastmcp.exceptions import ToolError
    except ImportError as exc:
        raise ImportError(
            "The official Python 'mcp' package is required to run the Personagraph MCP server. "
            "Install it with `pip install -r backend/requirements-mcp.txt` or run via "
            "`uv run --with 'mcp>=1.2.0,<2.0.0' python -m app.mcp`."
        ) from exc
    return FastMCP, ToolError


def create_mcp_server(
    client: RagbotClient | None = None,
    *,
    host: str = "127.0.0.1",
    port: int = 8001,
    log_level: str = "WARNING",
) -> Any:
    """Create and configure a FastMCP server bound to a Personagraph HTTP client."""
    FastMCP, ToolError = _import_fastmcp()
    api = client or RagbotClient()

    mcp = FastMCP(
        name=SERVER_NAME,
        instructions=SERVER_INSTRUCTIONS,
        host=host,
        port=port,
        log_level=log_level,
    )

    def _call(fn: Any, *args: Any, **kwargs: Any) -> Any:
        try:
            return fn(*args, **kwargs)
        except RagbotAPIError as exc:
            raise ToolError(exc.format_message()) from exc

    @mcp.tool()
    def health_check() -> dict[str, Any]:
        """Check Personagraph backend, database, embedding, and Qdrant health (GET /api/health)."""
        return _call(api.health_check)

    @mcp.tool()
    def query_documents(
        message: str,
        person: str | None = None,
        collection_id: str | None = None,
        document_ids: list[str] | None = None,
        model: str | None = None,
        provider: str | None = None,
        top_k: int = 4,
        session_id: str | None = None,
        client_message_id: str | None = None,
    ) -> dict[str, Any]:
        """Ask a grounded question over indexed documents with bracketed citations ([1], [2]).

        Uses Personagraph hybrid retrieval (BM25 + Qdrant vectors + reranking + GraphRAG)
        via POST /api/chat with stream=false.

        Args:
            message: Question to ask (2 to 2000 characters).
            person: Optional person name to scope/boost retrieval.
            collection_id: Optional collection ID from list_collections.
            document_ids: Optional list of document IDs from list_documents.
            model: Optional LLM model override from list_available_models.
            provider: Optional LLM provider override (e.g. cerebras, openai, ollama, gemini, anthropic, groq).
            top_k: Number of source chunks to retrieve (1 to 8, default 4).
            session_id: Optional existing conversation session ID for multi-turn context.
            client_message_id: Optional idempotency key (8 to 128 characters).
        """
        return _call(
            api.query_documents,
            message,
            person=person,
            collection_id=collection_id,
            document_ids=document_ids,
            model=model,
            provider=provider,
            top_k=top_k,
            session_id=session_id,
            client_message_id=client_message_id,
        )

    @mcp.tool()
    def ingest_document(file_path: str) -> dict[str, Any]:
        """Upload and index a local document file into Personagraph (POST /api/documents).

        Supported formats: PDF, DOCX, TXT, MD, CSV, XLSX, HTML (up to 10 MB).
        Ask the user for confirmation before ingesting sensitive local files.

        Args:
            file_path: Absolute or user-relative path to the local file to upload.
        """
        return _call(api.ingest_document, file_path)

    @mcp.tool()
    def ingest_url(url: str) -> dict[str, Any]:
        """Fetch, extract, and index a web page or remote document URL (POST /api/documents/url).

        Args:
            url: Absolute http:// or https:// URL (3 to 2048 characters).
        """
        return _call(api.ingest_url, url)

    @mcp.tool()
    def get_person_dossier(
        person_name: str,
        collection_id: str | None = None,
        document_ids: list[str] | None = None,
    ) -> dict[str, Any]:
        """Generate a structured dossier and executive briefing for a person (POST /api/people/{name}/dossier).

        Args:
            person_name: Exact or partial person name (discover via list_people first).
            collection_id: Optional collection ID to scope evidence.
            document_ids: Optional list of document IDs to scope evidence.
        """
        return _call(
            api.get_person_dossier,
            person_name,
            collection_id=collection_id,
            document_ids=document_ids,
        )

    @mcp.tool()
    def get_person_timeline(
        person_name: str,
        collection_id: str | None = None,
        document_id: str | None = None,
    ) -> list[dict[str, Any]]:
        """Retrieve chronological milestones for a person (GET /api/people/{name}/timeline).

        Args:
            person_name: Person name (discover via list_people first).
            collection_id: Optional collection ID to scope milestones.
            document_id: Optional document ID to scope milestones.
        """
        return _call(
            api.get_person_timeline,
            person_name,
            collection_id=collection_id,
            document_id=document_id,
        )

    @mcp.tool()
    def list_available_models() -> dict[str, Any]:
        """List configured cloud and auto-discovered local LLM models (GET /api/models)."""
        return _call(api.list_available_models)

    @mcp.tool()
    def list_collections() -> list[dict[str, Any]]:
        """List document collections available for scoped queries (GET /api/collections)."""
        return _call(api.list_collections)

    @mcp.tool()
    def list_people(
        collection_id: str | None = None,
        document_ids: list[str] | None = None,
    ) -> list[dict[str, Any]]:
        """List people/entities extracted from indexed documents (GET /api/people).

        Args:
            collection_id: Optional collection ID to filter extracted people.
            document_ids: Optional list of document IDs to filter extracted people.
        """
        return _call(
            api.list_people,
            collection_id=collection_id,
            document_ids=document_ids,
        )

    @mcp.tool()
    def list_documents() -> list[dict[str, Any]]:
        """List ingested documents along with indexing status and detected people (GET /api/documents)."""
        return _call(api.list_documents)

    @mcp.tool()
    def get_entity_graph(
        person: str | None = None,
        collection_id: str | None = None,
        document_id: str | None = None,
    ) -> dict[str, Any]:
        """Retrieve entity relationship graph nodes and edges (GET /api/graph).

        Args:
            person: Optional person name to center the subgraph around.
            collection_id: Optional collection ID to scope the graph.
            document_id: Optional document ID to scope the graph.
        """
        return _call(
            api.get_entity_graph,
            person=person,
            collection_id=collection_id,
            document_id=document_id,
        )

    return mcp
