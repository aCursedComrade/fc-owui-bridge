# fc-owui-bridge

[![CI](https://github.com/aCursedComrade/fc-owui-bridge/actions/workflows/ci.yml/badge.svg)](https://github.com/aCursedComrade/fc-owui-bridge/actions/workflows/ci.yml)

Lightweight FastAPI adapter that lets an OpenWebUI instance use the **External
Document Extraction Engine** backed by [Firecrawl /v2/parse](https://docs.firecrawl.dev/api-reference/endpoint/parse)
instead of the built-in loaders. PDFs come back page-split so RAG chunks never
span pages and citations resolve to page numbers.

```
OpenWebUI --POST /process--> fc-owui-bridge --multipart POST--> Firecrawl /v2/parse
OpenWebUI <--JSON doc(s)-- fc-owui-bridge <--{markdown,...}-- Firecrawl
```

## Endpoints

| Endpoint | Purpose |
|---|---|
| `POST /process` | OpenWebUI external loader contract. Bearer auth, multipart or raw body, returns one document object or a list (page-split PDFs). |
| `GET /health` | `{status, firecrawl_reachable, counters}` - Firecrawl check cached 60 s; used by the compose healthcheck. |

## Configuration

Set in `.env` (see `docker-compose.yml`):

| Var | Required | Default | Notes |
|---|---|---|---|
| `ADAPTER_API_KEY` | yes | - | Must equal OpenWebUI's `EXTERNAL_DOCUMENT_LOADER_API_KEY`. Generate: `openssl rand -hex 32`. Startup refuses keys < 32 chars. |
| `FIRECRAWL_API_KEY` | yes | - | `fc-...` key. Stays inside the adapter only - never set it in OpenWebUI. |
| `FIRECRAWL_API_URL` | no | `https://api.firecrawl.dev` | Point at a self-hosted Firecrawl to keep document bytes on your network. |
| `PARSE_TIMEOUT_SECONDS` | no | `300` | Whole-call deadline; 504 on expiry. |
| `MAX_FILE_SIZE_MB` | no | `50` | Mirrors Firecrawl's limit; 413 above it. |
| `PDF_PER_PAGE` | no | `true` | Page-splitting on/off. |
| `PDF_OCR` | no | `true` | OCR for scanned/image-only PDF pages. |
| `LOG_LEVEL` | no | `info` | |

## Run (Podman)

```sh
podman-compose up -d --build      # or: podman compose up -d --build
podman healthcheck run fc-owui-bridge
```

OpenWebUI side (Settings > Documents, admin; or env on the open-webui container):

| Setting | Value |
|---|---|
| Content Extraction Engine | External |
| Document Loader URL | `http://fc-owui-bridge:8000` |
| API Key | = `ADAPTER_API_KEY` (**must not be empty** - empty keys silently fall back to built-in loaders) |
| Allowed File Extensions | Restrict to the Firecrawl-supported list: html htm xhtml pdf docx doc docm odt ods odp rtf xlsx xls xlsm xlsb pptx ppt pptm epub csv |

```yaml
# docker-compose.yml excerpt (same network as OpenWebUI)
services:
  fc-owui-bridge:
    build: ./fc-owui-bridge
    environment:
      ADAPTER_API_KEY: ${ADAPTER_API_KEY}
      FIRECRAWL_API_KEY: ${FIRECRAWL_API_KEY}
    networks: [open-webui]
  open-webui:
    environment:
      CONTENT_EXTRACTION_ENGINE: external
      EXTERNAL_DOCUMENT_LOADER_URL: http://fc-owui-bridge:8000
      EXTERNAL_DOCUMENT_LOADER_API_KEY: ${ADAPTER_API_KEY}
    networks: [open-webui]
```

## Development

```sh
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements-dev.txt
pytest
uvicorn app.main:app --reload   # reads .env via your shell: set -a; source .env; set +a
```

## CI and container packages

- **CI** (`.github/workflows/ci.yml`) runs the pytest suite and verifies the
  image builds on every push to `main` and every PR.
- **Releases** (`.github/workflows/release.yml`) publish the container to
  GitHub Container Registry on version tags:

```sh
git tag v0.1.1 && git push origin v0.1.1
```

The published image is available at (repo must be accessed while signed in
for private repos):

```sh
podman pull ghcr.io/aCursedComrade/fc-owui-bridge:latest
podman pull ghcr.io/aCursedComrade/fc-owui-bridge:0.1.1
```

Tags produced per release: full semver (`0.1.1`), major.minor (`0.1`), and
`latest`.

## Runbook

- **Rotate keys:** generate a new `ADAPTER_API_KEY` (`openssl rand -hex 32`), set it in
  the adapter's `.env` and OpenWebUI's key setting at the same time, restart both.
- **Logs:** `podman logs -f fc-owui-bridge` - one line per request with file id,
  filename, bytes, latency, mode (page-split | single | error) and status.
- **Cost tracking:** `GET /health` exposes `parse_ok`, `retries`, and
  `bytes_sent_to_firecrawl`. Before reindexing a knowledge base, estimate
  credits from file counts and page totals (Firecrawl bills every parse call).
- **Self-hosted Firecrawl:** set `FIRECRAWL_API_URL` to your instance; document
  bytes then stay inside your infrastructure.
- **Errors surfaced to users** all use the shape
  `{"error": {"code": ..., "message": "..."}}`; OpenWebUI shows the message
  verbatim (401 auth, 415 unsupported type, 413 too large, 422 empty extraction,
  502/503/504 upstream).
