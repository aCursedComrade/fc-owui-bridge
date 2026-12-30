"""Configuration loading and startup validation (spec section 4, 6.1)."""

from __future__ import annotations

import os
from dataclasses import dataclass

MIN_ADAPTER_KEY_LEN = 32


def _bool_env(value: str | None, default: bool) -> bool:
    if value is None or value.strip() == "":
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class Config:
    adapter_api_key: str
    firecrawl_api_key: str
    firecrawl_api_url: str = "https://api.firecrawl.dev"
    parse_timeout_seconds: float = 300.0
    max_file_size_mb: int = 50
    pdf_per_page: bool = True
    pdf_ocr: bool = True
    log_level: str = "info"

    @classmethod
    def from_env(cls, env: dict[str, str] | None = None) -> "Config":
        env = os.environ if env is None else env

        adapter_key = (env.get("ADAPTER_API_KEY") or "").strip()
        # Spec 6.1: refuse to start with a missing/short adapter key, because
        # OpenWebUI silently falls back to built-in loaders when its key is empty.
        if len(adapter_key) < MIN_ADAPTER_KEY_LEN:
            raise RuntimeError(
                "ADAPTER_API_KEY is unset or shorter than "
                f"{MIN_ADAPTER_KEY_LEN} characters. Generate one with "
                "`openssl rand -hex 32` and set it both here and in OpenWebUI "
                "(EXTERNAL_DOCUMENT_LOADER_API_KEY)."
            )

        firecrawl_key = (env.get("FIRECRAWL_API_KEY") or "").strip()
        if not firecrawl_key:
            raise RuntimeError("FIRECRAWL_API_KEY is required (fc-... key).")

        try:
            max_size_mb = int(env.get("MAX_FILE_SIZE_MB", "50"))
            timeout = float(env.get("PARSE_TIMEOUT_SECONDS", "300"))
        except ValueError as exc:
            raise RuntimeError(f"Invalid numeric env var: {exc}") from exc

        return cls(
            adapter_api_key=adapter_key,
            firecrawl_api_key=firecrawl_key,
            firecrawl_api_url=(env.get("FIRECRAWL_API_URL") or "https://api.firecrawl.dev")
            .strip()
            .rstrip("/"),
            parse_timeout_seconds=timeout,
            max_file_size_mb=max_size_mb,
            pdf_per_page=_bool_env(env.get("PDF_PER_PAGE"), True),
            pdf_ocr=_bool_env(env.get("PDF_OCR"), True),
            log_level=(env.get("LOG_LEVEL") or "info").strip().lower(),
        )
