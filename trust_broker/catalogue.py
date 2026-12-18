"""Tool catalogue: what each tool is, what it touches, and where data goes.

The harness needs facts about a tool that the tool cannot be trusted to state
about itself at call time: whether it writes, which external services receive
data when it runs, and whether its output comes from outside the institution.
Those facts live here, reviewed by people, next to the callable.
"""

from __future__ import annotations

import inspect
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

ToolHandler = Callable[..., Awaitable[Any]]


@dataclass(frozen=True)
class ToolSpec:
    name: str
    handler: ToolHandler
    description: str = ""
    writes: bool = False
    external_destinations: tuple[str, ...] = ()
    returns_external_content: bool = False
    data_classes: tuple[str, ...] = field(default=())

    def bind(self, arguments: dict[str, Any]) -> dict[str, Any]:
        """Match arguments to the handler's signature and fill in defaults.

        Raises:
            TypeError: If an argument is missing or not accepted by the tool.
        """
        bound = inspect.signature(self.handler).bind(**arguments)
        bound.apply_defaults()
        return dict(bound.arguments)


# External services the bundled tools send data to. An agent's approved intent
# must list a recipient before any tool that uses it may run.
OPENAI_EMBEDDINGS = "openai-embeddings"
DEEPSEEK_LLM = "deepseek-llm"
SEC_EDGAR = "sec-edgar"
YAHOO_FINANCE = "yahoo-finance"

_BUNDLED: dict[str, dict[str, Any]] = {
    "search_sec_filings": {
        "description": "Hybrid RAG search over ingested SEC filings",
        "external_destinations": (OPENAI_EMBEDDINGS, DEEPSEEK_LLM),
        "returns_external_content": True,
        "data_classes": ("public_filings", "user_query"),
    },
    "search_earnings_calls": {
        "description": "RAG search over earnings call transcripts",
        "external_destinations": (OPENAI_EMBEDDINGS, DEEPSEEK_LLM),
        "returns_external_content": True,
        "data_classes": ("public_filings", "user_query"),
    },
    "analyze_sentiment": {
        "description": "Financial sentiment analysis (FinBERT, or an LLM fallback)",
        "external_destinations": (DEEPSEEK_LLM,),
        "data_classes": ("caller_supplied_text",),
    },
    "get_technical_signals": {
        "description": "Technical indicators from market data",
        "external_destinations": (YAHOO_FINANCE,),
        "returns_external_content": True,
        "data_classes": ("market_data",),
    },
    "ingest_document": {
        "description": "Fetch an SEC filing and store it in the knowledge base",
        "writes": True,
        "external_destinations": (SEC_EDGAR, OPENAI_EMBEDDINGS),
        "data_classes": ("public_filings",),
    },
    "query_knowledge_base": {
        "description": "General RAG question over all ingested documents",
        "external_destinations": (OPENAI_EMBEDDINGS, DEEPSEEK_LLM),
        "returns_external_content": True,
        "data_classes": ("public_filings", "user_query"),
    },
    "check_hk_compliance": {
        "description": "Look up Hong Kong regulatory requirements in the local rules data",
        "data_classes": ("regulatory_rules",),
    },
    "search_hkex_filings": {
        "description": "HKEX announcements and filings (demo data in this release)",
        "data_classes": ("public_filings",),
    },
    "assess_cross_border_risk": {
        "description": "Cross-border regulatory risk factors from the local rules data",
        "data_classes": ("regulatory_rules",),
    },
}


def build_bundled_catalogue() -> dict[str, ToolSpec]:
    """Catalogue entries for the nine tools this server ships with."""
    from mcp_server import server

    return {
        name: ToolSpec(name=name, handler=getattr(server, name), **meta)
        for name, meta in _BUNDLED.items()
    }
