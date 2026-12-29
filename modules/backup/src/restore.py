#!/usr/bin/env python3
"""Puts an app back the way it was in a nightly backup.

    sudo python3 /usr/local/lib/homelab/restore.py                      which backups and apps there are
    sudo python3 /usr/local/lib/homelab/restore.py APP                  that app, from the newest backup
    sudo python3 /usr/local/lib/homelab/restore.py APP --file FILE      from this one

Nothing is thrown away: what the app has now is set aside next to it, with .before-restore and the time behind its name.
A whole new computer? Start the wizard there and choose "I have a backup". It uses this same program.
"""
from __future__ import annotations

import argparse
import json
import os
import shlex
import shutil
import subprocess
import sys
import time
from pathlib import Path

NOW = Path(os.environ.get("BACKUP_CONFIG", "/etc/homelab/backup.json"))
DOCKER = ["docker", "-H", "unix:///var/run/docker.sock"]


class Stop(Exception):
    pass


def run(*cmd, **kw) -> subprocess.CompletedProcess:
    return subprocess.run([str(c) for c in cmd], capture_output=True, text=True, errors="replace", **kw)


def filled(p: Path) -> bool:
    """Is there really something in it? Empty folders don't count."""
    return p.is_file() or p.is_dir() and any(names for _, _, names in os.walk(p))


def inside(file: Path) -> dict:
    """What the backup says about itself."""
    r = run("tar", "-xO", "--zstd", "-f", file, "backup.json")
    try:
        return json.loads(r.stdout)
    except ValueError:
        raise Stop(f"{file} isn't a backup made by this server's nightly backup, or it's damaged. {r.stderr.strip()[-150:]}") from None


def take(file: Path, name: str, to: Path, strip: int) -> bool:
    """Unpacks one folder or file. False when it isn't in there."""
    r = run("tar", "-x", "--zstd", "--numeric-owner", "-p", "-f", file, "-C", to, f"--strip-components={strip}", name)
    if "Not found in archive" in r.stderr:
        return False
    if r.returncode:
        raise Stop(f"unpacking went wrong: {r.stderr.strip()[-200:]}")
    return True


class App:
    def __init__(self, aid: str, file: Path, then: dict, now: dict, fill: bool):
        find = lambda c: next((a for a in c["apps"] if a["id"] == aid), None)          # noqa: E731
        self.id, self.file, self.then, self.now, self.fill = aid, file, then, now, fill
        self.a, self.b = find(then), find(now)
        if not self.a or not self.b:
            raise Stop(f"'{aid}' isn't in " + ("this backup." if not self.a else "this server. Add it with the wizard first."))
        self.stack = Path(now["stacks"]) / aid
        self.docker = any(self.stack.glob("compose*.yml"))
        self.stamp = time.strftime(".before-restore-%Y-%m-%d-%H%M")
        self.kept = False
        self.copies = next((d for d in (file.resolve().parent.parent / "copies", Path(now["out"]) / "copies") if d.is_dir()), None)

    def compose(self, *a, need=True):
        r = run(*DOCKER, "compose", *a, cwd=self.stack)
        if r.returncode and need:
            raise Stop((r.stderr or r.stdout).strip()[-300:])
        return r

    def importing(self) -> Path | None:
        """Its files are gone but there is a copy it made itself (with everything in it): then that is read in by the app."""
        i = self.b.get("import")
        d = self.copies / i["from"] if i and self.copies else None
        return d if d and (d / "manifest.json").exists() and not filled(Path(i["if_empty"])) else None

    def aside(self, p: Path):
        if p.exists():
            if filled(p):
                p.rename(p.with_name(p.name + self.stamp))
                print(f"  what was there is now {p.name + self.stamp}", flush=True)
            else:
                shutil.rmtree(p) if p.is_dir() else p.unlink()

    def owner(self, p: Path):
        for what, old, new in (("uid", self.then["uid"], self.now["uid"]), ("gid", self.then["gid"], self.now["gid"])):
            if old != new:
                run("find", p, f"-{what}", old, "-exec", "chown" if what == "uid" else "chgrp", "-h", new, "{}", "+")

    def bring(self):
        if self.docker and not self.fill:
            print("  stopping it", flush=True)
            self.compose("stop")
        if self.importing():
            print("  its files come back when it runs", flush=True)
        else:
            for old, new in zip(self.a.get("paths", []), self.b.get("paths", [])):
                self.path(old, Path(new))
        for old, new in zip(self.a.get("postgres", []), self.b.get("postgres", [])):
            self.database(old, new)

    def path(self, old: str, new: Path):
        if self.fill and filled(new):
            self.kept = True
            return print(f"  {new} is still on the drive: kept", flush=True)
        name = "files/" + old.strip("/")
        tmp = new.with_name(f".{new.name}.coming")
        shutil.rmtree(tmp, ignore_errors=True)
        new.parent.mkdir(parents=True, exist_ok=True)
        tmp.mkdir()
        # one level less, so a folder and a single file both end up in tmp under their own name
        if not take(self.file, name, tmp, name.count("/")):
            shutil.rmtree(tmp)
            return print(f"  {old} isn't in this backup", flush=True)
        self.owner(tmp)
        self.aside(new)
        (tmp / Path(old).name).rename(new)
        shutil.rmtree(tmp)
        if self.fill and new.parent.stat().st_uid == 0 != self.now["uid"]:
            os.chown(new.parent, self.now["uid"], self.now["gid"])
        return print(f"  {new}", flush=True)

    def database(self, old: dict, new: dict):
        data, busy = Path(new["data"]), Path(new["data"] + ".loading")
        if self.fill and filled(data) and not busy.exists():
            self.kept = True
            return print(f"  its database is still on the drive ({data}): kept", flush=True)
        tmp = data.with_name(f".{data.name}.sql")
        shutil.rmtree(tmp, ignore_errors=True)
        tmp.mkdir(parents=True)
        try:
            if not take(self.file, f"databases/{old['container']}.sql.gz", tmp, 1):
                raise Stop("its database isn't in this backup")
            dump = tmp / f"{old['container']}.sql.gz"
            if busy.exists():
                shutil.rmtree(data, ignore_errors=True)          # half filled by an earlier try
            busy.touch()
            self.aside(data)
            data.mkdir(parents=True)
            os.chown(data, self.now["uid"], self.now["gid"])
            print("  loading its database", flush=True)
            self.compose("up", "-d", new["service"])
            c, u = new["container"], new["user"]
            for again in (True, False):                          # the very first start restarts itself once
                for _ in range(200):
                    if run(*DOCKER, "exec", c, "pg_isready", "-U", u).returncode == 0:
                        break
                    time.sleep(3)
                if again:
                    time.sleep(8)
            sed = " | sed " + shlex.quote("s/SELECT pg_catalog.set_config('search_path', '', false);/SELECT pg_catalog.set_config('search_path', 'public, pg_catalog', true);/g") if new.get("search_path") else ""
            # all of it or nothing: a half-loaded database would look fine and miss things
            r = run("bash", "-c", f"set -o pipefail; gunzip -c \"$1\"{sed} | {' '.join(DOCKER)} exec -i {c} psql -q -U {u} -d {new['db']} --single-transaction --set ON_ERROR_STOP=on >/dev/null", "x", dump)
            if r.returncode:
                raise Stop("its database didn't load: " + r.stderr.strip()[-300:])
            busy.unlink()
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def after(self):
        """When it runs: an app that reads its own copy back."""
        d = self.importing()
        if not d:
            return
        c, *cmd = self.b["import"]["command"]
        print("  waiting until it's ready to read its files", flush=True)
        for _ in range(540):
            if run(*DOCKER, "inspect", "-f", "{{.State.Health.Status}}", c).stdout.strip() == "healthy":
                break
            time.sleep(5)
        to = Path(self.b["copy"][0])
        r = run("rsync", "-a", f"{d}/", f"{to}/")
        run("chown", "-R", f"{self.now['uid']}:{self.now['gid']}", to)
        print("  putting its files back", flush=True)
        for wait in (30, 60, 120, 0):
            r = run(*DOCKER, "exec", "-u", self.now["uid"], c, *cmd)
            if not r.returncode or "database is locked" not in r.stdout + r.stderr:
                break
            time.sleep(wait)
        if r.returncode:
            raise Stop(f"it couldn't read its own copy: {(r.stderr or r.stdout).strip()[-300:]}")


