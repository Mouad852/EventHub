"""Internal HTTP adapter for the notification event workflow."""
import json
import os
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from app.application.event_handler import Missing, Retry


def request(service, path, data=None):
    base = os.environ[service + "_URL"].rstrip("/")
    headers = {"X-Internal-Key": os.environ["EVENTHUB_INTERNAL_KEY"]}
    if data is not None:
        headers["Content-Type"] = "application/json"
    try:
        with urlopen(Request(base + path, data=json.dumps(data).encode() if data is not None else None, headers=headers), timeout=3) as response:
            return json.load(response)
    except HTTPError as exc:
        if exc.code == 404:
            raise Missing() from exc
        raise Retry() from exc
    except (URLError, TimeoutError, OSError) as exc:
        raise Retry() from exc

