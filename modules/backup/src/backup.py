#!/usr/bin/env python3
"""The nightly backup: settings and databases of every app in one file. Nothing is stopped; databases are copied safely.

    sudo python3 /usr/local/lib/homelab/backup.py            make one now
    sudo python3 /usr/local/lib/homelab/backup.py --list     what goes in
"""
from __future__ import annotations

import contextlib
import fcntl
import fnmatch
import gzip
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
import urllib.parse
from datetime import date, datetime
from pathlib import Path

CFG = json.loads(Path(os.environ.get("BACKUP_CONFIG", "/etc/homelab/backup.json")).read_text())
STATUS = Path(os.environ.get("BACKUP_STATUS", "/var/lib/homelab/backup.json"))
SKIP = {"__pycache__", "node_modules", "lost+found"}
OUT = Path(CFG["out"]) / "settings"


def say(ok, text, **more):
    STATUS.parent.mkdir(parents=True, exist_ok=True)
    STATUS.write_text(json.dumps({"at": time.time(), "ok": ok, "text": text, **more}))
    STATUS.chmod(0o644)
    print(("OK: " if ok else "FAILED: ") + text)


def worth_keeping(days: list[date], today: date) -> dict[str, set[date]]:
    """The last 7 days, 8 Sundays, and the first one of each month for a year."""
    first = {}
    for d in sorted(days):
        first.setdefault((d.year, d.month), d)
    return {"daily": {d for d in days if (today - d).days < 7}, "weekly": {d for d in days if d.weekday() == 6 and (today - d).days < 57},
            "monthly": {d for d in first.values() if (today.year - d.year) * 12 + today.month - d.month < 12}}


def files(top: Path, skip: list[str], folders: list):
    """Every file; the folders themselves (also empty ones) go in `folders`, because their owner and rights matter when it's put back."""
    if top.is_file():
        yield top
        return
    for d, dirs, names in os.walk(top):
        folders.append(Path(d))
        dirs[:] = [x for x in dirs if x not in SKIP and not any(fnmatch.fnmatch(x, s) for s in skip)]
        for n in names:
            p = Path(d) / n
            if not any(fnmatch.fnmatch(n, s) for s in skip) and not p.is_socket() and not p.is_fifo():
                yield p


def is_sqlite(p: Path) -> bool:
    try:
        with open(p, "rb") as f:
            return p.stat().st_size > 511 and f.read(16) == b"SQLite format 3\0"
    except OSError:
        return False


DOCKER = ["docker", "-H", "unix:///var/run/docker.sock"]


def switched_off() -> dict:
    """Apps the owner switched off on the dashboard."""
    try:
        return json.loads(Path(CFG["off"]).read_text()).get("off") or {}
    except (OSError, ValueError, KeyError):
        return {}


@contextlib.contextmanager
def awake(app: str, container: str):
    """An app that's switched off still has things worth keeping. Its database runs for a moment then, and stops again."""
    if app not in switched_off() or subprocess.run([*DOCKER, "inspect", "-f", "{{.State.Running}}", container], capture_output=True, text=True).stdout.strip() != "false":
        yield
        return
    subprocess.run([*DOCKER, "start", container], capture_output=True, timeout=300)
    try:
        for _ in range(60):
            if subprocess.run([*DOCKER, "exec", container, "pg_isready"], capture_output=True).returncode == 0:
                break
            time.sleep(2)
        yield
    finally:
        subprocess.run([*DOCKER, "stop", container], capture_output=True, timeout=300)


def get_ready():
    """A run that was missed while the computer was off starts right after it's on, before the drives and Docker are there. So it waits for them."""
    need = {pg["container"] for a in CFG["apps"] for pg in a.get("postgres", []) if a["id"] not in switched_off()}
    for n in range(60):
        gone = [m for m in CFG["mounts"] if not os.path.ismount(m)]
        up = subprocess.run(["docker", "-H", "unix:///var/run/docker.sock", "ps", "--format", "{{.Names}}"], capture_output=True, text=True).stdout.split() if need else []
        if not gone and need <= set(up):
            break
        if n == 0 and float(Path("/proc/uptime").read_text().split()[0]) > 1200:
            break                                  # it has been on for a while: what isn't there now won't come
        time.sleep(10)
    if gone:
        raise RuntimeError(f"the drive {gone[0]} isn't there")


