"""Verify local gateway access logs are JSON and omit request secrets."""
import json
from pathlib import Path
import shutil
import subprocess
import time
from urllib.request import Request, urlopen
from uuid import uuid4


ROOT = Path(__file__).resolve().parents[1]
DOCKER = shutil.which("docker") or r"C:\Program Files\Docker\Docker\resources\bin\docker.exe"


def main():
    marker = "synthetic-secret-" + uuid4().hex
    def logs():
        return subprocess.run([DOCKER, "compose", "logs", "--no-log-prefix", "--since", "15s", "gateway"],
                              cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace", check=True)

    def matching(output):
        entries = []
        for line in output.splitlines():
            try:
                entry = json.loads(line)
            except (ValueError, TypeError):
                continue
            if entry.get("service") == "gateway" and entry.get("area") == "health" and entry.get("status") == 200:
                entries.append(entry)
        return entries

    baseline = len(matching(logs().stdout))
    request = Request("http://127.0.0.1:8088/health/live?token=" + marker,
                      headers={"Authorization": "Bearer " + marker})
    with urlopen(request, timeout=5) as response:
        assert response.status == 200
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        result = logs()
        assert marker not in result.stdout and marker not in result.stderr
        entries = matching(result.stdout)
        if len(entries) > baseline:
            assert entries[-1]["method"] == "GET" and isinstance(entries[-1]["duration_seconds"], (int, float))
            print("PASS: gateway access log is structured and omits query and authorization values")
            return
        time.sleep(.2)
    raise RuntimeError("A structured gateway access record was not observed")


if __name__ == "__main__": main()
