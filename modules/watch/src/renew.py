#!/usr/bin/env python3
"""A newer version of the wizard itself, with a copy of everything first and a way back.

    sudo homelab-back                                           back to how it was before the last update of the wizard
    systemctl start homelab-wizard@2.1.service                  update to version 2.1 (what the button on the dashboard does)

Runs as the administrator. Only takes a release that's signed with the makers' key; that key came with the wizard and isn't on the download site, so
somebody who breaks in there can't put a program of his own on your server. The apps are off while it copies and updates: then the copy is exact.

The first thing an update does is set itself aside in homelab-goback. Going back uses that one, so it also works when the new version is broken.
"""
from __future__ import annotations

import fcntl
import glob
import http.client
import hashlib
import json
import os
import pwd
import re
import shutil
import signal
import string
import subprocess
import sys
import threading
import time
import traceback
import urllib.error
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
TOP = Path(os.environ.get("RENEW_TOP", "/"))              # another place in the tests
CFG_FILE = HERE / "wizard.json" if (HERE / "wizard.json").exists() else TOP / "etc/homelab/wizard.json"
VAR = TOP / "var/lib/homelab"
STATUS, BUSY, LOG, NEW = VAR / "wizard.json", VAR / "wizard-busy", VAR / "wizard-update.log", VAR / "release"
NOW = TOP / "run/homelab-wizard.json"                     # in memory: how it goes, for when the system drive is so full that nothing can be written down
ROOM = VAR / "room-for-going-back"                        # on a full drive you can't even write down that you're going back
KIT = TOP / "usr/local/lib/homelab-goback"
UNITS = TOP / "etc/systemd/system"
SUDO = TOP / "etc/sudoers.d/homelab-updating"
DOCKER = ["docker", "-H", "unix:///var/run/docker.sock"]
SKIP = ["cache", "models", "ollama", "logs", "log", "transcodes", "metadata"]       # big, and made or downloaded again by itself
# what the wizard writes outside your own folders
SYSTEM = ["etc/homelab", "usr/local/lib/homelab", "etc/systemd/system/homelab-*", "etc/systemd/system/*.wants/homelab-*", "etc/polkit-1/rules.d/50-homelab-*",
          "etc/systemd/system/docker.service.d", "etc/systemd/system/containerd.service.d", "etc/systemd/system/tailscaled.service.d", "etc/docker/daemon.json",
          "etc/containerd/config.toml", "etc/sysctl.d/9?-homelab-*", "etc/systemd/zram-generator.conf", "etc/systemd/system.conf.d/homelab-*",
          "etc/modules-load.d/homelab-*", "etc/apt/apt.conf.d/52homelab-*"]
DOCKERS = ("etc/systemd/system/docker.service.d/", "etc/systemd/system/containerd.service.d/", "etc/docker/", "etc/containerd/")
LASTS = 30 * 86400                                        # how long the copy stays


class Stop(Exception):
    """Can't go on. The text is shown to the person."""


def run(*cmd, timeout=3600, **kw) -> subprocess.CompletedProcess:
    if cmd[0] == "systemctl":                             # must never hold up going back; it carries on by itself after this
        timeout = min(timeout, 180)
    try:
        return subprocess.run([str(c) for c in cmd], capture_output=True, text=True, errors="replace", timeout=timeout, **kw)
    except subprocess.TimeoutExpired:
        return subprocess.CompletedProcess(cmd, 124, "", f"{cmd[0]} took too long")
    except FileNotFoundError:
        return subprocess.CompletedProcess(cmd, 127, "", f"{cmd[0]} isn't there")


def load(p: Path, default):
    try:
        return json.loads(p.read_text())
    except (OSError, ValueError):
        return default


def put(p: Path, text: str, mode: int = 0o644):
    """All of it or nothing, and really on the drive: the power may go right after this."""
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name("." + p.name + ".new")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode)
    try:
        with os.fdopen(fd, "w") as f:
            f.write(text)
            f.flush()
            os.fchmod(f.fileno(), mode)
            os.fsync(f.fileno())
        tmp.replace(p)
    except OSError:
        tmp.unlink(missing_ok=True)
        raise
    d = os.open(p.parent, os.O_RDONLY)
    os.fsync(d)
    os.close(d)


def parts(v: str) -> tuple:
    m = re.fullmatch(r"v?(\d{1,4})\.(\d{1,4})(?:\.(\d{1,4}))?", (v or "").strip())
    return tuple(int(x or 0) for x in m.groups()) if m else ()


def log(text: str):
    print(text.rstrip(), flush=True)
    try:
        with open(LOG, "a") as f:
            os.fchmod(f.fileno(), 0o600)
            f.write(f"{time.strftime('%F %T')} {text.rstrip()}\n")
    except OSError:                                       # a full drive must not stop this
        pass


def sums(top: Path) -> dict[str, str]:
    """A fingerprint of every file, to see later whether the copy is still what it was."""
    out = {}
    for d, _, names in os.walk(top):
        for n in names:
            p = Path(d) / n
            if p.is_symlink() or not p.is_file() or p.parent == top:
                continue
            h = hashlib.blake2b(digest_size=16)
            with open(p, "rb") as f:
                while x := f.read(1 << 20):
                    h.update(x)
            out[str(p.relative_to(top))] = h.hexdigest()
    return out


def mark(p: Path) -> str:
    """The fingerprint in files.json."""
    return hashlib.sha256(p.read_bytes()).hexdigest()[:16].translate(str.maketrans(string.digits, "ghijklmnop"))


