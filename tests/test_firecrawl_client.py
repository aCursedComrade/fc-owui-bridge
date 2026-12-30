# Unit tests for the Firecrawl client: retry policy, timeout, error mapping (spec 5).
import httpx
import pytest

from app.config import Config
from app.errors import AdapterError
from app.firecrawl import FirecrawlClient

KEY = "a" * 32


@pytest.fixture()
def config():
    return Config(adapter_api_key=KEY, firecrawl_api_key="fc-test")


def make_client(config, responses):
    """responses: list of httpx.Response or Exception to raise, in order."""
    queue = list(responses)

    def handler(request):
        item = queue.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    transport = httpx.MockTransport(handler)
    client = httpx.AsyncClient(transport=transport, base_url=config.firecrawl_api_url)
    return FirecrawlClient(config, http_client=client), queue


OK_BODY = {"success": True, "data": {"markdown": "hello"}}


class RecordSleep:
    def __init__(self):
        self.delays = []

    async def __call__(self, delay):
        self.delays.append(delay)


@pytest.mark.asyncio
async def test_success_returns_data(config):
    fc, _ = make_client(config, [httpx.Response(200, json=OK_BODY)])
    sleep = RecordSleep()
    data = await fc.parse("doc.pdf", b"bytes", sleep=sleep)
    assert data == OK_BODY["data"]
    assert fc.parse_ok == 1
    assert fc.bytes_sent_to_firecrawl == 5
    assert sleep.delays == []


@pytest.mark.asyncio
async def test_429_retries_twice_with_backoff_then_succeeds(config):
    fc, _ = make_client(
        config,
        [
            httpx.Response(429, json={"error": "rate limited"}),
            httpx.Response(429, json={"error": "rate limited"}),
            httpx.Response(200, json=OK_BODY),
        ],
    )
    sleep = RecordSleep()
    await fc.parse("doc.pdf", b"bytes", sleep=sleep)
    assert sleep.delays == [2.0, 8.0]
    assert fc.retries == 2


@pytest.mark.asyncio
async def test_429_exhausted_raises_503(config):
    fc, _ = make_client(
        config,
        [httpx.Response(429)] * 3,
    )
    sleep = RecordSleep()
    with pytest.raises(AdapterError) as excinfo:
        await fc.parse("doc.pdf", b"bytes", sleep=sleep)
    assert excinfo.value.status_code == 503


@pytest.mark.asyncio
async def test_5xx_retries_once_then_succeeds(config):
    fc, _ = make_client(
        config,
        [httpx.Response(502, json={"error": "bad gateway"}), httpx.Response(200, json=OK_BODY)],
    )
    sleep = RecordSleep()
    await fc.parse("doc.pdf", b"bytes", sleep=sleep)
    assert sleep.delays == [2.0]
    assert fc.retries == 1


@pytest.mark.asyncio
async def test_5xx_exhausted_raises_502(config):
    fc, _ = make_client(config, [httpx.Response(500)] * 2)
    sleep = RecordSleep()
    with pytest.raises(AdapterError) as excinfo:
        await fc.parse("doc.pdf", b"bytes", sleep=sleep)
    assert excinfo.value.status_code == 502
    assert sleep.delays == [2.0]


@pytest.mark.asyncio
async def test_timeout_raises_504(config):
    fc, _ = make_client(config, [httpx.ReadTimeout("too slow")])
    with pytest.raises(AdapterError) as excinfo:
        await fc.parse("doc.pdf", b"bytes", sleep=RecordSleep())
    assert excinfo.value.status_code == 504


@pytest.mark.asyncio
async def test_upstream_415_mapped_to_502_with_message(config):
    fc, _ = make_client(
        config,
        [httpx.Response(415, json={"error": "Unsupported file type: .zip"})],
    )
    with pytest.raises(AdapterError) as excinfo:
        await fc.parse("doc.zip", b"bytes", sleep=RecordSleep())
    assert excinfo.value.status_code == 502
    assert ".zip" in excinfo.value.message


class TestParseOptions:
    def test_pdf_options_include_ocr_and_pages(self, config):
        fc, _ = make_client(config, [])
        options = fc.parse_options("report.pdf")
        assert options["formats"] == [{"type": "markdown"}]
        assert options["parsers"] == [{"type": "pdf", "mode": "ocr", "pages": True}]

    def test_non_pdf_has_no_parsers(self, config):
        fc, _ = make_client(config, [])
        options = fc.parse_options("table.docx")
        assert "parsers" not in options

    def test_flags_respected(self):
        config = Config(adapter_api_key=KEY, firecrawl_api_key="fc-test", pdf_ocr=False, pdf_per_page=False)
        fc, _ = make_client(config, [])
        assert fc.parse_options("report.pdf") == {
            "formats": [{"type": "markdown"}],
            "parsers": [{"type": "pdf"}],
        }
