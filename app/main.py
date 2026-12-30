# FastAPI application: POST /process (OpenWebUI external loader) + GET /health.
from __future__ import annotations

import hmac
import logging
import os
import time
from urllib.parse import unquote

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from app.config import Config
from app.errors import (
    AdapterError,
    bad_auth,
    empty_extraction,
    file_too_large,
    unsupported_extension,
)
from app.firecrawl import FirecrawlClient
from app.mapping import get_extension, is_supported, map_parse_response, stored_to_original

logger = logging.getLogger(__name__)


def create_app(config: Config | None = None) -> FastAPI:
    if config is None:
        config = Config.from_env()

    logging.basicConfig(
        level=getattr(logging, config.log_level.upper(), logging.INFO),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )

    app = FastAPI(title="fc-owui-bridge", docs_url=None, redoc_url=None)
    client = FirecrawlClient(config)
    app.state.config = config
    app.state.firecrawl = client

    @app.exception_handler(AdapterError)
    async def adapter_error_handler(request: Request, exc: AdapterError):  # noqa: ANN001
        return JSONResponse(status_code=exc.status_code, content=exc.to_json())

    @app.on_event("shutdown")
    async def _shutdown() -> None:  # pragma: no cover
        await client.aclose()

    @app.get("/health")
    async def health() -> JSONResponse:
        reachable = await client.healthy()
        return JSONResponse(
            status_code=200 if reachable else 503,
            content={
                "status": "ok" if reachable else "degraded",
                "firecrawl_reachable": reachable,
                "counters": {
                    "parse_ok": client.parse_ok,
                    "parse_error": client.parse_error,
                    "retries": client.retries,
                    "bytes_sent_to_firecrawl": client.bytes_sent_to_firecrawl,
                },
            },
        )

    # OpenWebUI sends PUT /process on current releases (some versions used
    # POST); accept both on the same handler. Spec 2.1 noted the contract has
    # changed between releases.
    @app.post("/process")
    @app.put("/process")
    async def process(request: Request):
        started = time.monotonic()
        file_id = ""
        original_filename = "unknown"
        status_code = 500
        mode = "error"
        nbytes = -1
        try:
            file_id, original_filename, content = await _read_request(request, config)
            nbytes = len(content)
            status_code, body, mode = await _run_pipeline(
                client, config, original_filename, content
            )
            return JSONResponse(status_code=status_code, content=body)
        except AdapterError as exc:
            status_code = exc.status_code
            return JSONResponse(status_code=exc.status_code, content=exc.to_json())
        finally:
            logger.info(
                "process: file_id=%s name=%s ext=%s bytes=%d latency_ms=%.0f mode=%s status=%d",
                file_id or "-",
                original_filename,
                get_extension(original_filename) or "-",
                nbytes,
                (time.monotonic() - started) * 1000,
                mode,
                status_code,
            )

    return app


async def _read_request(request: Request, config: Config) -> tuple[str, str, bytes]:
    # Extract (file_id, original_filename, bytes) from the OpenWebUI request.
    # Accepts multipart form uploads (current OpenWebUI) and raw bodies with an
    # X-Filename header (older versions / captured replays).
    _verify_auth(request, config)

    content_type = request.headers.get("content-type", "")
    file_id = ""
    stored_name = ""
    content = b""

    if content_type.startswith("multipart/form-data"):
        form = await request.form()
        for key in ("file", "file_id", "id", "filename", "file_name", "name"):
            if key in form:
                value = form[key]
                if hasattr(value, "read"):
                    if not content:
                        content = await value.read()
                        if not stored_name:
                            stored_name = getattr(value, "filename", "") or ""
                else:
                    text = str(value)
                    if key in ("file_id", "id"):
                        file_id = text
                    elif key in ("filename", "file_name", "name") and not stored_name:
                        stored_name = text
        if not content:
            # Some versions send other field names; take the first file part.
            for value in form.values():
                if hasattr(value, "read"):
                    content = await value.read()
                    if not stored_name:
                        stored_name = getattr(value, "filename", "") or ""
                    break
    else:
        content = await request.body()
        stored_name = unquote(request.headers.get("x-filename", ""))
        file_id = unquote(request.headers.get("x-file-id", ""))

    if not content:
        raise empty_extraction()

    return file_id, stored_to_original(stored_name), content


def _verify_auth(request: Request, config: Config) -> None:
    auth = request.headers.get("authorization", "")
    scheme, _, token = auth.partition(" ")
    if scheme.lower() != "bearer" or not hmac.compare_digest(
        token.strip(), config.adapter_api_key
    ):
        raise bad_auth()


async def _run_pipeline(client, config, original_filename, content):
    # Gate, call Firecrawl, map the response. Returns (status, body, mode).
    ext = get_extension(original_filename)
    if not is_supported(ext):
        raise unsupported_extension(ext)

    limit_bytes = config.max_file_size_mb * 1024 * 1024
    if len(content) > limit_bytes:
        raise file_too_large(len(content) / (1024 * 1024), config.max_file_size_mb)

    data = await client.parse(original_filename, content)
    documents, mode = map_parse_response(
        data, original_filename, pdf_per_page=config.pdf_per_page
    )

    body = documents[0] if len(documents) == 1 else documents
    return 200, body, mode


if os.environ.get("FC_OWUI_BRIDGE_DEFER_APP", "") != "1":
    # Module-level app for uvicorn app.main:app (config loaded from env at import;
    # startup fails fast if ADAPTER_API_KEY is missing or short - spec 6.1).
    app = create_app()
