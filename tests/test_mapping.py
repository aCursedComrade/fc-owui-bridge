# Unit tests: filename parsing, extension gate, page-metadata construction (spec 8.1).
import pytest

from app.errors import AdapterError
from app.mapping import (
    SUPPORTED_EXTENSIONS,
    get_extension,
    is_supported,
    map_parse_response,
    stored_to_original,
)


class TestStoredToOriginal:
    def test_strips_id_prefix(self):
        assert stored_to_original("abc123_report.pdf") == "report.pdf"

    def test_keeps_underscores_in_original_name(self):
        assert stored_to_original("f1_my_quarterly_report.docx") == "my_quarterly_report.docx"

    def test_url_decodes(self):
        assert stored_to_original("f1_report%202024.pdf") == "report 2024.pdf"

    def test_no_prefix_leaves_name(self):
        assert stored_to_original("plain.pdf") == "plain.pdf"

    def test_empty_and_none(self):
        assert stored_to_original("") == "unknown"
        assert stored_to_original(None) == "unknown"

    def test_only_id_leaves_unknown(self):
        assert stored_to_original("abc123_") == "unknown"


class TestExtensionGate:
    def test_extension_extraction(self):
        assert get_extension("Report.PDF") == ".pdf"
        assert get_extension("no_extension") == ""
        assert get_extension(".hidden") == ""

    @pytest.mark.parametrize(
        "ext",
        [
            ".html", ".htm", ".xhtml", ".pdf", ".docx", ".doc", ".docm", ".odt",
            ".ods", ".odp", ".rtf", ".xlsx", ".xls", ".xlsm", ".xlsb", ".pptx",
            ".ppt", ".pptm", ".epub", ".csv",
        ],
    )
    def test_supported(self, ext):
        assert is_supported(ext)

    @pytest.mark.parametrize("ext", [".zip", ".txt", ".md", ".png", "", ".exe"])
    def test_unsupported(self, ext):
        assert not is_supported(ext)

    def test_supported_set_size(self):
        assert len(SUPPORTED_EXTENSIONS) == 20


class TestMapParseResponse:
    def test_pdf_page_split(self):
        data = {
            "markdown": "full doc",
            "metadata": {"pageCount": 3},
            "pages": [
                {"markdown": "Page one", "page": 0},
                {"markdown": "Page two", "page": 1},
                {"markdown": "   ", "page": 2},  # empty, dropped
                {"markdown": "Page four", "page": 3},
            ],
        }
        docs, mode = map_parse_response(data, "report.pdf", pdf_per_page=True)
        assert mode == "page-split"
        assert len(docs) == 3
        assert [d["metadata"]["page"] for d in docs] == [0, 1, 3]
        assert docs[0]["metadata"]["page_label"] == "1"
        assert docs[0]["metadata"]["page_count"] == 3
        assert docs[0]["metadata"]["source"] == "report.pdf"
        assert docs[0]["metadata"]["engine"] == "firecrawl-v2-parse"
        assert docs[0]["page_content"] == "Page one"

    def test_pdf_page_split_page_number_one_based(self):
        data = {
            "pages": [
                {"markdown": "A", "pageNumber": 1},
                {"markdown": "B", "pageNumber": 2},
            ]
        }
        docs, mode = map_parse_response(data, "x.pdf", pdf_per_page=True)
        assert mode == "page-split"
        assert [d["metadata"]["page"] for d in docs] == [0, 1]

    def test_pdf_fallback_single_when_no_pages(self):
        data = {"markdown": "Whole PDF text", "metadata": {"pageCount": 5}}
        docs, mode = map_parse_response(data, "scan.pdf", pdf_per_page=True)
        assert mode == "single-fallback"
        assert len(docs) == 1
        assert docs[0]["page_content"] == "Whole PDF text"
        assert docs[0]["metadata"]["page_count"] == 5
        assert "page" not in docs[0]["metadata"]

    def test_pdf_per_page_disabled(self):
        data = {
            "markdown": "Whole",
            "pages": [{"markdown": "A", "page": 0}],
        }
        docs, mode = map_parse_response(data, "x.pdf", pdf_per_page=False)
        assert mode == "single-fallback"
        assert len(docs) == 1

    def test_non_pdf_single_object_no_page_metadata(self):
        data = {"markdown": "# Table\n| a | b |", "metadata": {"pageCount": 3}}
        docs, mode = map_parse_response(data, "table.docx", pdf_per_page=True)
        assert mode == "single"
        assert len(docs) == 1
        assert "page" not in docs[0]["metadata"]
        assert "page_count" not in docs[0]["metadata"]

    def test_empty_extraction_raises_422(self):
        with pytest.raises(AdapterError) as excinfo:
            map_parse_response({"markdown": "   "}, "blank.docx", pdf_per_page=True)
        assert excinfo.value.status_code == 422
