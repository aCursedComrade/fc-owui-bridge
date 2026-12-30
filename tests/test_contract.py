# Contract tests: replay an OpenWebUI-style /process request and assert the
# response shape matches spec 2.2 (single object and list variants).
import pytest
from fastapi.testclient import TestClient

from app.config import Config
from app.main import create_app

ADAPTER_KEY = "a" * 32
FIRECRAWL_KEY = "fc-test-key"


@pytest.fixture()
def config():
    return Config(
        adapter_api_key=ADAPTER_KEY,
        firecrawl_api_key=FIRECRAWL_KEY,
        max_file_size_mb=1,  # keep the 413 test tiny
    )


class FakeFirecrawl:
    """Stand-in for FirecrawlClient.parse; records calls, returns fixtures."""

    def __init__(self):
        self.calls = []
        self.response = {"markdown": "hello", "metadata": {}}

    async def parse(self, original_filename, content, sleep=None):
        self.calls.append((original_filename, content))
        return self.response


@pytest.fixture()
def client(config):
    app = create_app(config)
    fake = FakeFirecrawl()
    app.state.firecrawl.parse = fake.parse
    app.state.firecrawl.parse_options = lambda fn: {}
    app.state.firecrawl.healthy = lambda: _true()
    with TestClient(app) as test_client:
        test_client.fake = fake
        yield test_client


async def _true():
    return True


def auth():
    return {"Authorization": f"Bearer {ADAPTER_KEY}"}


def multipart(client, filename, content=b"file-bytes", **extra_fields):
    return client.post(
        "/process",
        headers=auth(),
        files={"file": (filename, content, "application/octet-stream")},
        data=extra_fields,
    )


class TestAuth:
    def test_missing_bearer_is_401_and_no_firecrawl_call(self, client):
        response = client.post("/process", files={"file": ("f1_x.pdf", b"x", "application/pdf")})
        assert response.status_code == 401
        assert response.json()["error"]["code"] == "unauthorized"
        assert client.fake.calls == []

    def test_wrong_bearer_is_401(self, client):
        response = client.post(
            "/process",
            headers={"Authorization": "Bearer wrong"},
            files={"file": ("f1_x.pdf", b"x", "application/pdf")},
        )
        assert response.status_code == 401
        assert client.fake.calls == []


class TestGates:
    def test_unsupported_extension_is_415(self, client):
        response = multipart(client, "f1_archive.zip", b"PK-zip-bytes")
        assert response.status_code == 415
        body = response.json()
        assert body["error"]["code"] == "unsupported_file_type"
        assert "zip" in body["error"]["message"]
        assert client.fake.calls == []

    def test_oversized_file_is_413(self, client):
        response = multipart(client, "f1_big.pdf", b"x" * (1024 * 1024 + 1))
        assert response.status_code == 413
        assert "Split" in response.json()["error"]["message"]
        assert client.fake.calls == []


class TestResponses:
    def test_single_object_for_docx(self, client):
        client.fake.response = {
            "markdown": "# Title\n\nTable content",
            "metadata": {"source": "table.docx"},
        }
        response = multipart(client, "fid42_table.docx", b"docx-bytes")
        assert response.status_code == 200
        body = response.json()
        # Single document -> single object, not a list (spec 2.2).
        assert isinstance(body, dict)
        assert body["page_content"].startswith("# Title")
        assert body["metadata"]["source"] == "table.docx"
        assert body["metadata"]["engine"] == "firecrawl-v2-parse"
        # ID prefix stripped before the extension check / source naming.
        assert client.fake.calls[0][0] == "table.docx"

    def test_list_for_pdf_page_split(self, client):
        client.fake.response = {
            "markdown": "whole",
            "metadata": {"pageCount": 3},
            "pages": [
                {"markdown": "Page 1 text", "page": 0},
                {"markdown": "Page 2 text", "page": 1},
                {"markdown": "Page 3 text", "page": 2},
            ],
        }
        response = multipart(client, "fid7_report.pdf", b"%PDF-1.4 fake")
        assert response.status_code == 200
        body = response.json()
        assert isinstance(body, list)
        assert len(body) == 3
        assert [entry["metadata"]["page"] for entry in body] == [0, 1, 2]
        assert body[0]["metadata"]["page_label"] == "1"

    def test_empty_extraction_is_422(self, client):
        client.fake.response = {"markdown": "  "}
        response = multipart(client, "f1_blank.docx", b"docx")
        assert response.status_code == 422
        assert response.json()["error"]["code"] == "empty_extraction"

    def test_raw_body_with_x_filename_header(self, client):
        # Older/alternative OpenWebUI shape: raw bytes + URL-encoded header.
        client.fake.response = {"markdown": "html text"}
        response = client.post(
            "/process",
            headers={**auth(), "X-Filename": "fid99_page%20export.html"},
            content=b"<html>...</html>",
        )
        assert response.status_code == 200
        # Header is URL-decoded and the '<file id>_' prefix stripped.
        assert client.fake.calls[0][0] == "page export.html"


class TestHttpMethods:
    def test_put_process_is_accepted(self, client):
        # Current OpenWebUI releases send PUT /process (405 if only POST is
        # registered).
        client.fake.response = {"markdown": "put works"}
        response = client.put(
            "/process",
            headers=auth(),
            files={"file": ("fid5_doc.docx", b"docx-bytes", "application/octet-stream")},
        )
        assert response.status_code == 200
        assert response.json()["page_content"] == "put works"

    def test_put_without_auth_is_401(self, client):
        response = client.put(
            "/process",
            files={"file": ("fid5_doc.docx", b"x", "application/octet-stream")},
        )
        assert response.status_code == 401
        assert client.fake.calls == []


class TestHealth:
    def test_health_shape(self, client):
        response = client.get("/health")
        assert response.status_code == 200
        body = response.json()
        assert body["status"] == "ok"
        assert body["firecrawl_reachable"] is True
        assert "parse_ok" in body["counters"]
