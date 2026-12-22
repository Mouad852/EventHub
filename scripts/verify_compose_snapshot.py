"""Check Compose configuration in an isolated copy without local secrets or volumes."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile


ROOT = Path(__file__).resolve().parents[1]
DOCKER = shutil.which("docker") or r"C:\Program Files\Docker\Docker\resources\bin\docker.exe"


def main():
    listing = subprocess.run(
        ["git", "ls-files", "--cached", "--others", "--exclude-standard", "-z"],
        cwd=ROOT, check=True, capture_output=True,
    ).stdout
    files = {Path(os.fsdecode(name)) for name in listing.split(b"\0") if name}
    with tempfile.TemporaryDirectory(prefix="eventhub-compose-check-") as temporary:
        snapshot = Path(temporary)
        for relative in files:
            if relative.is_absolute() or ".." in relative.parts or relative.parts[0] in {"output", "tmp"}:
                continue
            source = ROOT / relative
            if source.is_file():
                target = snapshot / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source, target)
        shutil.copy2(snapshot / ".env.example", snapshot / ".env")
        env = {key: value for key, value in os.environ.items()
               if not key.startswith(("EVENTHUB_", "IDENTITY_ADMIN_", "NOTIFICATION_", "COMPOSE_"))
               and key != "PROMETHEUS_METRICS_TOKEN"}
        result = subprocess.run([DOCKER, "compose", "config", "--quiet"], cwd=snapshot, env=env,
                                capture_output=True, text=True, timeout=60)
        if result.returncode:
            raise RuntimeError("Compose configuration failed in isolated snapshot; check the sample configuration and Compose version")
    print("PASS: Compose configuration resolves in an isolated snapshot using .env.example")
    print("NOTE: configuration validation does not build images or prove a clean startup")


if __name__ == "__main__":
    main()
