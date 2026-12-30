# Startup validation (spec 6.1): refuse to start without a strong ADAPTER_API_KEY.
import pytest

from app.config import Config

GOOD = {
    "ADAPTER_API_KEY": "b" * 64,
    "FIRECRAWL_API_KEY": "fc-test",
}


class TestConfig:
    def test_defaults(self):
        config = Config.from_env(GOOD)
        assert config.firecrawl_api_url == "https://api.firecrawl.dev"
        assert config.parse_timeout_seconds == 300.0
        assert config.max_file_size_mb == 50
        assert config.pdf_per_page is True
        assert config.pdf_ocr is True

    def test_overrides_and_url_trailing_slash(self):
        env = dict(GOOD)
        env.update({
            "FIRECRAWL_API_URL": "http://firecrawl:3002/",
            "MAX_FILE_SIZE_MB": "25",
            "PDF_OCR": "false",
            "LOG_LEVEL": "DEBUG",
        })
        config = Config.from_env(env)
        assert config.firecrawl_api_url == "http://firecrawl:3002"
        assert config.max_file_size_mb == 25
        assert config.pdf_ocr is False

    def test_missing_adapter_key_refuses_startup(self):
        with pytest.raises(RuntimeError, match="ADAPTER_API_KEY"):
            Config.from_env({"FIRECRAWL_API_KEY": "fc-test"})

    def test_short_adapter_key_refuses_startup(self):
        with pytest.raises(RuntimeError):
            Config.from_env({
                "ADAPTER_API_KEY": "shortkey",
                "FIRECRAWL_API_KEY": "fc-test",
            })

    def test_missing_firecrawl_key_refuses_startup(self):
        with pytest.raises(RuntimeError, match="FIRECRAWL_API_KEY"):
            Config.from_env({"ADAPTER_API_KEY": "b" * 32})

    def test_bad_numeric_env_raises(self):
        env = dict(GOOD)
        env["MAX_FILE_SIZE_MB"] = "huge"
        with pytest.raises(RuntimeError):
            Config.from_env(env)
