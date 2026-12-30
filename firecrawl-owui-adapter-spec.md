# Spec Sheet: Firecrawl - OpenWebUI External Document Extraction Adapter

**Codename:** fc-owui-bridge | **Version:** 0.1 draft | **Status:** For review

---

## 1. Purpose

A lightweight HTTP adapter that sits between an OpenWebUI instance and the Firecrawl API, letting OpenWebUI's **External Content Extraction Engine** use Firecrawl's parse endpoint for all uploaded document extraction - replacing the built-in loaders (pypdf, bundled Office parsers) with Firecrawl's Rust-based parsing pipeline (Markdown output, table structure, OCR for scans).

```
OpenWebUI --POST /process--> fc-owui-bridge --multipart POST--> Firecrawl /v2/parse
OpenWebUI <--JSON doc(s)-- fc-owui-bridge <--{markdown,...}-- Firecrawl
```

### Goals
- G1: All OpenWebUI uploads (knowledge bases + chat attachments) extract via Firecrawl.
- G2: Per-page splitting for PDFs so RAG chunks never span pages and citations resolve to page numbers.
- G3: Hard-fail (not silent garbage) on file types Firecrawl does not support.
- G4: The Firecrawl API key never lives in OpenWebUI - only the adapter holds it.
- G5: Runs as a single container on the same Docker network as OpenWebUI.

### Non-goals
- Not a replacement for OpenWebUI's Web Loader (URL fetching) - that stays native firecrawl or unchanged.
- No structured JSON extraction (Firecrawl json format) in v1 - retrieval needs Markdown. Deferred to v2.
- No local fallback parser in v1 (see 6.2 for why it was rejected).

---

## 2. Interface Contract

### 2.1 Inbound - what OpenWebUI sends (fixed by OpenWebUI)
| Element | Value |
|---|---|
| Method/Path | POST {EXTERNAL_DOCUMENT_LOADER_URL}/process |
| Auth | Authorization: Bearer {EXTERNAL_DOCUMENT_LOADER_API_KEY} (required) |
| Body | Multipart form: file bytes plus OpenWebUI file metadata fields |
| Filename | Stored name <file id>_<original name>, URL-encoded; adapter strips the id prefix for extension detection |
| Custom headers | Optional; supports placeholders {{FILE_ID}}, {{FILE_NAME}}, {{FILE_CONTENT_TYPE}}, {{USER_ID}} |

**Note:** exact multipart field names must be confirmed against the deployed OpenWebUI version at implementation time (the contract has changed between releases, e.g. v0.14.0 backgrounded processing). Capture one real request first.

### 2.2 Outbound - what the adapter must return (fixed by OpenWebUI)
- 2xx, JSON body. Either a single object { page_content, metadata } or a **list** of such objects - each entry becomes an independently retrievable Document.
- Non-2xx: OpenWebUI surfaces the error body as the upload error to the user.

