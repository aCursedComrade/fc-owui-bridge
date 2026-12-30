# Firecrawl /v2/parse client with retries and error mapping (spec 2.3, 5).
from __future__ import annotations

import asyncio
import json
import logging
import time
from typing import Awaitable, Callable

import httpx

from app.config import Config
from app.errors import AdapterError
from app.mapping import get_extension

logger = logging.getLogger(__name__)

# Backoff schedules (seconds) per retry policy in spec section 5.
RETRY_BACKOFF_429 = (2.0, 8.0)  # 2 retries after the initial attempt
RETRY_BACKOFF_5XX = (2.0,)  # 1 retry
HEALTH_CACHE_SECONDS = 60.0


class FirecrawlClient:
    def __init__(self, config: Config, http_client: httpx.AsyncClient | None = None) -> None:
        self._config = config
        self._client = http_client
        self._health_cache: tuple[float, bool] | None = None
        # Counters (spec section 7).
        self.parse_ok = 0
        self.parse_error: dict[str, int] = {}
        self.retries = 0
        self.bytes_sent_to_firecrawl = 0

    async def _get_client(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(
                base_url=self._config.firecrawl_api_url,
                headers={"Authorization": f"Bearer {self._config.firecrawl_api_key}"},
                timeout=httpx.Timeout(self._config.parse_timeout_seconds),
            )
        return self._client

    async def aclose(self) -> None:
        if self._client is not None:
            await self._client.aclose()

    def parse_options(self, original_filename: str) -> dict:
        # Multipart options JSON for /v2/parse.
        options: dict = {"formats": [{"type": "markdown"}]}
        if get_extension(original_filename) == ".pdf":
            pdf_parser: dict = {"type": "pdf"}
            if self._config.pdf_ocr:
                pdf_parser["mode"] = "ocr"
            if self._config.pdf_per_page:
                pdf_parser["pages"] = True
            options["parsers"] = [pdf_parser]
        return options

    async def parse(
        self,
        original_filename: str,
        content: bytes,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> dict:
        # POST the file to Firecrawl /v2/parse and return the data object.
        # Raises AdapterError per spec section 5 on failure.
        client = await self._get_client()
        options = self.parse_options(original_filename)
        url = "/v2/parse"
        attempts_429 = 0
        attempts_5xx = 0

        while True:
            started = time.monotonic()
            try:
                response = await client.post(
                    url,
                    files={
                        "file": (original_filename, content, "application/octet-stream"),
                    },
                    data={"options": json.dumps(options)},
                )
            except httpx.TimeoutException as exc:
                from app.errors import upstream_timeout

                self._record_error("timeout")
                raise upstream_timeout(self._config.parse_timeout_seconds) from exc
            except httpx.HTTPError as exc:
                self._record_error("connection")
                logger.warning("Firecrawl connection error: %s", exc)
                raise AdapterError(
                    502,
                    "upstream_error",
                    f"Could not reach Firecrawl: {exc.__class__.__name__}.",
                ) from exc

            latency_ms = (time.monotonic() - started) * 1000
            status = response.status_code

            if 200 <= status < 300:
                payload = _safe_json(response)
                data = payload.get("data") if isinstance(payload, dict) else None
                if not isinstance(data, dict):
                    self._record_error("bad_payload")
                    raise AdapterError(
                        502,
                        "upstream_error",
                        "Firecrawl returned an unexpected response shape.",
                    )
                self.parse_ok += 1
                self.bytes_sent_to_firecrawl += len(content)
                logger.info(
                    "firecrawl parse ok: file=%s bytes=%d latency_ms=%.0f",
                    original_filename,
                    len(content),
                    latency_ms,
                )
                return data

            if status == 429:
                if attempts_429 < len(RETRY_BACKOFF_429):
                    delay = RETRY_BACKOFF_429[attempts_429]
                    attempts_429 += 1
                    self.retries += 1
                    logger.warning(
                        "firecrawl 429, retry %d in %.0fs (file=%s)",
                        attempts_429, delay, original_filename,
                    )
                    await sleep(delay)
                    continue
                self._record_error("rate_limited")
                from app.errors import upstream_rate_limited

                raise upstream_rate_limited()

            if status >= 500:
                if attempts_5xx < len(RETRY_BACKOFF_5XX):
                    delay = RETRY_BACKOFF_5XX[attempts_5xx]
                    attempts_5xx += 1
                    self.retries += 1
                    logger.warning(
                        "firecrawl %d, retry %d in %.0fs (file=%s)",
                        status, attempts_5xx, delay, original_filename,
                    )
                    await sleep(delay)
                    continue
                self._record_error("upstream_5xx")
                raise _upstream_status_error(status, response)

            # Any other non-2xx (400/401/403/413/415/422 from Firecrawl itself).
            self._record_error(f"upstream_{status}")
            raise _upstream_status_error(status, response)

    async def healthy(self) -> bool:
        # Cheap reachability check for GET /health, cached 60s (spec 7).
        now = time.monotonic()
        if self._health_cache and now - self._health_cache[0] < HEALTH_CACHE_SECONDS:
            return self._health_cache[1]
        reachable = False
        try:
            client = await self._get_client()
            response = await client.get("/v2/parse/formats", timeout=10.0)
            reachable = response.status_code < 500
        except httpx.HTTPError:
            reachable = False
        self._health_cache = (now, reachable)
        return reachable

    def _record_error(self, reason: str) -> None:
        self.parse_error[reason] = self.parse_error.get(reason, 0) + 1


def _safe_json(response: httpx.Response) -> dict:
    try:
        payload = response.json()
    except Exception:  # noqa: BLE001 - non-JSON upstream bodies
        return {}
    return payload if isinstance(payload, dict) else {}


def _upstream_status_error(status: int, response: httpx.Response) -> AdapterError:
    payload = _safe_json(response)
    message = payload.get("error")
    if isinstance(message, dict):
        message = message.get("message") or json.dumps(message)
    message = str(message) if message else f"HTTP {status}"
    code = "upstream_error" if status >= 500 else f"upstream_{status}"
    return AdapterError(502, code, f"Firecrawl rejected the request: {message}")