def main():
    lock = open("/run/homelab-backup.lock", "w") if os.geteuid() == 0 else tempfile.TemporaryFile("w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return print("already running")
    for _ in range(4 * 60):                    # the wizard is being updated: the apps are half one version and half the other
        if not Path("/var/lib/homelab/wizard-busy").exists():
            break
        time.sleep(60)
    get_ready()
    OUT.mkdir(parents=True, exist_ok=True)
    os.chown(CFG["out"], CFG["uid"], CFG["gid"])
    OUT.chmod(0o700)
    os.chown(OUT, CFG["uid"], CFG["gid"])
    problems, copies, checked = [], [], 0
    with tempfile.TemporaryDirectory(dir=OUT, prefix=".busy-") as tmp:
        tmp = Path(tmp)
        plain = tmp / "plain.list"            # files that are copied as they are
        stage = tmp / "stage"                 # safe copies of databases, on the same path as the original
        stage.mkdir()
        with open(plain, "wb") as lst:
            def add(p):
                lst.write(os.fsencode(str(p)) + b"\0")
            tops = [(Path(x), [], "") for x in CFG["keep"]]
            for a in CFG["apps"]:
                tops += [(Path(x), a.get("exclude", []), a["id"]) for x in a.get("paths", [])]
            for top, skip, whose in tops:
                if not top.exists():
                    if whose:
                        problems.append(f"{whose}: {top} isn't there")
                    continue
                dbs, folders = set(), []
                all_files = list(files(top, skip, folders))
                for p in folders:
                    add(p)
                for p in all_files:
                    if p.name.endswith(("-wal", "-shm", "-journal")) or not is_sqlite(p):
                        continue
                    dst = stage / "files" / str(p).lstrip("/")
                    dst.parent.mkdir(parents=True, exist_ok=True)
                    try:
                        src = sqlite3.connect("file:" + urllib.parse.quote(str(p)) + "?mode=ro", uri=True, timeout=30)
                        new = sqlite3.connect(dst)
                        src.backup(new)
                        whole = new.execute("pragma quick_check").fetchone()[0]
                        new.close()
                        src.close()
                        st = p.stat()
                        os.chown(dst, st.st_uid, st.st_gid)
                        dst.chmod(st.st_mode & 0o7777)
                        dbs |= {str(p) + s for s in ("", "-wal", "-shm", "-journal")}
                        checked += 1
                        if whole != "ok":
                            problems.append(f"{p.name} is damaged: {whole[:80]}")
                    except (sqlite3.Error, OSError) as e:
                        dst.unlink(missing_ok=True)
                        problems.append(f"{p.name}: {e}")
                for p in all_files:
                    if str(p) not in dbs:
                        add(p)
        for a in CFG["apps"]:
            for pg in a.get("postgres", []):
                d = stage / "databases"
                d.mkdir(exist_ok=True)
                f = d / f"{pg['container']}.sql.gz"
                with awake(a["id"], pg["container"]), subprocess.Popen(["docker", "-H", "unix:///var/run/docker.sock", "exec", pg["container"], "pg_dump", "--clean", "--if-exists", "-U", pg["user"], pg["db"]],
                                      stdout=subprocess.PIPE, stderr=subprocess.PIPE) as p, gzip.open(f, "wb", 5) as g:
                    shutil.copyfileobj(p.stdout, g)
                    err = p.stderr.read().decode(errors="replace")
                if p.returncode:
                    problems.append(f"database of {a['id']}: {err.strip()[-150:]}")
                    f.unlink()
                else:
                    checked += 1
            if a.get("command") and a["id"] not in switched_off():         # it makes a copy for people to read; the real thing is in its files
                c, *cmd = a["command"]
                r = subprocess.run(["docker", "-H", "unix:///var/run/docker.sock", "exec", "-u", str(CFG["uid"]), c, *cmd], capture_output=True, text=True, timeout=7200)
                if r.returncode:
                    problems.append(f"{a['id']}: {(r.stderr or r.stdout).strip()[-150:]}")
            copies += [(Path(x), f"{a['id']}") for x in a.get("copy", [])]
        shutil.copy2(Path(os.environ.get("BACKUP_CONFIG", "/etc/homelab/backup.json")), stage / "backup.json")
        out = OUT / f"homelab-{date.today():%Y-%m-%d}.tar.zst"
        part = tmp / "new.tar.zst"
        # only files from the stage: its folders are made here and would take the place of the real ones, with the wrong owner
        staged = tmp / "stage.list"
        staged.write_bytes(b"".join(os.fsencode(str(p.relative_to(stage))) + b"\0" for p in sorted(stage.rglob("*")) if p.is_file()))
        r = subprocess.run(["tar", "--create", "--zstd", "--file", str(part), "--ignore-failed-read", "--warning=no-file-changed", "--warning=no-file-removed", "--numeric-owner",
                            "--transform", "s,^/,files/,S", "--absolute-names", "--no-recursion", "--null", "--files-from", str(plain), "-C", str(stage), "--files-from", str(staged)],
                           capture_output=True, text=True, env={**os.environ, "LC_ALL": "C"})
        unread = [x for x in r.stderr.splitlines() if re.search(r"Cannot (open|read|stat)|Read error", x) and "No such file" not in x]
        if unread:
            problems.append(f"{len(unread)} files can't be read, the first: {unread[0].removeprefix('tar: ')[:120]}")
        if r.returncode > 1 or not part.exists():
            raise RuntimeError(f"packing failed: {r.stderr.strip()[-200:]}")
        # a backup that can't be read is no backup: read all of it back before it counts
        r = subprocess.run(["tar", "--list", "--zstd", "--absolute-names", "--file", str(part)], capture_output=True, text=True, errors="replace")
        inside = sum(1 for x in r.stdout.splitlines() if not x.endswith("/"))
        if r.returncode or not inside:
            raise RuntimeError(f"the new backup can't be read back: {r.stderr.strip()[-200:]}")
        part.chmod(0o600)
        os.chown(part, CFG["uid"], CFG["gid"])
        if problems:                               # better than nothing, but it never takes the place of a whole one
            for old in sorted(OUT.glob("homelab-*.not-whole.tar.zst"))[:-1]:
                old.unlink()
            out = OUT / f"homelab-{date.today():%Y-%m-%d}.not-whole.tar.zst"
        part.replace(out)
    have = {}
    for f in OUT.glob("homelab-????-??-??.tar.zst"):
        try:
            have[datetime.strptime(f.name[8:18], "%Y-%m-%d").date()] = f
        except ValueError:
            continue
    keep = worth_keeping(list(have), date.today())
    if not problems:                               # as long as something is wrong, the older ones stay
        for d in set(have) - set().union(*keep.values()):
            have[d].unlink()
        newest = OUT / "homelab-newest.tar.zst"    # always the same name, for people who copy it to another computer
        newest.unlink(missing_ok=True)
        try:
            os.link(out, newest)
        except OSError:                            # this kind of drive can't give one file two names
            shutil.copy2(out, newest)
            os.chown(newest, CFG["uid"], CFG["gid"])
    for src in [Path(x) for x in CFG["copy"]] + [x for x, _ in copies]:
        if src.is_dir():
            dst = Path(CFG["out"]) / "copies" / (src.name if src.name != "export" else src.parent.name + " export")
            dst.mkdir(parents=True, exist_ok=True)
            r = subprocess.run(["rsync", "-a", f"{src}/", f"{dst}/"], capture_output=True, text=True)
            if r.returncode not in (0, 24):
                problems.append(f"copy of {src.name}: {r.stderr.strip()[-120:]}")
    size = out.stat().st_size / 1e6
    say(not problems, f"{size:.0f} MB" if not problems else "; ".join(problems)[:300], file=str(out), size=out.stat().st_size, files=inside, databases=checked,
        kept={k: len(v) for k, v in keep.items()})


if __name__ == "__main__":
    if "--list" in sys.argv:
        print(json.dumps(CFG, indent=1))
    else:
        try:
            main()
        except Exception as e:
            say(False, str(e)[:300])
            sys.exit(1)
