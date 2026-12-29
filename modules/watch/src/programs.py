#!/usr/bin/env python3
"""The programs of the computer itself: Docker, Tailscale, the graphics driver and the system. Which version, is there a newer one, and installing it.

Runs as the administrator, started by the server watch:  systemctl start homelab-programs@look   or  @docker, @tailscale, @nvidia, @system
It only installs what comes from the sources this computer already uses, and never removes a program to make room for another.
"""
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

STATUS = Path(os.environ.get("PROGRAMS_STATUS", "/var/lib/homelab/programs.json"))
ENV = {**os.environ, "DEBIAN_FRONTEND": "noninteractive", "NEEDRESTART_MODE": "a", "LC_ALL": "C.UTF-8"}
APT = ["apt-get", "-o", "DPkg::Lock::Timeout=600", "-o", "Dpkg::Options::=--force-confdef", "-o", "Dpkg::Options::=--force-confold", "-y"]
GROUPS = [("docker", "Docker", r"docker-ce.*|docker\.io|docker-(compose|buildx)-plugin|docker-compose-v2|docker-buildx|containerd(\.io)?|runc", ("docker-ce", "docker.io")),
          ("tailscale", "Tailscale", r"tailscale.*", ("tailscale",)),
          ("nvidia", "Graphics driver", r"(lib)?nvidia-.*|libnvidia.*|linux-(modules|objects|signatures)-nvidia.*|xserver-xorg-video-nvidia.*", ())]


def run(*cmd, timeout=3600):
    p = subprocess.run(cmd, capture_output=True, text=True, env=ENV, timeout=timeout, errors="replace")
    return p.returncode, p.stdout, p.stderr


def short(v: str) -> str:
    """5:29.1.3-1~ubuntu.24.04~noble -> 29.1.3"""
    return re.sub(r"^\d+:", "", v).split("-")[0].split("~")[0].split("+")[0]


def group(name: str) -> str:
    return next((g for g, _, r, _ in GROUPS if re.fullmatch(r, name)), "system")


def waiting() -> list[tuple[str, str, str, bool]]:
    """What an update would really install: (package, old, new, is it a security fix)"""
    out = []
    for line in run(*APT, "-s", "--with-new-pkgs", "upgrade")[1].splitlines():
        m = re.match(r"Inst (\S+) \[([^\]]+)\] \((\S+) ([^)]*)\)", line)
        if m:
            out.append((m[1], m[2], m[3], "security" in m[4].lower()))
    return out


def installed() -> dict[str, str]:
    code, out, _ = run("dpkg-query", "-W", "-f", "${Package}\t${Version}\t${db:Status-Status}\n")
    return {n: v for n, v, s in (x.split("\t") for x in out.splitlines() if x.count("\t") == 2) if s == "installed"}


def look(refresh: bool = True) -> dict:
    bad = ""
    if refresh:
        code, _, err = run(*APT, "-qq", "update", timeout=900)
        if code or "Failed to fetch" in err:
            bad = "Looking for newer versions didn't work. Is the internet there? It tries again tomorrow."
    have, new, items = installed(), waiting(), []
    for g, title, rx, main in GROUPS:
        names = [n for n in have if re.fullmatch(rx, n)]
        if g == "nvidia":
            main = [n for n in names if re.fullmatch(r"nvidia-driver-\d+.*", n)]
        first = next((n for n in main if n in have), None)
        if not first:
            continue
        up = [x for x in new if group(x[0]) == g]
        to = next((x[2] for x in up if x[0] == first), "")
        items.append({"id": g, "title": title, "have": short(have[first]), "new": short(to) if to else "", "count": len(up)})
    up = [x for x in new if group(x[0]) == "system"]
    items.append({"id": "system", "title": "The system", "have": next((x.split("=", 1)[1].strip('"') for x in Path("/etc/os-release").read_text().splitlines() if x.startswith("PRETTY_NAME=")), "Linux"),
                  "new": "", "count": len(up), "security": sum(x[3] for x in up)})
    return {"items": items, "looked": time.time(), "error": bad}


def main() -> int:
    what = sys.argv[1] if len(sys.argv) > 1 else "look"
    s = json.loads(STATUS.read_text()) if STATUS.exists() else {}

    def put(**kw):
        s.update(kw)
        STATUS.parent.mkdir(parents=True, exist_ok=True)
        tmp = STATUS.with_suffix(".new")
        tmp.write_text(json.dumps(s))
        tmp.chmod(0o644)
        tmp.replace(STATUS)
    if what == "look":
        put(**look())
        return 0
    title = "The system" if what == "system" else next((t for g, t, _, _ in GROUPS if g == what), "")
    if not title:
        print("I don't know that one.")
        return 1
    run(*APT, "-qq", "update", timeout=900)
    names = [x[0] for x in waiting() if group(x[0]) == what]
    if not names:
        put(**look(False), result={"id": what, "ok": True, "text": f"{title} already has the newest version.", "at": time.time()})
        return 0
    code, out, err = run(*APT, "--only-upgrade", "--no-remove", "install", *names)
    now = look(False)
    it = next((x for x in now["items"] if x["id"] == what), {"have": ""})
    again = " Restart the server when it suits you: until then, apps that use the graphics card may not find it." if what == "nvidia" and not code else ""
    put(**now, result={"id": what, "ok": code == 0, "at": time.time(), "text": (f"The system is updated ({len(names)} parts)." if what == "system" else f"{title} is updated to {it['have']}.") + again if not code else
                       f"Updating {title} didn't work: " + (re.sub(r"\s+", " ", (err or out).strip()[-250:]) or f"code {code}")})
    return 0 if code == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
