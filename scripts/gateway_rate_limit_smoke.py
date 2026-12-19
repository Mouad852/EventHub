"""Test rate limits using a disposable gateway without exhausting the main gateway's buckets."""
import json
import shutil
import subprocess
import time
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
docker = shutil.which("docker") or r"C:\Program Files\Docker\Docker\resources\bin\docker.exe"
container_id = None

def command(*args):
    return subprocess.run([docker,*args],cwd=ROOT,text=True,capture_output=True,check=True,timeout=40).stdout.strip()

def call(base, path, body=None, headers=None):
    req = Request(base+path,data=json.dumps(body).encode() if body is not None else None,
                  method="POST" if body is not None else "GET",headers={"Content-Type":"application/json",**(headers or {})})
    try:
        with urlopen(req,timeout=5) as response:
            return response.status, response.headers, response.read()
    except HTTPError as exc:
        return exc.code, exc.headers, exc.read()

def hit_limit(base, paths, body, allowed_statuses, attempts=40):
    seen = []
    for index in range(attempts):
        # Spoofed forwarded headers must not change the rate-limit key.
        status, headers, payload = call(base,paths[index % len(paths)],body,{"X-Forwarded-For":f"198.51.100.{index+1}","X-Real-IP":f"203.0.113.{index+1}"})
        seen.append(status)
        if status == 429:
            assert headers.get("Retry-After") == "60"
            assert json.loads(payload)["detail"] == "Too many requests. Please try again later."
            assert any(item in allowed_statuses for item in seen[:-1])
            return
        assert status in allowed_statuses, f"Unexpected response: {status}"
    raise AssertionError("Rate limit did not trigger")

try:
    container_id = command("compose","run","--no-deps","-d","--name","eventhub-gateway-limit-"+uuid4().hex,
                           "-p","127.0.0.1::8080","gateway")
    port = command("port",container_id,"8080/tcp").rsplit(":",1)[1]
    base = f"http://127.0.0.1:{port}"
    deadline = time.monotonic()+30
    while True:
        try:
            if call(base,"/health/live")[0] == 200: break
        except (URLError,TimeoutError,OSError):
            pass
        if time.monotonic() >= deadline: raise TimeoutError("Isolated gateway did not start")
        time.sleep(.2)
    hit_limit(base,["/api/identity/login", "/api/identity/login/", "/api/identity/%6cogin", "/api/identity//login"],
              {"email":"no-such-user@example.test","password":"invalid"}, {401})
    hit_limit(base,["/api/identity/register", "/api/identity/register/"], {}, {422})
    hit_limit(base,["/api/tickets/check-in", "/api/tickets/check-in/"], {}, {401,422})
    assert call(base,"/api/availability/events?limit=1")[0] == 200
    assert call(base,"/api/orders/internal/metrics")[0] == 404
    print("PASS: login, registration and check-in limits; path normalization and forwarded-IP spoofing; unrelated routes stay available")
finally:
    if container_id:
        subprocess.run([docker,"rm","-f",container_id],cwd=ROOT,capture_output=True,timeout=40,check=False)