def plain(err: str) -> str:
    """What a program complained about, short enough for a person."""
    if "No space left" in err or "Errno 28" in err:
        return "there's no room left on the drive"
    return re.sub(r"\[Errno -?\d+\] ", "", err).strip()[-200:]


def size(p: Path, skip=()) -> int:
    n = 0
    for d, dirs, names in os.walk(p):
        dirs[:] = [x for x in dirs if x not in skip]
        for x in names:
            try:
                n += os.lstat(os.path.join(d, x)).st_blocks * 512
            except OSError:
                pass
    return n


class Renew:
    def __init__(self):
        self.c = load(CFG_FILE, {})
        if not self.c.get("apps"):
            raise Stop("I can't find the settings of this server. Start the wizard once more, then try again.")
        self.work, self.root = Path(self.c["work"]), Path(self.c["root"])
        self.stacks = self.work / "stacks"
        self.keep = Path(self.c["apps"]) / ".before-wizard"
        self.s = load(STATUS, {})
        self.tight = threading.Event()                    # the drive with the apps got full during the update

    # ── telling how it goes ──
    def say(self, stage: str = "", **more):
        if stage:
            log("== " + stage)
            self.s.update(stage=stage, since=time.time())
        self.s.update(more)
        try:
            put(STATUS, json.dumps(self.s))
            NOW.unlink(missing_ok=True)
        except OSError as e:
            log(f"   couldn't write down how it goes: {e}")
            try:
                put(NOW, json.dumps(self.s))
            except OSError:
                pass

    def end(self, result: str, text: str, drop: bool = False):
        """Done. First that is written down, only then the copy goes: in the other order a power cut in between would leave it halfway with nothing to go on with."""
        k = None if drop else self.kept()
        ROOM.unlink(missing_ok=True)
        self.spare.unlink(missing_ok=True)
        BUSY.unlink(missing_ok=True)
        self.say(busy=False, stage="", phase="", hurt=result == "failed", result=result, text=text, at=time.time(), back=k and {"version": k["old"], "at": k["at"]})
        log(f"{result}: {text}")
        if drop:
            self.drop()

    @property
    def spare(self) -> Path:
        """A gigabyte on the drive with the apps, kept free for going back: an app that starts on a full drive can damage its own settings."""
        return Path(self.c["apps"]) / ".room-for-going-back"

    def full(self) -> bool:
        return self.free(self.c["apps"]) < 300e6

    @staticmethod
    def free(p) -> int:
        s = os.statvfs(p)
        return s.f_bavail * s.f_frsize

    def kept(self) -> dict | None:
        return load(self.keep / "kept.json", None)

    # ── the new version ──
    def fetch(self, version: str) -> Path:
        """Downloads one release and only unpacks it when the signature is right."""
        c, name = self.c, f"homelab-wizard-{version}.tar.gz"
        if not c.get("repo") or not c.get("key"):
            raise Stop("This wizard doesn't know where newer versions are.")
        shutil.rmtree(NEW, ignore_errors=True)
        NEW.mkdir(parents=True)
        for n in (name, name + ".sig"):
            url = f"{c['web']}/{c['repo']}/releases/download/v{version}/{n}"
            try:
                with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "homelab-wizard"}), timeout=60) as r, open(NEW / n, "wb") as f:
                    got, end = 0, time.time() + 1800
                    while chunk := r.read(1 << 16):
                        got += len(chunk)
                        if got > 60_000_000:
                            raise Stop("The download is far bigger than it should be, so I stopped.")
                        if time.time() > end:
                            raise Stop("The download is far too slow, so I stopped. Try again later.")
                        f.write(chunk)
                    if got != int(r.headers.get("Content-Length") or got):
                        raise Stop("Only a part of the download came in. Try again later.")
            except (OSError, ValueError, http.client.HTTPException) as e:
                raise Stop(f"The download didn't work ({plain(str(getattr(e, 'reason', e)))}). Is the internet there? Try again later.") from None
        put(NEW / "makers", f"homelab-wizard {c['key']}\n")
        with open(NEW / name, "rb") as f:
            r = run("ssh-keygen", "-Y", "verify", "-f", NEW / "makers", "-I", "homelab-wizard", "-n", "homelab-wizard", "-s", NEW / (name + ".sig"), stdin=f)
        if r.returncode:
            raise Stop("The signature on this version isn't right, so I didn't open it. Either the download got damaged, or it doesn't come from the makers of the wizard. "
                       "Try again later. Keeps it saying this? Then don't install it by hand either.")
        (NEW / "x").mkdir()
        r = run("tar", "-xzf", NEW / name, "-C", NEW / "x", "--no-same-owner", "--no-same-permissions")
        tree = NEW / "x/homelab-wizard"
        if r.returncode or not all((tree / x).exists() for x in ("wizard.sh", "engine/common.py", "modules/watch/module.json", "files.json")):
            raise Stop("The download isn't complete. Try again later.")
        m = re.search(r'^VERSION = "([\d.]+)"', (tree / "engine/common.py").read_text(), re.M)
        if not m or parts(m[1]) != parts(version):          # a signed older one under a new name
            raise Stop("What came in is another version than it says it is, so I didn't use it.")
        if parts(version) <= parts(self.c["version"]):
            raise Stop(f"You already have version {self.c['version']}.")
        return tree

    def as_user(self, tree: Path, *args, timeout=6 * 3600) -> int:
        """The wizard itself always runs as you. Its last line of JSON, if any, is in self.said."""
        u = pwd.getpwnam(self.c["user"])
        cmd = ["runuser", "-u", u.pw_name, "--", "env", "-i", f"HOME={u.pw_dir}", f"USER={u.pw_name}", f"LOGNAME={u.pw_name}", "LANG=C.UTF-8", f"HOMELAB_DIR={self.work}",
               "PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin", *[f"{k}={os.environ[k]}" for k in ("WIZ_TELEGRAM",) if k in os.environ], str(tree / "wizard.sh"), *args]
        self.said, self.last, end = "", "", time.time() + timeout
        with subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, text=True, errors="replace", cwd=tree, start_new_session=True) as p:
            self.group = p.pid
            for line in p.stdout:
                log("   " + line)
                self.last = line.strip()[:160] or self.last
                if line.startswith("{"):
                    self.said = line
                elif line[:1] in "…✓✗":
                    self.say(detail=line[2:].strip()[:160])
                if time.time() > end:
                    p.kill()
        self.group = 0
        return p.returncode

    def guard(self, over: threading.Event):
        """A drive that's full stays full. Without this the new version keeps trying for a quarter of an hour, with your apps off."""
        n = 0
        while not over.wait(10):
            n = n + 1 if self.full() else 0
            if n >= 4:
                self.tight.set()
                if getattr(self, "group", 0):
                    try:
                        os.killpg(self.group, signal.SIGKILL)
                    except OSError:
                        pass
                return

    def check(self, tree: Path):
        """Asks the new version whether it can do this without questions. Nothing is changed yet."""
        os.chmod(VAR, 0o755)
        code = self.as_user(tree, "--check-update", timeout=600)
        try:
            bad = json.loads(self.said)["errors"]
        except (ValueError, KeyError):
            raise Stop(f"The new version doesn't start on this computer (code {code}). Nothing was changed.") from None
        if bad:
            raise Stop("The new version needs something from you first: " + " ".join(bad)[:400] + " Nothing was changed.")

    # ── the apps ──
    def stacks_on(self, top: Path | None = None) -> list[Path]:
        return sorted(p.parent for p in (top or self.stacks).glob("*/.on") if (p.parent / "compose.yml").exists())

    def compose(self, stack: Path, *a, timeout=1800):
        return run(*DOCKER, "compose", *a, cwd=stack, timeout=timeout)

    def containers(self) -> dict[str, dict]:
        r = run(*DOCKER, "ps", "-a", "--format", "{{json .}}", timeout=120)
        if r.returncode:
            raise Stop("Docker doesn't answer: " + r.stderr.strip()[-150:])
        out = {}
        for x in r.stdout.splitlines():
            d = json.loads(x)
            m = re.search(r"com\.docker\.compose\.project\.working_dir=([^,]*)", d.get("Labels", ""))
            st = d.get("Status", "")
            out[d["Names"]] = {"stack": Path(m[1]).name if m and Path(m[1]).parent == self.stacks else "", "well": d.get("State") == "running" and "unhealthy" not in st and "starting" not in st,
                               "runs": d.get("State") in ("running", "restarting"), "falls": d.get("State") == "restarting"}
        return out

    def on(self) -> list[str]:
        """Apps with something running. One you switched off yourself stays off."""
        return sorted({c["stack"] for c in self.containers().values() if c["stack"] and c["runs"]})

    def well(self) -> list[str]:
        """Apps of which every part runs, and isn't ill."""
        by: dict[str, list] = {}
        for c in self.containers().values():
            if c["stack"]:
                by.setdefault(c["stack"], []).append(c["well"])
        return sorted(a for a, x in by.items() if all(x))

    def answers(self) -> bool:
        if not (self.stacks / "watch").exists():
            return True
        try:
            port = load(self.work / "watch/settings.json", {}).get("port", 8099)
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/hello", timeout=10) as r:
                return r.status == 200
        except (OSError, ValueError):
            return False

    def until_well(self, want: list[str], seconds: int = 900, most: int = 3600) -> list[str]:
        """Waits for these apps. A new version may first rebuild its database: as long as one keeps writing in its log it gets more time. -> the ones that don't run"""
        t0 = time.time()
        end, said, good, fell = t0 + seconds, None, 0, {}
        while True:
            try:
                bad = sorted(set(want) - set(self.well()))
            except Stop:                                    # Docker is busy, or just being started again
                bad = want or ["Docker"]
            if not self.answers():
                bad = [*bad, "the dashboard"]
            good = 0 if bad else good + 1
            if good >= 3 or time.time() > end:
                return bad
            if self.tight.is_set():
                return bad or ["something"]
            try:                                            # one that keeps falling over doesn't get well by waiting, however much it writes in its log
                for a in {c["stack"] for c in self.containers().values() if c["falls"]} & {*want}:
                    fell[a] = fell.get(a, 0) + 1
                if any(n >= 15 for n in fell.values()):
                    return bad
            except Stop:
                pass
            try:                                            # off altogether: nobody is going to start it, so waiting doesn't help
                if time.time() - t0 > 120 and set(want) - set(self.on()):
                    return bad
            except Stop:
                pass
            # sorted, because Docker mixes the lines of an app with two parts in another order every time
            now = [sorted(run(*DOCKER, "compose", "logs", "--tail", "1", "-t", cwd=self.stacks / a, timeout=60).stdout.splitlines()) for a in bad if (self.stacks / a).is_dir()]
            if now != said:
                said, end = now, max(end, min(time.time() + 240, t0 + most))
            time.sleep(8)

    def stop_all(self):
        for s in reversed(self.stacks_on()):
            r = self.compose(s, "stop")
            if r.returncode:
                raise Stop(f"{s.name} doesn't want to stop: {r.stderr.strip()[-150:]}")

    def start_all(self, only: list[str], *how) -> list[str]:
        """Apps that borrow the network of another one come last. -> what didn't start"""
        borrow = lambda s: "network_mode: container:" in (s / "compose.yml").read_text().replace('"', "").replace("'", "")       # noqa: E731
        bad = []
        for s in sorted((s for s in self.stacks_on() if s.name in only), key=lambda s: (borrow(s), s.name)):
            r = self.compose(s, "up", "-d", "--no-build", "--pull", "never", *how)
            if r.returncode:
                log(f"   {s.name}: {r.stderr.strip()[-300:]}")
                bad.append(s.name)
        return bad

    # ── the copy ──
    def folders(self) -> dict[str, list[str]]:
        """Folders with the apps' databases and settings -> what in there isn't copied"""
        out: dict[str, list[str]] = {}
        for x in load(TOP / "etc/homelab/keep.json", {}).get("what", {}).values():
            for f in x["folders"]:
                if (Path(self.c["apps"]) / f).is_dir():
                    out[f] = sorted({*out.get(f, SKIP), *x["exclude"]})
        return out

    def mine(self) -> list[str]:
        """The wizard's own things in the work folder. Your files and the apps' data can be in there too, so not simply everything."""
        return [n for n in ("stacks", "wizard", "watch") if (self.work / n).is_dir()] + sorted(p.name for p in self.work.iterdir() if p.is_file())

    def copy(self, src: Path, dst: Path, skip=(), *extra) -> str:
        """Everything the same, with owners and rights. Returns what the last look says is still different."""
        dst.mkdir(parents=True, exist_ok=True)
        base = ["rsync", "-aHAX", "--numeric-ids", "--delete", *extra, *[f"--exclude={x}" for x in skip]]
        # not by size and date alone: two versions of a file can have both the same
        r = run(*base, "--ignore-times", f"{src}/", f"{dst}/", timeout=12 * 3600)
        if r.returncode:
            raise Stop(f"copying {src.name} didn't work: {plain(r.stderr)}")
        r = run(*base, "--checksum", "--dry-run", "--itemize-changes", f"{src}/", f"{dst}/", timeout=12 * 3600)      # reads both sides again
        return r.stdout.strip() if r.returncode == 0 else r.stderr.strip() or "?"

    def system(self, top: Path = TOP) -> list[str]:
        return sorted({os.path.relpath(p, top) for g in SYSTEM for p in glob.glob(str(top / g))} - {"etc/systemd/system/" + n for n in ("homelab-goback.service", "homelab-goback-resume.service")}
                      - {os.path.relpath(p, top) for p in glob.glob(str(top / "etc/systemd/system/*.wants/homelab-goback*"))})

    def room(self):
        apps = self.folders()
        need = sum(size(Path(self.c["apps"]) / f, skip) for f, skip in apps.items()) + sum(size(self.work / n) for n in ("stacks", "wizard", "watch")) + size(self.root)
        s = os.statvfs(self.c["apps"])
        have = s.f_bavail * s.f_frsize + (size(self.keep) if self.keep.exists() else 0)            # the copy of last time makes way
        if have < need * 1.1 + 3e9:
            raise Stop(f"There isn't enough room for the backup and for going back: it needs {need * 1.1 / 1e9 + 3:.1f} GB on the drive with your apps, and {have / 1e9:.1f} GB is free. Nothing was changed.")

    def kit(self):
        """The way back, apart from everything a new version replaces."""
        KIT.mkdir(parents=True, exist_ok=True)
        put(KIT / "renew.py", Path(__file__).read_text(), 0o755)
        put(KIT / "wizard.json", json.dumps(self.c))
        me = f"/usr/bin/python3 {KIT}/renew.py"
        put(TOP / "usr/local/bin/homelab-back", f"#!/bin/sh\n# Puts the wizard and your apps back to how they were before the last update of the wizard:  sudo homelab-back\nexec {me} back \"$@\"\n", 0o755)
        put(UNITS / "homelab-goback.service", f"[Unit]\nDescription=Home server: back to before the update of the wizard\nAfter=docker.service\n[Service]\nType=oneshot\nExecStart={me} back --yes\n"
            f"ExecStopPost=/bin/rm -f {SUDO}\n")
        put(UNITS / "homelab-goback-resume.service", f"[Unit]\nDescription=Home server: finish what an interrupted update of the wizard began\nAfter=docker.service network-online.target\n"
            f"Wants=network-online.target docker.service\nConditionPathExists={BUSY}\n[Service]\nType=oneshot\nExecStart={me} resume\nExecStopPost=/bin/rm -f {SUDO}\n[Install]\nWantedBy=multi-user.target\n")
        put(TOP / "etc/polkit-1/rules.d/51-homelab-goback.rules", f"""// Made by the homelab wizard: the dashboard may put everything back to before the update.
polkit.addRule(function(action, subject) {{
  if (action.id == "org.freedesktop.systemd1.manage-units" && action.lookup("unit") == "homelab-goback.service" && action.lookup("verb") == "start" && subject.user == "{self.c['user']}") return polkit.Result.YES;
}});
""")
        run("systemctl", "daemon-reload")
        run("systemctl", "enable", "homelab-goback-resume.service")

    def drop(self):
        """The copy and the way back are gone after this. First the paper that says it's whole."""
        (self.keep / "kept.json").unlink(missing_ok=True)
        shutil.rmtree(self.keep, ignore_errors=True)
        for x in run(*DOCKER, "images", "--format", "{{.Repository}}:{{.Tag}}", "homelab-keep").stdout.split():       # only the extra name; an app that uses it keeps it
            run(*DOCKER, "rmi", x)
        run("systemctl", "disable", "homelab-goback-resume.service")
        for p in (UNITS / "homelab-goback.service", UNITS / "homelab-goback-resume.service", TOP / "etc/polkit-1/rules.d/51-homelab-goback.rules", TOP / "usr/local/bin/homelab-back"):
            p.unlink(missing_ok=True)
        shutil.rmtree(KIT, ignore_errors=True)
        run("systemctl", "daemon-reload")

    def save(self, version: str, well: list[str], on: list[str]):
        """The backup. It only counts when it was read back and is the same."""
        self.keep.mkdir(parents=True, exist_ok=True)
        self.keep.chmod(0o700)
        for p in self.keep.iterdir():                       # half a copy of an earlier try
            if p.name not in ("apps", "work", "wizard", "system"):
                p.unlink() if p.is_file() else shutil.rmtree(p)
        apps, diff = self.folders(), []
        for f, skip in apps.items():
            self.say(detail=f)
            diff += [f"{f}: {x}" for x in [self.copy(Path(self.c["apps"]) / f, self.keep / "apps" / f, skip)] if x]
        for p in (self.keep / "apps").glob("*"):
            if p.name not in apps:
                shutil.rmtree(p)
        self.say(detail="the wizard and its settings")
        names = self.mine()
        for n in names:
            p, to = self.work / n, self.keep / "work" / n
            if p.is_dir():
                # the dashboard keeps running so you can follow this; what it writes meanwhile isn't a mistake in the copy
                x = self.copy(p, to, ("state.json", "state.tmp") if n == "watch" else ("install.log",) if n == "wizard" else ())
                diff += [f"{n}: {x}"] if x else []
            else:
                to.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(p, to)
                os.chown(to, p.stat().st_uid, p.stat().st_gid)
        if (self.work / "watch/state.json").exists():
            shutil.copy2(self.work / "watch/state.json", self.keep / "work/watch/state.json")
            os.chown(self.keep / "work/watch/state.json", self.c["uid"], self.c["gid"])
        x = self.copy(self.root, self.keep / "wizard", (".git", "__pycache__"))
        diff += [f"wizard: {x}"] if x else []
        shutil.rmtree(self.keep / "system", ignore_errors=True)
        (self.keep / "system").mkdir()
        sys_files = self.system()
        r = run("rsync", "-aHAXR", "--numeric-ids", *sys_files, f"{self.keep / 'system'}/", cwd=TOP)
        if r.returncode:
            raise Stop("copying the system settings didn't work: " + r.stderr.strip()[-150:])
        if diff:
            raise Stop(f"the backup isn't the same as the original: {diff[0][:200]}")
        images = {}
        for n, c in self.containers().items():
            if c["stack"]:
                name, _, i = run(*DOCKER, "inspect", "-f", "{{.Config.Image}}|{{.Image}}", n).stdout.strip().partition("|")
                if not i or run(*DOCKER, "tag", i, "homelab-keep:" + re.sub(r"[^a-z0-9_.-]", "-", n.lower())).returncode:
                    raise Stop(f"the version of {n} that runs now couldn't be kept")
                images[name] = i
        put(self.keep / "sums.json", json.dumps(sums(self.keep)), 0o600)
        run("sync")
        put(self.keep / "kept.json", json.dumps({"old": self.c["version"], "new": version, "at": time.time(), "well": well, "on": on, "images": images, "system": sys_files, "work": names,
                                                 "folders": apps}), 0o600)
        run("sync")

    # ── updating ──
    def busy_with(self) -> str:
        if run("systemctl", "is-active", "homelab-backup.service").stdout.strip() in ("active", "activating"):
            return "The nightly backup is running. Try again in a while."
        if "homelab-keep@" in run("systemctl", "list-units", "--state=activating", "--plain", "--no-legend", "homelab-keep@*").stdout:
            return "An app is being updated. Try again in a while."
        try:
            with open(self.work / "wizard/.running", "a") as f:
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return "The wizard is open. Close it first (Ctrl+C in its window)."
        except OSError:
            pass
        return ""

    def update(self, version: str):
        if not parts(version):
            raise Stop("That isn't a version.")
        v = version.removeprefix("v")
        if self.s.get("phase"):
            raise Stop("An earlier update was stopped halfway. Finish that one first: press Go back, or restart the server.")
        if why := self.busy_with():
            raise Stop(why)
        k = self.kept()
        if k and self.s.get("hurt") and (ill := sorted({*k["well"]} & {s.name for s in self.stacks_on()} - {*self.well()})):
            raise Stop(f"Since the last time these don't run: {', '.join(ill)}. A new update would replace the good copy of before that. Press Go back first.")
        LOG.unlink(missing_ok=True)
        self.s = {"busy": True, "from": self.c["version"], "to": v, "started": time.time(), "back": self.s.get("back")}
        self.say("Downloading")
        try:
            if not self.root.is_dir():
                raise Stop(f"The folder of the wizard ({self.root}) is gone. Start the wizard once from where it is now, then try again.")
            tree = self.fetch(v)
            self.say("Checking the new version")
            self.check(tree)
            well, on = self.well(), self.on()
            self.room()
            if self.free(VAR) < 1e9:
                raise Stop(f"The system drive is almost full: {self.free(VAR) / 1e6:.0f} MB is free, and it needs 1000. Make some room first. Nothing was changed.")
            put(ROOM, "")
            with open(ROOM, "wb") as f:
                f.write(os.urandom(1 << 20) * 200)
                os.fsync(f.fileno())
            with open(self.spare, "wb") as f:
                os.posix_fallocate(f.fileno(), 0, 10 ** 9)
        except (Stop, OSError, KeyError) as e:
            shutil.rmtree(NEW, ignore_errors=True)
            return self.end("no", f"I didn't update the wizard. {'The system drive is full. Nothing was changed.' if getattr(e, 'errno', 0) == 28 else e}")
        # from here on something changes, so from here on there's a way back
        self.say("Making the backup", back=None)
        (self.keep / "kept.json").unlink(missing_ok=True)      # the copy of last time no longer counts
        self.s["on"] = on
        try:
            self.kit()
            put(BUSY, v)
            self.say(phase="copy")
            self.stop_all()
            self.save(v, well, on)
        except Exception as e:
            traceback.print_exc()
            return self.nothing_happened(f"I didn't update the wizard, because the backup didn't work: {plain(str(e))}.")
        self.say(phase="change", tries=0)
        self.change()

    def nothing_happened(self, text: str):
        # the half copy goes first: it may be what fills the drive, and an app that starts on a full drive can damage its own settings
        self.spare.unlink(missing_ok=True)
        (self.keep / "kept.json").unlink(missing_ok=True)
        shutil.rmtree(self.keep, ignore_errors=True)
        if self.full():                                      # phase stays 'copy', so a restart of the computer comes here again
            log(f"   not started: {self.c['apps']} is full")
            return self.say(busy=False, stage="", result="failed", at=time.time(), text=f"{text} The drive with your apps is full. I haven't started them, because on a full drive an app can "
                            "damage its own settings. Make some room first, then restart the server.")
        bad = self.start_all(self.s.get("on") or [s.name for s in self.stacks_on()])
        shutil.rmtree(NEW, ignore_errors=True)
        self.end("no", text + (" Your apps are starting again as they were." if not bad else f" These didn't start again: {', '.join(bad)}."), drop=True)

    def place(self, tree: Path):
        """The new version in the folder of the old one. Files that never came with the wizard are yours, and stay. One of ours that you changed is set aside."""
        was = self.keep / "wizard"                           # the copy, because after a power cut the folder itself can be half new already
        old, stay = load(was / "files.json", {}), []
        for p in (p for p in was.rglob("*") if old and p.is_file()):
            n = str(p.relative_to(was))
            if n not in old and n != "files.json" and not (tree / n).exists():
                stay.append(n)
            elif n in old and n != "files.json" and mark(p) != old[n]:
                to = tree / f"yours-{self.kept()['old']}" / n
                to.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(p, to)
                log(f"   you had changed {n}; yours is in {self.root}/yours-{self.kept()['old']}")
        stay = [f"--exclude=/{glob.escape(n)}" for n in stay]
        if stay:
            log(f"   {len(stay)} files of your own in {self.root} stay")
        r = run("rsync", "-rlptc", "--delete", "--exclude=.git", *stay, f"--chown={self.c['uid']}:{self.c['gid']}", f"{tree}/", f"{self.root}/")
        if r.returncode:
            raise Stop("putting the new version in place didn't work: " + r.stderr.strip()[-200:])

    def allow(self):
        """The wizard runs as you and asks for administrator rights with sudo. Nobody is there to type a password now, so for this one run it goes without.
        It ends by itself after three hours, also when the power goes."""
        user = self.c["user"]
        until = time.strftime("%Y%m%d%H%M%SZ", time.gmtime(time.time() + 3 * 3600))
        for line in (f"{user} ALL=(ALL) NOTAFTER={until} NOPASSWD: ALL\n", f"{user} ALL=(ALL) NOPASSWD: ALL\n"):       # not every sudo knows an end time
            put(NEW / "sudo", line, 0o440)
            if run("visudo", "-cf", NEW / "sudo").returncode == 0:
                return put(SUDO, line, 0o440)
        raise Stop("sudo doesn't accept the rights for this run")

    def change(self):
        k, over, done, eye = self.kept(), threading.Event(), threading.Event(), None
        off = [s.name for s in self.stacks_on() if s.name not in k["on"]]

        def longer():
            while not over.wait(3600):
                self.allow()
        self.say("Installing the new version", tries=self.s.get("tries", 0) + 1)
        try:
            self.place(NEW / "x/homelab-wizard")
            (self.work / "wizard/progress.json").unlink(missing_ok=True)       # the new one writes its own; the old one is in the copy
            self.allow()
            threading.Thread(target=longer, daemon=True).start()
            eye = threading.Thread(target=self.guard, args=(done,), daemon=True)
            eye.start()
            try:
                code = self.as_user(self.root, "--update", *(["--leave-off", ",".join(off)] if off else []))
            finally:
                over.set()
                SUDO.unlink(missing_ok=True)
            if self.tight.is_set():
                raise Stop("I stopped it there")
            bad = [s for s in load(self.work / "wizard/progress.json", {}).get("steps", []) if s["status"] in ("fail", "pause", "run", "wait")]
            apps = [s for s in bad if s["app"] in k["well"] or s["app"] in ("watch", "backup") or s["must"] and not s["app"]]
            if apps:
                raise Stop(f"{apps[0]['title']}: {apps[0]['text'] or 'not finished'}")
            if code not in (0, 1) or not (self.work / "wizard/progress.json").exists():
                raise Stop(f"the wizard stopped with code {code}" + (f": {self.last}" if self.last else ""))
            self.say("Checking that everything works", detail="")
            if ill := self.until_well(k["well"]):
                raise Stop("I stopped it there" if self.tight.is_set() else f"{', '.join(ill)} didn't come back")
        except Exception as e:
            done.set()
            if eye:
                eye.join()
            full, small = self.tight.is_set() or self.full(), self.free(VAR) < 100e6        # then whatever else it complained about comes from that
            self.tight.clear()                               # going back makes room, and waits for the apps too
            traceback.print_exc()
            log(f"   {e}")
            return self.back(f"The new version didn't work here ({'the drive with your apps is full' if full else 'the system drive is full' if small else str(e)[:250]}).")
        done.set()
        shutil.rmtree(NEW, ignore_errors=True)
        mine = sorted({f"{p.parent.name}/{p.name.partition('.yours-')[0]}" for p in self.stacks.glob("*/*.yours-*") if not (self.keep / "work/stacks" / p.parent.name / p.name).exists()})
        yours = f" You had changed {', '.join(mine)} yourself. The new version uses its own again; yours is next to it, with 'yours' in the name." if mine else ""
        note = f" Not everything went well: {bad[0]['title']}: {bad[0]['text']}"[:250] if bad else ""
        self.end("ok", f"The wizard is updated from {k['old']} to {k['new']}, and your apps are running.{note}{yours}")

    # ── going back ──
    def back(self, why: str = ""):
        k = self.kept()
        if not k:
            raise Stop("There is nothing to go back to: the copy of before the last update isn't there (any more).")
        ROOM.unlink(missing_ok=True)
        self.spare.unlink(missing_ok=True)
        shutil.rmtree(NEW, ignore_errors=True)
        self.s.update(busy=True, why=why or self.s.get("why", ""))
        try:
            if "--anyway" not in sys.argv:
                self.say("Reading the backup", detail="")
                was, now = load(self.keep / "sums.json", {}), sums(self.keep)
                if bad := sorted(n for n in {*was, *now} if was.get(n) != now.get(n)) or ([] if was else ["sums.json"]):
                    raise Stop(f"{'1 file in the backup is' if len(bad) == 1 else f'{len(bad)} files in the backup are'} damaged or gone{', the first is' if len(bad) > 1 else ':'} {bad[0]}. So I haven't put anything back. Your nightly backup may still be good. "
                               "Use this one all the same, damaged files too? Type in a terminal: sudo homelab-back --anyway")
            put(BUSY, "back")
            self.say("Putting everything back", phase="back", detail="")
            docker_was = self.docker_files()
            self.s["came"] = sorted({*self.s.get("came", []), *self.ids()} - {*k["images"].values()})       # downloads of the new version, for cleaning up
            for s in reversed(self.stacks_on()):
                self.compose(s, "stop")
                if not (self.keep / "work/stacks" / s.name / ".on").exists():       # an app that came with the new version
                    self.compose(s, "down", "--remove-orphans")
            for f, skip in k["folders"].items():
                self.say(detail=f)
                self.same(self.keep / "apps" / f, Path(self.c["apps"]) / f, skip)
            run("systemctl", "stop", "homelab-watch.service")
            self.say(detail="the wizard and its settings")
            for n in ("stacks", "wizard", "watch"):
                if n in k["work"]:
                    self.same(self.keep / "work" / n, self.work / n)
            for p in [p for p in self.work.iterdir() if p.is_file() and p.name not in k["work"]]:
                p.unlink()
            for p in [p for p in (self.keep / "work").iterdir() if p.is_file()]:
                shutil.copy2(p, self.work / p.name)
                os.chown(self.work / p.name, p.stat().st_uid, p.stat().st_gid)
            self.same(self.keep / "wizard", self.root, (".git",))
            for n in self.system():                          # what only the new version had
                if n not in k["system"]:
                    p = TOP / n
                    if n.endswith((".service", ".timer")) and ".wants/" not in n:
                        run("systemctl", "disable", "--now", p.name)
                    shutil.rmtree(p) if p.is_dir() and not p.is_symlink() else p.unlink(missing_ok=True)
            r = run("rsync", "-aHAX", "--ignore-times", "--numeric-ids", f"{self.keep / 'system'}/", f"{TOP}/")
            for n in k["system"]:                            # and in a folder of ours, what the new version put next to it
                if (self.keep / "system" / n).is_dir():
                    self.same(self.keep / "system" / n, TOP / n)
            if r.returncode:
                raise Stop("putting the system settings back didn't work: " + r.stderr.strip()[-200:])
            for name, i in k["images"].items():
                if run(*DOCKER, "tag", i, name).returncode:
                    log(f"   the old version of {name} isn't there any more")
            run("sync")
            run("systemctl", "daemon-reload")
            if docker_was != self.docker_files():
                self.say(detail="starting Docker again")
                run("systemctl", "restart", "docker.service")
            run("systemctl", "restart", "homelab-watch.service")
            for t in glob.glob(str(UNITS / "timers.target.wants/homelab-*.timer")):
                run("systemctl", "start", Path(t).name)
            if self.full():
                raise Stop("everything is in its place again, but the drive with your apps is full. I haven't started them, because on a full drive an app can damage its own settings. Make some room first.")
            self.say("Starting your apps", detail="")
            bad = self.start_all(k["on"], "--force-recreate", "--remove-orphans")
            bad = sorted({*bad, *self.until_well(k["well"])})
        except Exception as e:
            traceback.print_exc()
            log(f"   {e}")
            # if it was under way, phase stays 'back': the button, the command and a restart of the computer all try again
            if self.s.get("phase") in ("back", "change") and self.free(VAR) < 100e6 and self.wait_for_room():
                return self.back(why)
            self.say(busy=False, stage="", hurt=True, result="failed", at=time.time(), back={"version": k["old"], "at": k["at"]},
                     text=f"Going back to {k['old']} {'is not finished' if self.s.get('phase') == 'back' else 'did not start'}: {str(e)[:500]}"
                          + (" Try again, or type in a terminal: sudo homelab-back" if self.s.get("phase") == "back" else ""))
            return
        text = f"Everything is back to how it was before the update, with version {k['old']}."
        if bad:                                              # the copy stays: somebody has to look at it
            return self.end("failed", f"{self.s['why']} {text} But these don't run: {', '.join(bad)}. The copy of before the update is still there: press Go back to try it again.".strip())
        why = self.s.pop("why", "")
        for i in self.s.pop("came", []):                     # gigabytes that nobody needs now; Docker refuses for one that's in use
            run(*DOCKER, "rmi", i)
        self.end("back", f"{why} {text}".strip(), drop=True)

    def wait_for_room(self) -> bool:
        """The system drive is full, so nothing can be put back. Giving up would leave the apps off, so it waits up to a day and then goes on."""
        run("systemctl", "restart", "homelab-watch.service")       # if it can, the dashboard says what's going on
        for _ in range(4320):
            if self.s.get("stage") != "Waiting for room: the system drive is full" or not NOW.exists():
                self.say("Waiting for room: the system drive is full", busy=True, detail="Delete something, then it goes on by itself.")
            time.sleep(20)
            if self.free(VAR) > 200e6:
                return True
        return False

    def ids(self) -> set[str]:
        """What the apps run on now."""
        return {run(*DOCKER, "inspect", "-f", "{{.Config.Image}}|{{.Image}}", n).stdout.strip().rpartition("|")[2] for n, c in self.containers().items() if c["stack"]} - {""}

    def docker_files(self) -> dict:
        return {str(p.relative_to(TOP)): p.read_bytes() for n in self.system() if (n + "/").startswith(DOCKERS)
                for p in ([TOP / n] if (TOP / n).is_file() else (TOP / n).rglob("*")) if p.is_file()}

    def same(self, src: Path, dst: Path, skip=()):
        for _ in range(2):
            x = self.copy(src, dst, skip, "--delete-before")
            if not x:
                return
        raise Stop(f"{dst} isn't the same as in the backup: {x[:150]}")

    def resume(self):
        """After a power cut. Before the backup was whole nothing had changed yet; after it the update may go on once, and else everything goes back."""
        phase = self.s.get("phase")
        SUDO.unlink(missing_ok=True)
        for n in range(8640):                                # the drives and Docker need a moment. Going on without them would only do harm, so it waits as long as it takes
            if Path(self.c["apps"]).is_dir() and run(*DOCKER, "info", timeout=30).returncode == 0:
                break
            if n == 24:
                self.say("Waiting for Docker and the drive with your apps", busy=True, detail="Is every drive connected?")
            time.sleep(5)
        else:
            raise Stop("The drive with your apps isn't there, or Docker doesn't start. Restart the server when that's solved: then it goes on by itself.")
        log(f"== The computer was off halfway ({phase})")
        if phase == "copy" or phase != "back" and not self.kept():
            return self.nothing_happened("The update of the wizard was stopped halfway, before anything was changed.")
        if phase == "change" and self.s.get("tries", 0) < 2 and (NEW / "x/homelab-wizard/files.json").exists():
            return self.change()
        self.back("The update of the wizard was stopped halfway." if phase == "change" else "")


