"""Verify the local collector and scrape-only access without creating business data."""
import json
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from uuid import uuid4
from smoke_auth import CONFIG

token = CONFIG["PROMETHEUS_METRICS_TOKEN"]

def fetch(url, headers=None):
    with urlopen(Request(url, headers=headers or {}), timeout=3) as response:
        return response.read().decode()

def status(url, headers=None):
    try:
        fetch(url, headers)
        return 200
    except HTTPError as exc:
        return exc.code

deadline = time.monotonic() + 60
while True:
    try:
        targets = json.loads(fetch("http://127.0.0.1:9090/api/v1/targets"))["data"]["activeTargets"]
        if any(item["labels"].get("job") == "eventhub-orders" and item["health"] == "up" for item in targets):
            break
    except (URLError, TimeoutError, OSError, KeyError):
        pass
    if time.monotonic() >= deadline:
        raise TimeoutError("Prometheus did not successfully scrape order metrics")
    time.sleep(1)

query = urlencode({"query":"eventhub_sli_cohort_total{job='eventhub-orders'}"})
data = json.loads(fetch("http://127.0.0.1:9090/api/v1/query?" + query))["data"]["result"]
assert {item["metric"]["sli"] for item in data} == {"booking", "payment"}
assert status("http://127.0.0.1:8000/internal/metrics") == 403
assert status("http://127.0.0.1:8000/internal/metrics", {"Authorization":"Bearer wrong-token"}) == 403
assert status("http://127.0.0.1:8000/internal/metrics", {"Authorization":"Bearer " + token}) == 200
assert status(f"http://127.0.0.1:8000/internal/orders/{uuid4()}", {"Authorization":"Bearer " + token}) == 403
print("PASS: Prometheus scraped both SLI cohorts; scrape token is restricted to metrics")
