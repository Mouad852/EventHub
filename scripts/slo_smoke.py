"""Check protected local SLI endpoints without creating test business data."""
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from smoke_auth import INTERNAL_KEY, admin_token, bearer, call

report = call(8000, "/admin/slos", headers=bearer(admin_token()))
for name in ("booking", "payment"):
    indicator = report[name]
    assert 0 <= indicator["good"] <= indicator["total"]
    assert (indicator["ratio"] is None) == (indicator["total"] == 0)
request = Request("http://127.0.0.1:8000/internal/metrics", headers={"X-Internal-Key":INTERNAL_KEY})
with urlopen(request, timeout=8) as response:
    data = response.read().decode()
assert 'eventhub_sli_cohort_total{sli="booking"}' in data
try:
    urlopen("http://127.0.0.1:8000/internal/metrics", timeout=8)
    raise AssertionError("Metrics unexpectedly accessible without a credential")
except HTTPError as exc:
    assert exc.code == 403
print("PASS: protected SLO and Prometheus endpoints")
for name in ("booking", "payment"):
    item = report[name]
    print(f"{name}: {item['good']}/{item['total']} in the rolling window; ratio={item['ratio']}")