def main() -> int:
    verb = sys.argv[1] if len(sys.argv) > 1 else ""
    if os.geteuid() and "RENEW_TOP" not in os.environ:
        print("Start it with sudo in front.")
        return 1
    VAR.mkdir(parents=True, exist_ok=True)
    lock = open(VAR / "wizard-update.lock", "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        print("It's busy already.")
        return 1
    try:
        r = Renew()
        if verb == "back":
            k = r.kept()
            if not k and r.s.get("phase") == "copy":         # stopped before anything was changed: then this is just starting the apps again
                return r.resume() or 0
            if k and "--yes" not in sys.argv:
                print(f"This puts back version {k['old']} of the wizard, and your apps with their settings, accounts and databases as they were on "
                      f"{time.strftime('%d %b at %H:%M', time.localtime(k['at']))}.\nWhat was added in the apps after that is lost. Your movies, photos, music and other files aren't touched.\n")
                if input("Type yes to go back: ").strip().lower() != "yes":
                    print("Nothing was changed.")
                    return 1
            r.back()
        elif verb == "resume":
            r.resume()
        elif verb == "tidy":                                 # asked for every night
            k = r.kept()
            if r.keep.exists() and not r.s.get("phase") and (not k or not r.s.get("back") or time.time() - k["at"] > LASTS):       # old, or left behind by a power cut
                r.drop()
                r.say(back=None)
        else:
            r.update(verb)
    except Stop as e:
        print(e)
        s = load(STATUS, {})
        put(STATUS, json.dumps({**s, "busy": False, "stage": "", "result": "no", "text": str(e), "at": time.time()}))
        return 1
    return 0 if load(STATUS, {}).get("result") in ("ok", "back", None) else 1


if __name__ == "__main__":
    sys.exit(main())
