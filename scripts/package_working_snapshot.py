"""Package a reviewable working-tree snapshot without local credentials or Git data."""
from datetime import datetime, timezone
import os
from pathlib import Path
import re
import subprocess
from zipfile import ZIP_DEFLATED, ZipFile


ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / "output" / "submission" / "EventHub-working-snapshot.zip"
REPORT = ROOT / "output" / "report-inpt" / "EventHub-report.pdf"
SKIP_PARTS = {".git", ".venv", "node_modules", "__pycache__", "tmp", "output"}
KEY_MARKERS = re.compile(rb"(?:AKIA|ASIA)[A-Z0-9]{16}|-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----")


def safe_file(relative):
    if relative.is_absolute() or ".." in relative.parts or not relative.parts:
        return False
    parts = [part.lower() for part in relative.parts]
    if any(part in SKIP_PARTS for part in parts):
        return False
    name = parts[-1]
    if name.startswith(".eventhub-aws") or (name.startswith(".env") and name != ".env.example"):
        return False
    if name.endswith((".pem", ".key", ".p12", ".pfx")):
        return False
    return True


def main():
    if not REPORT.is_file():
        raise RuntimeError("Generate the INPT report PDF before packaging")
    result = subprocess.run(["git", "ls-files", "--cached", "--others", "--exclude-standard", "-z"],
                            cwd=ROOT, check=True, capture_output=True)
    paths = sorted({Path(os.fsdecode(raw)) for raw in result.stdout.split(b"\0") if raw and safe_file(Path(os.fsdecode(raw)))})
    included = []
    for relative in paths:
        source = ROOT / relative
        if not source.is_file():
            continue
        if not source.resolve().is_relative_to(ROOT.resolve()):
            raise RuntimeError(f"Refusing to package a file outside the project: {relative}")
        if source.suffix.lower() not in {".png", ".jpg", ".jpeg", ".pdf", ".avif", ".ico"}:
            if KEY_MARKERS.search(source.read_bytes()):
                raise RuntimeError(f"Possible private key or AWS access key found in {relative}; review before packaging")
        included.append(relative)
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    with ZipFile(OUTPUT, "w", compression=ZIP_DEFLATED, compresslevel=6) as archive:
        for relative in included:
            archive.write(ROOT / relative, "EventHub/" + relative.as_posix())
        archive.write(REPORT, "EventHub/report/EventHub-report.pdf")
        archive.writestr("EventHub/WORKING-SNAPSHOT.txt", (
            "Working-tree snapshot for review, not a final submitted release.\n"
            f"Generated UTC: {datetime.now(timezone.utc).isoformat()}\n"
            "Includes uncommitted project files and the current report draft.\n"
            "Local .env, AWS state, virtual environments, temporary files and Git metadata are excluded.\n"
            "Review requirements, secrets and the final submission revision before sharing.\n"
        ))
    with ZipFile(OUTPUT) as archive:
        bad = archive.testzip()
        if bad:
            raise RuntimeError(f"Archive integrity check failed: {bad}")
    print(f"Wrote {OUTPUT} ({len(included)} project files plus report and snapshot note)")
    print("This is a working snapshot; no Git commit or push was made.")


if __name__ == "__main__": main()
