import asyncio
from urllib.parse import parse_qs

import httpx
import pytest

from app.core.config import settings
from app.services import translation_provider


class MockAsyncTransport(httpx.AsyncBaseTransport):
    def __init__(self, handler):
        self.handler = handler

    async def handle_async_request(self, request):
        return self.handler(request)


def test_translate_poi_uses_deepl_free_api_and_preserves_empty_description(monkeypatch):
    monkeypatch.setattr(settings, "DEEPL_AUTH_KEY", "test-key:fx")
    client_type = httpx.AsyncClient

    def handle(request):
        body = parse_qs(request.content.decode())
        assert request.url.host == "api-free.deepl.com"
        assert body["source_lang"] == ["VI"]
        assert body["target_lang"] == ["EN-US"]
        assert body["text"] == ["Tên quán"]
        return httpx.Response(200, json={"translations": [{"text": "Restaurant"}]})

    def client_factory(*, timeout):
        return client_type(transport=MockAsyncTransport(handle), timeout=timeout)

    monkeypatch.setattr(translation_provider.httpx, "AsyncClient", client_factory)

    result = asyncio.run(translation_provider.translate_poi("Tên quán", "", "en"))

    assert result == {"name": "Restaurant", "description": ""}


def test_translate_poi_reports_missing_credentials(monkeypatch):
    monkeypatch.setattr(settings, "DEEPL_AUTH_KEY", "")

    with pytest.raises(translation_provider.TranslationConfigurationError):
        asyncio.run(translation_provider.translate_poi("Tên quán", "Mô tả", "ja"))


def test_translate_poi_does_not_expose_provider_error_body_or_api_key(monkeypatch):
    monkeypatch.setattr(settings, "DEEPL_AUTH_KEY", "private-test-key")
    client_type = httpx.AsyncClient

    def handle(_request):
        return httpx.Response(403, text="private-test-key rejected")

    def client_factory(*, timeout):
        return client_type(transport=MockAsyncTransport(handle), timeout=timeout)

    monkeypatch.setattr(translation_provider.httpx, "AsyncClient", client_factory)

    with pytest.raises(translation_provider.TranslationProviderError) as error:
        asyncio.run(translation_provider.translate_poi("Tên quán", "Mô tả", "ko"))

    assert "private-test-key" not in str(error.value)
    assert "HTTP 403" in str(error.value)
