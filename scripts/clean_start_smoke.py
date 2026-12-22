"""Build and exercise a fresh, disposable Compose project alongside the local stack."""
from datetime import datetime, timedelta, timezone
from concurrent.futures import ThreadPoolExecutor
import argparse
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
from threading import Barrier
import time
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
from uuid import uuid4
from zipfile import ZipFile

from verify_compose_snapshot import DOCKER, ROOT


def main(archive_path=None):
    project = "eventhubcheck" + uuid4().hex[:12]
    assert re.fullmatch(r"eventhubcheck[0-9a-f]{12}", project)
    env = {key: value for key, value in os.environ.items()
           if not key.startswith(("EVENTHUB_", "IDENTITY_ADMIN_", "NOTIFICATION_", "COMPOSE_"))
           and key != "PROMETHEUS_METRICS_TOKEN"}
    with tempfile.TemporaryDirectory(prefix="eventhub-clean-start-") as temporary:
        snapshot = Path(temporary).resolve()
        assert snapshot.parent == Path(tempfile.gettempdir()).resolve() and snapshot.name.startswith("eventhub-clean-start-")
        if archive_path is not None:
            with ZipFile(archive_path) as archive:
                for item in archive.infolist():
                    if item.is_dir():
                        continue
                    relative = Path(item.filename)
                    if (relative.is_absolute() or ".." in relative.parts or not relative.parts
                            or relative.parts[0] != "EventHub"):
                        raise ValueError("Archive contains an invalid path")
                    target = (snapshot / Path(*relative.parts[1:])).resolve()
                    if not target.is_relative_to(snapshot):
                        raise ValueError("Archive entry escapes the temporary workspace")
                    target.parent.mkdir(parents=True, exist_ok=True)
                    with archive.open(item) as source, target.open("wb") as destination:
                        shutil.copyfileobj(source, destination)
        else:
            listing = subprocess.run(["git", "ls-files", "--cached", "--others", "--exclude-standard", "-z"],
                                     cwd=ROOT, check=True, capture_output=True).stdout
            files = {Path(os.fsdecode(name)) for name in listing.split(b"\0") if name}
            for relative in files:
                if relative.is_absolute() or ".." in relative.parts or relative.parts[0] in {"output", "tmp"}:
                    continue
                source = ROOT / relative
                if source.is_file():
                    target = snapshot / relative
                    target.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(source, target)
        shutil.copy2(snapshot / ".env.example", snapshot / ".env")
        base = [DOCKER, "compose", "--project-name", project]

        def compose(*args, capture=True, timeout=600):
            try:
                return subprocess.run(base + list(args), cwd=snapshot, env=env, check=True,
                                      capture_output=capture, text=True, encoding="utf-8", errors="replace", timeout=timeout)
            except subprocess.CalledProcessError as exc:
                if exc.stderr:
                    print(exc.stderr[-3000:], flush=True)
                raise

        config = json.loads(compose("config", "--format", "json").stdout)
        for value in config.get("volumes", {}).values():
            assert not value.get("external") and value.get("name", "").startswith(project + "_")
        override = ["services:"]
        for service, settings in config["services"].items():
            if "ports" in settings or service == "orders-db":
                override.append(f"  {service}:")
                if "ports" in settings:
                    if service == "gateway":
                        override.extend(["    ports: !override", '      - "127.0.0.1::8080"'])
                    else:
                        override.append("    ports: !reset []")
                if service == "orders-db":
                    override.append(f"    container_name: {project}-orders-db")
        (snapshot / "compose.override.yaml").write_text("\n".join(override) + "\n", encoding="utf-8")
        origin = "archive" if archive_path is not None else "working-tree snapshot"
        print(f"Starting isolated project from {origin} with fresh volumes and a dynamic gateway port...", flush=True)
        started = False
        try:
            started = True
            compose("up", "-d", "--build", "--quiet-pull", "--scale", "booking-worker=2", capture=True)
            port = compose("port", "gateway", "8080").stdout.strip().rsplit(":", 1)[1]
            endpoint = "http://127.0.0.1:" + port

            def call(path, body=None, headers=None):
                request = Request(endpoint + path, data=json.dumps(body).encode() if body is not None else None,
                                  headers={"Content-Type": "application/json", **(headers or {})},
                                  method="POST" if body is not None else "GET")
                with urlopen(request, timeout=10) as response:
                    return json.load(response)

            def wait_for(fn, label, timeout=90):
                deadline = time.monotonic() + timeout
                last_error = None
                while time.monotonic() < deadline:
                    try:
                        result = fn()
                        if result:
                            return result
                    except HTTPError as exc:
                        last_error = f"HTTP {exc.code}"
                    except (URLError, TimeoutError, OSError) as exc:
                        last_error = type(exc).__name__
                    time.sleep(.5)
                raise TimeoutError(f"{label}; last error: {last_error or 'condition not reached'}")

            wait_for(lambda: call("/health/live").get("status") == "alive", "gateway startup")
            wait_for(lambda: call("/api/identity/health/live").get("status") == "alive", "identity startup")
            from dotenv import dotenv_values
            settings = dotenv_values(snapshot / ".env")
            admin = call("/api/identity/login", {"email": settings["IDENTITY_ADMIN_EMAIL"],
                         "password": settings["IDENTITY_ADMIN_PASSWORD"]})["access_token"]

            def actor(role):
                email, password = f"{role}-{uuid4().hex}@example.test", "synthetic-local-test-password"
                call("/api/identity/register", {"email": email, "password": password,
                     "display_name": "Clean start test", "role": role})
                return call("/api/identity/login", {"email": email, "password": password})["access_token"]

            def bearer(token):
                return {"Authorization": "Bearer " + token}

            organizer, attendee = actor("organizer"), actor("attendee")
            event = call("/api/availability/events", {"title": "Clean start scenario", "description": "",
                         "venue": "Room", "city": "Rabat", "category": "Workshop",
                         "starts_at": (datetime.now(timezone.utc) + timedelta(days=2)).isoformat()}, bearer(organizer))
            eid = event["event_id"]
            ticket = call(f"/api/availability/events/{eid}/ticket-types", {"name": "General", "capacity": 2,
                          "price_minor": 500, "currency": "MAD"}, bearer(organizer))
            call(f"/api/availability/events/{eid}/transitions/submit", {}, bearer(organizer))
            call(f"/api/availability/events/{eid}/transitions/approve", {}, bearer(admin))
            order = call("/api/orders/orders", {"event_id": eid, "ticket_type_id": ticket["ticket_type_id"],
                         "quantity": 1}, {**bearer(attendee), "Idempotency-Key": str(uuid4())})
            oid = order["order_id"]
            wait_for(lambda: call(f"/api/orders/orders/{oid}", headers=bearer(attendee))["status"] == "CONFIRMED", "booking confirmation")
            issued = call(f"/api/tickets/orders/{oid}/tickets", headers=bearer(attendee))
            assert len(issued) == 1 and issued[0]["status"] == "ISSUED"
            wait_for(lambda: call(f"/api/dashboard/events/{eid}", headers=bearer(organizer))["tickets_sold"] == 1, "dashboard projection")
            wait_for(lambda: any(item["order_id"] == oid and item["kind"] == "confirmation" for item in
                                call("/api/notifications/messages", headers=bearer(attendee))), "notification")
            assert call("/api/tickets/check-in", {"code": issued[0]["code"]}, bearer(organizer))["status"] == "CHECKED_IN"
            print("PASS: fresh Compose startup, event approval, booking, ticket, dashboard, notification and check-in", flush=True)

            race_event = call("/api/availability/events", {"title": "Clean start last-seat race", "description": "",
                              "venue": "Room", "city": "Rabat", "category": "Workshop",
                              "starts_at": (datetime.now(timezone.utc) + timedelta(days=2)).isoformat()}, bearer(organizer))
            race_id = race_event["event_id"]
            last_ticket = call(f"/api/availability/events/{race_id}/ticket-types", {"name": "Last seat", "capacity": 1,
                               "price_minor": 500, "currency": "MAD"}, bearer(organizer))
            call(f"/api/availability/events/{race_id}/transitions/submit", {}, bearer(organizer))
            call(f"/api/availability/events/{race_id}/transitions/approve", {}, bearer(admin))
            racers = [actor("attendee"), actor("attendee")]
            barrier = Barrier(2)

            def book_last_seat(token):
                barrier.wait(timeout=10)
                return call("/api/orders/orders", {"event_id": race_id, "ticket_type_id": last_ticket["ticket_type_id"],
                            "quantity": 1}, {**bearer(token), "Idempotency-Key": str(uuid4())})["order_id"]

            with ThreadPoolExecutor(max_workers=2) as pool:
                race_orders = list(pool.map(book_last_seat, racers))

            def final_status(index):
                result = call(f"/api/orders/orders/{race_orders[index]}", headers=bearer(racers[index]))["status"]
                return result if result in {"CONFIRMED", "CANCELLED"} else None

            statuses = [wait_for(lambda index=i: final_status(index), f"race order {i}") for i in range(2)]
            assert sorted(statuses) == ["CANCELLED", "CONFIRMED"], statuses
            wait_for(lambda: call(f"/api/dashboard/events/{race_id}", headers=bearer(organizer))["tickets_sold"] == 1,
                     "last-seat projection")
            print("PASS: two booking workers and concurrent last-seat requests produced one confirmed order", flush=True)
        finally:
            if started:
                print("Removing only the isolated project's containers, network, fresh volumes and local build tags...", flush=True)
                compose("down", "--volumes", "--remove-orphans", "--rmi", "local", timeout=180)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", type=Path, help="Test a previously packaged working snapshot")
    main(parser.parse_args().archive)
