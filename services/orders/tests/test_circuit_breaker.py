from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread

import pytest
from app.booking_worker import HttpServices, RemoteError
from app.circuit_breaker import CircuitBreaker, CircuitOpen


@pytest.fixture
def provider(monkeypatch):
    monkeypatch.setenv("EVENTHUB_INTERNAL_KEY", "local-test-key")
    class Handler(BaseHTTPRequestHandler):
        status = 503
        requests = 0
        def do_GET(self):
            type(self).requests += 1
            self.send_response(type(self).status)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b'{"status":"ok"}')
        def log_message(self, *args):
            pass
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield Handler, f"http://127.0.0.1:{server.server_port}"
    finally:
        server.shutdown()
        thread.join(timeout=5)
        server.server_close()


def test_provider_outage_opens_circuit_and_successful_probe_recovers(provider):
    handler, url = provider
    now = [0.0]
    breaker = CircuitBreaker(failure_threshold=3, recovery_seconds=15, clock=lambda: now[0])
    service = HttpServices(url, url, url, payment_breaker=breaker)
    for _ in range(3):
        with pytest.raises(RemoteError) as error:
            service.request("payment", url + "/charge-lookup")
        assert error.value.status == 503
    assert handler.requests == 3
    with pytest.raises(RemoteError) as error:
        service.request("payment", url + "/charge-lookup")
    assert error.value.status is None and handler.requests == 3
    now[0] += 15
    handler.status = 200
    assert service.request("payment", url + "/charge-lookup") == {"status":"ok"}
    assert service.request("payment", url + "/charge-lookup") == {"status":"ok"}
    assert handler.requests == 5 and breaker.state == "CLOSED"


@pytest.mark.parametrize("temporary_status", [408, 429, 503])
def test_not_found_is_reachable_but_temporary_errors_open_circuit(provider, temporary_status):
    handler, url = provider
    breaker = CircuitBreaker(failure_threshold=1)
    service = HttpServices(url, url, url, payment_breaker=breaker)
    handler.status = 404
    for _ in range(2):
        with pytest.raises(RemoteError) as error:
            service.request("payment", url + "/charge-lookup")
        assert error.value.status == 404
    assert breaker.state == "CLOSED" and handler.requests == 2
    handler.status = temporary_status
    with pytest.raises(RemoteError):
        service.request("payment", url)
    assert breaker.state == "OPEN"


def test_half_open_allows_one_probe_and_ignores_stale_results():
    now = [0.0]
    breaker = CircuitBreaker(failure_threshold=1, recovery_seconds=5, clock=lambda: now[0])
    old_permit = breaker.before_call()
    failed_permit = breaker.before_call()
    breaker.failed(failed_permit)
    breaker.succeeded(old_permit)
    assert breaker.state == "OPEN"
    now[0] = 5
    probe = breaker.before_call()
    with pytest.raises(CircuitOpen):
        breaker.before_call()
    breaker.failed(probe)
    assert breaker.state == "OPEN"
    now[0] = 10
    probe = breaker.before_call()
    breaker.succeeded(probe)
    assert breaker.state == "CLOSED"