def files(file: Path, then: dict, now: dict):
    """Second copies of your own files, for folders that are empty now."""
    top = file.resolve().parent.parent / "copies"
    for key, old in then.get("folders", {}).items():
        d, to = top / Path(old).name, Path(now["folders"].get(key, "/nowhere"))
        if old in then["copy"] and filled(d) and key in now["folders"] and not filled(to):
            print(f"  {key}: copying them back, this can take hours", flush=True)
            to.mkdir(parents=True, exist_ok=True)
            r = run("rsync", "-a", f"{d}/", f"{to}/")
            if r.returncode:
                raise Stop(f"copying {key} back went wrong: {r.stderr.strip()[-200:]}")
            os.chown(to, now["uid"], now["gid"])


def newest(now: dict) -> list[Path]:
    return sorted((Path(now["out"]) / "settings").glob("homelab-????-??-??.tar.zst"), reverse=True)


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("app", nargs="?")
    p.add_argument("--file", type=Path)
    p.add_argument("--yes", action="store_true", help="don't ask")
    p.add_argument("--stage", choices=["bring", "after", "files"], help=argparse.SUPPRESS)      # for the wizard, which starts the app itself
    o = p.parse_args()
    if os.geteuid() and "BACKUP_CONFIG" not in os.environ:
        print("Start it with sudo in front.")
        return 1
    now = json.loads(NOW.read_text())
    if not o.app and not o.stage:
        have = newest(now)
        print("Backups, newest first:\n" + "\n".join(f"  {f}  ({f.stat().st_size / 1e6:.0f} MB)" for f in have[:25]) if have else "There are no backups yet.")
        print("\nApps:  " + ", ".join(a["id"] for a in now["apps"] if a.get("paths") or a.get("postgres")))
        print("\nPut one back:  sudo python3 /usr/local/lib/homelab/restore.py APP")
        return 0
    file = o.file or next(iter(newest(now)), None)
    if not file or not file.is_file():
        raise Stop(f"{file or 'a backup'} isn't there.")
    then = inside(file)
    if o.stage == "files":
        files(file, then, now)
        return 0
    app = App(o.app, file, then, now, fill=bool(o.stage))
    if o.stage:
        app.bring() if o.stage == "bring" else app.after()
        return 3 if app.kept else 0
    if not o.yes:
        print(f"{o.app} goes back to how it was in {file.name}. What it has now is set aside, not thrown away.")
        if input("Go on? [y/N] ").strip().lower() not in ("y", "yes"):
            return 1
    app.bring()
    if app.docker:
        print("  starting it", flush=True)
        app.compose("up", "-d")
    app.after()
    print(f"{o.app} is back. Works? Then you can delete what ends in {app.stamp}.")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Stop as e:
        print(f"It didn't work: {e}")
        sys.exit(2)
