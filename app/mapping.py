"""Filename parsing, extension gate, and Firecrawl response mapping (spec 3)."""

from __future__ import annotations

import logging
from urllib.parse import unquote

logger = logging.getLogger(__name__)

ENGINE_TAG = "firecrawl-v2-parse"

# Extensions accepted by Firecrawl /v2/parse (spec 2.3).
SUPPORTED_EXTENSIONS: frozenset[str] = frozenset({
    ".html",
    ".htm",
    ".xhtml",
    ".pdf",
    ".docx",
    ".doc",
    ".docm",
    ".odt",
    ".ods",
    ".odp",
    ".rtf",
    ".xlsx",
    ".xls",
    ".xlsm",
    ".xlsb",
    ".pptx",
    ".ppt",
    ".pptm",
    ".epub",
    ".csv",
})


def stored_to_original(stored_name: str | None) -> str:
    """Turn OpenWebUI's stored name '<file id>_<original name>' into the original.

    The stored name may arrive URL-encoded. Only the first '_' (the id prefix
    separator) is stripped; underscores inside the original name are kept.
    """
    if not stored_name:
        return "unknown"
    name = unquote(stored_name.strip())
    if "_" in name:
        name = name.split("_", 1)[1]
    return name or "unknown"


def get_extension(filename: str) -> str:
    """Return the lowercased extension (including the dot), or ''."""
    dot = filename.rfind(".")
    if dot <= 0 or dot == len(filename) - 1:
        return ""
    return filename[dot:].lower()


def is_supported(ext: str) -> bool:
    return ext in SUPPORTED_EXTENSIONS


def _page_text(entry: dict) -> str:
    for key in ("markdown", "content", "text", "html"):
        value = entry.get(key)
        if isinstance(value, str) and value.strip():
            return value
    return ""


def _page_index(entry: dict, fallback: int) -> int:
    """Resolve a 0-based page index from whatever shape the page entry uses."""
    for key, one_based in (("page", False), ("pageNumber", True), ("index", False)):
        value = entry.get(key)
        if isinstance(value, (int, float)):
            return max(int(value) - (1 if one_based else 0), 0)
    return fallback


def _metadata_value(data: dict, *keys) -> int | None:
    metadata = data.get("metadata") or {}
    for key in keys:
        for source in (data, metadata):
            value = source.get(key)
            if isinstance(value, (int, float)) and value > 0:
                return int(value)
    return None


def map_parse_response(
    data: dict,
    original_filename: str,
    pdf_per_page: bool,
) -> tuple[list[dict], str]:
    """Map a Firecrawl /v2/parse `data` payload to OpenWebUI documents (spec 3.1).

    Returns (documents, mode) where mode is one of: page-split, single,
    single-fallback (PDF without per-page markdown).
    """
    whole_markdown = data.get("markdown") or ""
    pages = data.get("pages")

    is_pdf = original_filename.lower().endswith(".pdf")

    if pdf_per_page and is_pdf and isinstance(pages, list) and pages:
        docs: list[dict] = []
        for i, entry in enumerate(pages):
            if not isinstance(entry, dict):
                continue
            text = _page_text(entry)
            if not text:
                continue  # empty pages dropped (Firecrawl already does this)
            page_index = _page_index(entry, i)
            docs.append(
                {
                    "page_content": text.strip(),
                    "metadata": {
                        "page": page_index,
                        "page_label": str(page_index + 1),
                        "page_count": _metadata_value(data, "pageCount", "number_of_pages") or len(docs) + 1,
                        "source": original_filename,
                        "engine": ENGINE_TAG,
                    },
                }
            )
        if docs:
            # page_count must survive even if the last entry was an empty page.
            total = _metadata_value(data, "pageCount", "number_of_pages") or len(docs)
            for doc in docs:
                doc["metadata"]["page_count"] = total
            return docs, "page-split"
        logger.warning(
            "per-page markdown present but all pages empty for %s", original_filename
        )

    # Non-PDF formats, or PDF without usable per-page markdown: single entry.
    if not whole_markdown.strip():
        from app.errors import empty_extraction

        raise empty_extraction()

    metadata = {"source": original_filename, "engine": ENGINE_TAG}
    if is_pdf:
        logger.warning(
            "per-page markdown unavailable for %s; emitting single document "
            "without page numbers",
            original_filename,
        )
        page_count = _metadata_value(data, "pageCount", "number_of_pages")
        if page_count:
            metadata["page_count"] = page_count
        return [{"page_content": whole_markdown.strip(), "metadata": metadata}], "single-fallback"

    return [{"page_content": whole_markdown.strip(), "metadata": metadata}], "single"
