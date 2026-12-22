import io
import json
from urllib.error import HTTPError
from uuid import uuid4

import pytest

from app.adapters.http_sources import HttpProjectionSources
from app.application.dashboard import SourceNotFound, SourceUnavailable


def test_sources_use_internal_key_and_combine_projection_streams(monkeypatch):
    seen = []
    def open_source(request, timeout):
        seen.append((request.full_url, request.get_header("X-internal-key"), timeout))
        return io.BytesIO(json.dumps([{"source": request.full_url}]).encode())
    monkeypatch.setattr("app.adapters.http_sources.urlopen", open_source)
    sources = HttpProjectionSources("http://orders/", "http://availability/", "http://tickets/", "test-key")
    assert len(sources.fetch_events()) == 3
    assert [url.split("/")[2] for url, _, _ in seen] == ["orders", "availability", "tickets"]
    assert all(key == "test-key" and timeout == 10 for _, key, timeout in seen)


def test_bad_ownership_data_is_unavailable_without_exposing_payload(monkeypatch):
    sources = HttpProjectionSources("http://orders", "http://availability", "http://tickets", "key")
    monkeypatch.setattr(sources, "_get", lambda url: {"organizer_id": "not-a-uuid"})
    with pytest.raises(SourceUnavailable, match="ownership is unavailable"):
        sources.get_organizer(uuid4())


def test_source_http_failures_map_to_application_errors(monkeypatch):
    sources = HttpProjectionSources("http://orders", "http://availability", "http://tickets", "key")
    def missing(request, timeout):
        raise HTTPError(request.full_url, 404, "missing", {}, None)
    monkeypatch.setattr("app.adapters.http_sources.urlopen", missing)
    with pytest.raises(SourceNotFound):
        sources.get_organizer(uuid4())
    def unavailable(request, timeout):
        raise HTTPError(request.full_url, 503, "unavailable", {}, None)
    monkeypatch.setattr("app.adapters.http_sources.urlopen", unavailable)
    with pytest.raises(SourceUnavailable):
        sources.fetch_events()
