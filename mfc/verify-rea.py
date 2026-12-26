"""Check REA artifact evidence against the Windows build outputs."""

import hashlib
import json
from pathlib import Path
import subprocess
import sys

folder = Path(sys.argv[1] if len(sys.argv) > 1 else "build").resolve()
proof = json.loads((folder / "protection.json").read_text())
for name in ("DBMTCore.dll", "DBMigrationTool-MFC.exe"):
    path = folder / name
    report = subprocess.check_output(["rea", "inspect-artifact", str(path), "--format", "json"])
    subject = json.loads(report)["subject"]
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    if subject["format"] != "pe" or subject["digest"]["sha256"] != digest:
        raise SystemExit(f"Unexpected REA identity for {name}")
    if name == "DBMTCore.dll" and proof["dll"].lower() != digest:
        raise SystemExit("DLL does not match the Lyra build report")
    (folder / f"{name}.rea.json").write_bytes(report)
    print(name, digest)
