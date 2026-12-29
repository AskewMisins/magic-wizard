#!/usr/bin/env python3
"""Keeps a copy of one app's data while it's being updated, and puts it back when the new version doesn't work. A new version can change its
database in a way the old one can't read any more; then only the old data helps. The app is stopped while this runs.

Runs as the administrator (some files belong to other users), started by the server watch:  systemctl start homelab-keep@save-APP
"""
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

CFG = json.loads(Path(os.environ.get("KEEP_CONFIG", "/etc/homelab/keep.json")).read_text())
STATUS = Path(os.environ.get("KEEP_STATUS", "/var/lib/homelab/keep.json"))
ALWAYS = ["cache", "models", "ollama", "logs", "log", "transcodes", "metadata"]       # big, and made or downloaded again by itself


def say(ok: bool, text: str):
    STATUS.parent.mkdir(parents=True, exist_ok=True)
    STATUS.write_text(json.dumps({"what": sys.argv[1], "ok": ok, "text": text}))
    STATUS.chmod(0o644)
    sys.exit(0 if ok else 1)


def copy(src: Path, dst: Path, skip: list[str], *extra) -> subprocess.CompletedProcess:
    return subprocess.run(["rsync", "-aHAX", "--numeric-ids", "--delete", *extra, *[f"--exclude={x}" for x in skip], f"{src}/", f"{dst}/"], capture_output=True, text=True)


def main():
    verb, _, app = sys.argv[1].partition("-")
    if verb not in ("save", "back", "drop") or app not in CFG["what"]:
        say(False, "unknown app")
    top, what = Path(CFG["apps"]), CFG["what"][app]
    kept, skip = top / ".before-update" / app, [*ALWAYS, *what["exclude"]]
    if verb == "drop":
        shutil.rmtree(kept, ignore_errors=True)
        say(True, "gone")
    if verb == "back":
        if not (kept / ".whole").exists():
            say(False, "there is no whole copy of its data")
        for f in json.loads((kept / ".whole").read_text()):
            r = copy(kept / f, top / f, skip, "--ignore-times")          # not by size and date alone: both can be the same after a change
            if r.returncode:
                say(False, r.stderr.strip()[-200:])
        say(True, "back")
    here = [f for f in what["folders"] if (top / f).is_dir()]
    kept.mkdir(parents=True, exist_ok=True)
    kept.parent.chmod(0o700)
    (kept / ".whole").unlink(missing_ok=True)
    size = 0
    for f in here:
        r = copy(top / f, kept / f, skip, "--dry-run", "--stats")
        size += next((int(re.sub(r"\D", "", x.split(":")[1].split()[0])) for x in r.stdout.splitlines() if x.startswith("Total transferred file size")), 0)
    s = os.statvfs(top)
    if s.f_bavail * s.f_frsize < size * 1.1 + 2e9:
        shutil.rmtree(kept, ignore_errors=True)
        say(False, f"there isn't enough room to keep a copy of its data first ({size / 1e9:.1f} GB)")
    for f in here:
        r = copy(top / f, kept / f, skip)
        if r.returncode:
            shutil.rmtree(kept, ignore_errors=True)
            say(False, "keeping a copy of its data didn't work: " + r.stderr.strip()[-150:])
    (kept / ".whole").write_text(json.dumps(here))
    say(True, f"{size / 1e6:.0f} MB kept")


main()