### 2.3 Outbound - what the adapter sends to Firecrawl
- POST {FIRECRAWL_API_URL}/v2/parse (default https://api.firecrawl.dev; settable to a self-hosted Firecrawl instance)
- Authorization: Bearer {FIRECRAWL_API_KEY}
- multipart/form-data: file (bytes with original extension) + options (JSON): formats=markdown; for PDFs, per-page markdown and OCR for image-only pages
- Constraints: 50 MB per request. Supported extensions: .html .htm .xhtml .pdf .docx .doc .docm .odt .ods .odp .rtf .xlsx .xls .xlsm .xlsb .pptx .ppt .pptm .epub .csv

---

## 3. Processing Pipeline

```
1. AUTH    Verify Bearer token == ADAPTER_API_KEY.           401 on mismatch.
2. PARSE   Extract filename; strip <file id>_ prefix; get extension.
3. GATE    Extension in Firecrawl-supported set? Size <= 50 MB?
           No -> 415 / 413 with a clear, user-readable message.
4. CALL    Forward bytes to Firecrawl /v2/parse (markdown, OCR on for PDFs).
           Retries per section 5.
5. MAP     Firecrawl data.markdown -> page_content.
           PDFs with per-page markdown -> one object per page (3.1).
6. RESPOND 2xx JSON (object or list). Log summary (section 7).
```

### 3.1 Page-splitting behavior (PDFs) - G2
When Firecrawl returns per-page Markdown for a PDF, emit one document per non-empty page:

```json
[
  { "page_content": "<markdown for page 1>",
    "metadata": { "page": 0, "page_label": "1", "page_count": 42,
                  "source": "report.pdf", "engine": "firecrawl-v2-parse" } }
]
```

- page is **0-based** (OpenWebUI's viewer opens at page + 1).
- Empty pages dropped (Firecrawl already does this).
- Non-PDF formats: single object, no page metadata.
- Fallback: if per-page markdown is unavailable for a PDF, emit the whole document as one entry and log a warning - retrieval still works, citations just lose page numbers.

### 3.2 Format routing (single URL, extensible)
| Extension class | Route |
|---|---|
| Everything Firecrawl supports | Firecrawl /v2/parse |
| Firecrawl-unsupported | 415 with actionable message |
| v2+: text/* and source code | Local passthrough (no credits burned, no cloud exposure) |

---

## 4. Configuration

### 4.1 Adapter environment variables
| Var | Required | Default | Notes |
|---|---|---|---|
| ADAPTER_API_KEY | yes | - | Must equal OpenWebUI's EXTERNAL_DOCUMENT_LOADER_API_KEY. Generate: openssl rand -hex 32 |
| FIRECRAWL_API_KEY | yes | - | fc-... key. Stays inside the adapter only. |
| FIRECRAWL_API_URL | no | https://api.firecrawl.dev | Point at self-hosted Firecrawl for private-document workloads. |
| PARSE_TIMEOUT_SECONDS | no | 300 | Whole-call deadline; on expiry return 504. |
| MAX_FILE_SIZE_MB | no | 50 | Mirrors Firecrawl's limit. |
| PDF_PER_PAGE | no | true | Page-splitting on/off. |
| PDF_OCR | no | true | OCR for scanned/image-only pages. |
| LOG_LEVEL | no | info | |

Deliberately absent: no silent fallback mode (see 6.1/6.2).

### 4.2 OpenWebUI side

| Setting (Settings > Documents, admin) | Value |
|---|---|
| Content Extraction Engine | External |
| Document Loader URL | http://fc-owui-bridge:8000 (OpenWebUI appends /process) |
| API Key | = ADAPTER_API_KEY (**must not be empty** - see 6.1) |
| Allowed File Extensions | Restrict to the Firecrawl-supported list from 2.3 |
| Supported Media MIME Types | Leave unset in v1 (media extraction out of scope) |

```yaml
# docker-compose.yml (excerpt)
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

---

## 5. Error Handling

| Condition | Adapter response | Rationale |
|---|---|---|
| Bad/missing bearer | 401 | Never touch Firecrawl on unauthenticated requests |
| Unsupported extension | 415 + human-readable body | User sees the reason in the OpenWebUI upload error |
| File > 50 MB | 413 + hint to split the file | Firecrawl would reject anyway; fail locally first |
| Firecrawl 429 | Retry 2x (backoff 2s/8s), then 503 | Transient rate limit |
| Firecrawl 5xx | Retry 1x, then 502 | Upstream failure |
| Timeout > PARSE_TIMEOUT_SECONDS | 504 | OpenWebUI has no client-side timeout; the adapter must own one |
| Empty extracted text | 422 | Avoids indexing a blank doc; matches OpenWebUI's 'content provided is empty' semantics |

All error bodies: `{ "error": { "code": ..., "message": "..." } }` - OpenWebUI displays the message verbatim in the upload error.

---

## 6. Known Pitfalls This Spec Designs Around

### 6.1 Silent fallback (the big one)
OpenWebUI allows saving an empty External API key, then silently routes every upload to the built-in loaders with no warning. Countermeasures:
1. The adapter refuses to start if ADAPTER_API_KEY is unset or short (< 32 chars).
2. A smoke test (section 8) uploads a canary file and verifies engine=firecrawl-v2-parse appears in the Indexed-text metadata - proving the External path is live, not the fallback.

### 6.2 No local fallback parser
Rejected: falling back to a local parser inside the adapter for unsupported types. It would silently reintroduce exactly the poor extraction the adapter exists to eliminate, and blur the line between 'Firecrawl failed' and 'we degraded'. Hard failures plus OpenWebUI's Allowed File Extensions are the correct control.

### 6.3 Billing
Firecrawl bills every /parse call - there is no result cache. Reindexing after switching engines re-parses every indexed file (credits!). Mitigation: estimate cost from file counts and page totals before reindexing (section 8); per-file-type exclusion lists if counts are high.

### 6.4 Privacy
Every document leaves the OpenWebUI network for Firecrawl - unless FIRECRAWL_API_URL points at a self-hosted Firecrawl instance, which keeps bytes inside your infrastructure. For ground-truth or sensitive corpora, prefer self-hosted Firecrawl or route those collections to Docling instead. The engine choice is per OpenWebUI instance, so different instances can differ.

---

## 7. Observability
- GET /health -> { status: ok, firecrawl_reachable: true|false } - checks Firecrawl, cached 60s; used by the compose healthcheck.
- Per-request log line (no document content): timestamp, file id, filename, extension, bytes, Firecrawl latency, output mode (page-split | single | error), HTTP status.
- Counters: parse_ok, parse_error{reason}, retries, bytes_sent_to_firecrawl (credit/cost tracking).

---

## 8. Test Plan
1. Unit: filename parsing (<id>_<name>), extension gate, error mapping, page-metadata construction.
2. Contract: replay a captured OpenWebUI /process request; assert the response shape matches 2.2 (object and list variants).
3. E2E fixtures (real OpenWebUI + adapter):
   - Text PDF (3 pages) -> page-split output; citation opens page N in the viewer.
   - Scanned PDF -> OCR text present in Indexed text view.
   - .docx with a table -> markdown table survives into retrieval.
   - .zip / unsupported type -> 415 shown in the upload error.
   - Bearer mismatch -> 401 and zero Firecrawl calls.
4. Fallback canary: temporarily blank the OpenWebUI key, upload, confirm the canary test detects the silent-fallback path (proves 6.1 detection works).
5. Reindex dry run: count knowledge-base files x average pages -> estimated Firecrawl credits before committing (6.3).

---

## 9. Deliverables & Acceptance Criteria

| Deliverable | Acceptance |
|---|---|
| fc-owui-bridge container (FastAPI + uvicorn, single stage) | Starts with only the required env vars set; healthcheck green |
| docker-compose excerpt (4.2) | Fresh stack extracts a PDF via Firecrawl end-to-end |
| Test suite (8.1-8.2) | Green in CI against recorded fixtures |
| Runbook | One page: rotate keys, read logs, estimate reindex cost, switch to self-hosted Firecrawl |

**Definition of done:** uploading a 3-page text PDF to a knowledge base yields three retrievable documents with (page N) citations, verified in the Indexed-text view, with the Firecrawl key present nowhere in OpenWebUI configuration.

---

## 10. Future Extensions (v2 backlog)
- Local passthrough route for text/* and source code (3.2).
- Structured extraction: Firecrawl json format + schema for invoice/contract collections.
- Per-user routing using the {{USER_ID}} header -> different Firecrawl workspaces or Docling for restricted users.
- Response cache keyed on file hash + size (survives reindex without re-billing; needs disk and an invalidation policy).
- Media extraction: add image/* to Supported Media MIME Types and route images through Firecrawl.

---

### References
- OpenWebUI External Document Extraction contract: docs.openwebui.com -> Features -> Knowledge -> Document Extraction -> External
- Firecrawl parse endpoint: docs.firecrawl.dev -> API Reference -> Parse (/v2/parse; multipart; 50 MB limit; formats option)
