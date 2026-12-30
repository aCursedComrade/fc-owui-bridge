"""Adapter error type and JSON error rendering (spec section 5).

All error bodies: {"error": {"code": ..., "message": "..."}} - OpenWebUI
displays the message verbatim in the upload error.
"""

from __future__ import annotations


class AdapterError(Exception):
    def __init__(self, status_code: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message

    def to_json(self) -> dict:
        return {"error": {"code": self.code, "message": self.message}}


# Common factory helpers -------------------------------------------------


def bad_auth() -> AdapterError:
    return AdapterError(401, "unauthorized", "Missing or invalid bearer token.")


def unsupported_extension(ext: str) -> AdapterError:
    return AdapterError(
        415,
        "unsupported_file_type",
        f"File type '{ext or '<unknown>'}' is not supported by Firecrawl /v2/parse. "
        "Ask your administrator to convert the document, or upload a supported "
        "format (html, htm, xhtml, pdf, docx, doc, docm, odt, ods, odp, rtf, "
        "xlsx, xls, xlsm, xlsb, pptx, ppt, pptm, epub, csv).",
    )


def file_too_large(size_mb: float, limit_mb: int) -> AdapterError:
    return AdapterError(
        413,
        "file_too_large",
        f"File is {size_mb:.1f} MB; the limit is {limit_mb} MB (Firecrawl's cap). "
        "Split the document into smaller parts and upload them separately.",
    )


def empty_extraction() -> AdapterError:
    return AdapterError(
        422,
        "empty_extraction",
        "The document produced no extractable text. Nothing was indexed.",
    )


def upstream_failure(message: str) -> AdapterError:
    return AdapterError(502, "upstream_error", f"Firecrawl parse failed: {message}")


def upstream_rate_limited() -> AdapterError:
    return AdapterError(
        503,
        "upstream_rate_limited",
        "Firecrawl is rate limited and retries were exhausted. Try again shortly.",
    )


def upstream_timeout(timeout_seconds: float) -> AdapterError:
    return AdapterError(
        504,
        "timeout",
        f"Firecrawl parse did not finish within {timeout_seconds:.0f}s.",
    )
