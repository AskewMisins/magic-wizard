"""Setting up the computer itself: Docker Engine, drives, graphics card, memory, Tailscale.

Every step can run again without harm: it looks first, and only changes what isn't right yet.
"""
from __future__ import annotations

import json
import os
import re
import shlex
import time
from pathlib import Path

from . import common as C
from . import system as S
from .runner import Failed, docker, docker_ready, docker_says, root, root_script, root_write, run


def packages(job, names: list[str]):
    """Installs Ubuntu/Debian packages that aren't there yet."""
    missing = [n for n in names if "ok installed" not in run(["dpkg-query", "-W", "-f=${Status}", n])[1]]
    if not missing:
        return False
    if not S.os_info()["apt"]:
        raise Failed(f"This system has no apt. Install these yourself and try again: {', '.join(missing)}")
    job.say("installing " + ", ".join(missing))
    # another program (automatic updates) can be holding apt right after start-up: wait for it instead of failing
    # and an earlier installation can have been cut off halfway (power, or somebody stopped it)
    root_script("dpkg --configure -a || true\napt-get -o DPkg::Lock::Timeout=600 update -qq\n"
                f"apt-get -o DPkg::Lock::Timeout=600 install -y -qq --no-install-recommends {' '.join(missing)}", on_line=job.detail)
    return True


# ── Drives ──────────────────────────────────────────────────────────────────
def fstab_add(line: str) -> bool:
    """One more drive in /etc/fstab, once. That file decides whether the computer starts, so it's checked, and put back when it's wrong."""
    dev, target = line.split()[:2]
    now = Path("/etc/fstab").read_text()
    if re.search(rf"(?m)^{re.escape(dev)}\s+{re.escape(target)}\s", now):
        return False
    if "'" in line or "\n" in line:
        raise Failed("That drive has a name I can't use.")
    was = root(["findmnt", "--verify"])[0]
    glue = "" if not now or now.endswith("\n") else "\n"          # without it the new line sticks to the last one
    root_script("cp -n /etc/fstab /etc/fstab.before-homelab\ncp /etc/fstab /etc/fstab.homelab-old\n"
                f"mkdir -p '{target}'\nprintf '%s\\n' '{glue}{line}' >> /etc/fstab\nsystemctl daemon-reload")
    code, out = root(["findmnt", "--verify"])
    if code and not was:
        root_script("cp /etc/fstab.homelab-old /etc/fstab\nsystemctl daemon-reload")
        raise Failed("Adding the drive to /etc/fstab gave an error, so I put that file back the way it was. " + out.strip()[-300:])
    root(["rm", "-f", "/etc/fstab.homelab-old"])
    return True


def connect_drive(uuid: str, name: str = "") -> str:
    """Gives a drive that has a file system but no place yet a fixed folder, now and after every restart.
    Never formats. A missing drive doesn't stop the computer from starting (nofail)."""
    d = next((x for x in S.drives() if x["uuid"] == uuid), None)
    if not d or not re.fullmatch(r"[A-Za-z0-9-]{4,40}", uuid):
        raise Failed("That drive isn't there any more.")
    if d["mount"]:
        return d["mount"]
    if d["open"] and root(["umount", d["open"]])[0]:
        raise Failed(f"This drive is open at {d['open']} and in use. Close the windows and programs that use it, then press Connect it again.")
    label = re.sub(r"[^A-Za-z0-9_-]+", "-", name or d["label"] or f"drive-{uuid[:4]}").strip("-") or "drive"
    target = f"/mnt/{label}"
    fstab = Path("/etc/fstab").read_text()
    if f"UUID={uuid}" in fstab:
        raise Failed("This drive is already in /etc/fstab but isn't connected. Check that line first.")
    if re.search(rf"\s{re.escape(target)}\s", fstab):
        target += f"-{uuid[:4]}"
    opts = "defaults,nofail,x-systemd.device-timeout=30"
    if d["fs"] in ("ntfs", "exfat", "vfat"):
        opts += f",uid={os.getuid()},gid={os.getgid()},umask=022"
    fs = "ntfs3" if d["fs"] == "ntfs" else d["fs"]
    line = f"UUID={uuid} {target} {fs} {opts} 0 {'2' if d['fs'].startswith('ext') else '0'}"
    fstab_add(line)
    root_script(f"mount {target} || {{ sed -i '\\#^UUID={uuid} #d' /etc/fstab; systemctl daemon-reload; exit 1; }}")
    if d["good"]:
        root(["chown", f"{os.getuid()}:{os.getgid()}", target])
    C.log(f"drive {uuid} connected at {target}")
    return target


# ── Docker Engine ───────────────────────────────────────────────────────────
def docker_engine(job, network: bool = True, logs: bool = True):
    p = docker_ready(fresh=True)
    if p in ("stopped", "group"):                 # something called docker is there, but is it the Engine?
        kind = S.docker_kind()
        if kind == "snap":
            raise Failed("The Docker on this computer came from the Snap store. That one can't reach folders on other drives, so your apps would miss their files. "
                         "Remove it (this also removes the apps that run in it):  sudo snap remove docker  and press Try again. The wizard then installs the normal one.")
        if kind == "podman":
            raise Failed("On this computer 'docker' is really Podman. The apps here need Docker itself. Remove the package podman-docker and press Try again.")
        if kind == "desktop":
            job.say("Docker Desktop is here; adding the normal Docker Engine next to it")
            p = "missing"
    if p == "missing":
        job.say("downloading Docker's own installer from get.docker.com")
        tmp = C.STATE_DIR / "get-docker.sh"
        code, out = run(["curl", "-fsSL", "--proto", "=https", "https://get.docker.com", "-o", str(tmp)], timeout=60)
        if code or "docker" not in tmp.read_text()[:3000].lower():
            raise Failed(f"Couldn't download Docker's installer. Is the internet working? {out[-200:]}")
        root_script(f"sh {tmp}", on_line=job.detail)
        tmp.unlink(missing_ok=True)
        if logs:                         # apps that talk a lot must not be able to fill the drive
            _json_edit("/etc/docker/daemon.json", lambda d: (d.setdefault("log-driver", "json-file"), d.setdefault("log-opts", {"max-size": "10m", "max-file": "3"})))
            root(["systemctl", "restart", "docker"])
    if p in ("missing", "stopped"):
        root_script("systemctl enable --now containerd docker")
    if C.me().pw_name not in run(["getent", "group", "docker"])[1].rstrip().split(":")[-1].split(","):
        root(["usermod", "-aG", "docker", C.me().pw_name])
    for _ in range(30):
        p = docker_ready(fresh=True)
        if not p:
            break
        time.sleep(1)
    if p:
        raise Failed("Docker is installed but doesn't answer. Look at: systemctl status docker")
    for name in ("docker-compose-plugin", "docker-compose-v2"):      # Docker's own name for it, and Ubuntu's
        if docker("compose", "version")[0] and "Candidate: " in (know := run(["apt-cache", "policy", name])[1]) and "Candidate: (none)" not in know:
            packages(job, [name])
    if docker("compose", "version")[0]:
        raise Failed("Docker's 'compose' part is missing. Install the package docker-compose-plugin (Ubuntu calls it docker-compose-v2), then try again.")
    if network and docker("network", "inspect", "homelab")[0]:
        code, out = docker("network", "create", "homelab")
        if code:
            raise Failed(out[-300:])
    limits(job)
    job.say("Docker Engine " + docker("version", "--format", "{{.Server.Version}}")[1].strip())


def limits(job):
    """Linux lets one user watch only 128 things at a time. A few apps together need more, and then one of them quietly stops noticing new files."""
    if root_write("/etc/sysctl.d/98-homelab-limits.conf", "# Made by the homelab wizard: apps watch folders for new files, and together they need more than the standard 128\n"
                  "fs.inotify.max_user_instances=1024\nfs.inotify.max_user_watches=524288\n"):
        root(["sysctl", "-q", "-p", "/etc/sysctl.d/98-homelab-limits.conf"])


def _json_edit(path: str, change) -> bool:
    code, old = root(["cat", path])
    data = json.loads(old) if code == 0 and old.strip() else {}
    before = json.dumps(data, sort_keys=True)
    change(data)
    if json.dumps(data, sort_keys=True) == before:
        return False
    return root_write(path, json.dumps(data, indent=4) + "\n")


def docker_storage(job, where: str, network: bool = True):
    """Keeps downloaded apps off the system drive. Only on a Docker that is still empty: moving a used one is a job of its own."""
    if not where:
        return job.skip("stays on the system drive")
    now = docker_says("info", "--format", "{{.DockerRootDir}}").strip()
    want = f"{where}/docker"
    if now == want:
        return job.say(f"already at {want}")
    if docker_says("ps", "-aq").split() or docker_says("images", "-q").split():
        return job.skip("Docker already holds apps on this computer, so its storage stays where it is")
    job.say(f"moving Docker's storage to {where}")
    root(["mkdir", "-p", want, f"{where}/containerd"])
    root(["chmod", "711", where, want, f"{where}/containerd"])
    _json_edit("/etc/docker/daemon.json", lambda d: d.__setitem__("data-root", want))
    root_write("/etc/containerd/config.toml", f'root = "{where}/containerd"\ndisabled_plugins = ["cri"]\n')
    wait_for_drives(job, [S.mount_of(where)])
    root_script("systemctl stop docker.socket docker containerd\nsystemctl daemon-reload\nsystemctl start containerd docker")
    docker_ready(fresh=True)
    if docker("info", "--format", "{{.DockerRootDir}}")[1].strip() != want:
        raise Failed("Docker didn't pick up its new storage folder. Look at: journalctl -u docker -n 30")
    if network and docker("network", "inspect", "homelab")[0]:
        docker("network", "create", "homelab")


# Docker tries once when the computer starts. A drive that shows up later (a slow one, a loose cable, a check after a power cut) would leave every app off.
DRIVES_BACK = """#!/bin/bash
# Made by the homelab wizard. Looks for drives that are missing, and starts Docker once they're all there.
# A power cut can also damage Docker's memory of what it built before, and then it crashes at every start. That memory is set aside: it makes a new one.
gone() { for m in MOUNTS; do mountpoint -q "$m" || echo "$m"; done; }
was=/run/homelab-drive-missing
if [ -n "$(gone)" ]; then
  touch $was
  udevadm trigger --subsystem-match=block --action=change; udevadm settle -t 20
  gone | while read -r m; do timeout 60 systemctl start "$(systemd-escape -p --suffix=mount "$m")"; done
  [ -z "$(gone)" ] || exit 0
fi
tried=/run/homelab-docker-repaired
if systemctl is-failed -q docker && [ ! -e $tried ] && journalctl -b -u docker --no-pager -n 3000 | grep -q "go.etcd.io/bbolt"; then
  touch $tried
  aside=DATA/buildkit/damaged-$(date +%F-%H%M); mkdir -p "$aside"; mv DATA/buildkit/*.db "$aside"/
  logger -t homelab "Docker crashed on its own build memory; set aside in $aside"
  systemctl reset-failed docker; systemctl start docker
  # the start that failed makes Docker forget what was on. Stopped since the computer started = was on; one that somebody switched off has an older time
  boot=$(( $(date +%s) - $(cut -d. -f1 /proc/uptime) ))
  for round in own borrowed; do                          # an app that uses the network of another one comes after it
    docker ps -aq --filter status=exited | while read -r c; do
      read -r policy ended net < <(docker inspect -f '{{.HostConfig.RestartPolicy.Name}} {{.State.FinishedAt}} {{.HostConfig.NetworkMode}}' "$c")
      [ "$policy" != no ] && [ "$(date -d "$ended" +%s)" -ge "$boot" ] || continue
      case $round/$net in own/container:*) ;; own/*|borrowed/container:*) docker start "$c" ;; esac
    done
  done
fi
# off on purpose stays off: only after a missing drive, or in the first minutes after starting the computer
if [ -e $was ] || [ "$(cut -d. -f1 /proc/uptime)" -lt 900 ]; then
  systemctl is-enabled -q docker && ! systemctl is-active -q docker && systemctl start docker
  systemctl is-active -q docker && rm -f $was
fi
exit 0
"""


def wait_for_drives(job, mounts: list[str]):
    """Docker only starts once the drives are there. Otherwise apps would write into an empty folder on the system drive."""
    own = docker_says("info", "--format", "{{.DockerRootDir}}").strip() if not docker_ready() else ""
    mounts = sorted({m for m in [*mounts, S.mount_of(own) if own.startswith("/") else "/"] if m != "/"})
    drives_back(mounts, own if own.startswith("/") else "/var/lib/docker")
    if not mounts:
        return job.skip("everything is on the system drive")
    esc = " ".join(m.replace("\\", "\\x5c").replace(" ", "\\x20") for m in mounts)
    text = f"# Made by the homelab wizard: apps must never start without their drives.\n[Unit]\nRequiresMountsFor={esc}\n"
    changed = False
    for unit in ("docker", "containerd"):
        changed |= root_write(f"/etc/systemd/system/{unit}.service.d/wait-for-drives.conf", text)
    if changed:
        root(["systemctl", "daemon-reload"])
    job.say("Docker waits for " + ", ".join(mounts))


def drives_back(mounts: list[str], data: str):
    changed = root_write("/usr/local/lib/homelab/drives-back.sh", DRIVES_BACK.replace("MOUNTS", " ".join(shlex.quote(m) for m in mounts)).replace("DATA", shlex.quote(data)), "755")
    changed |= root_write("/etc/systemd/system/homelab-drives-back.service", "[Unit]\nDescription=Home server: start Docker when a missing drive is back, or after a power cut\n[Service]\nType=oneshot\n"
                          "ExecStart=/usr/local/lib/homelab/drives-back.sh\n")
    changed |= root_write("/etc/systemd/system/homelab-drives-back.timer", "[Unit]\nDescription=Home server: look for missing drives\n[Timer]\nOnBootSec=2min\nOnUnitInactiveSec=2min\n"
                          "[Install]\nWantedBy=timers.target\n")
    if changed:
        root(["systemctl", "daemon-reload"])
        root(["systemctl", "enable", "--now", "homelab-drives-back.timer"])


# ── Graphics card ───────────────────────────────────────────────────────────
def nvidia(job, driver_only: bool = False):
    """Driver and container toolkit. The driver only works after a restart, so then the wizard stops and continues later.
    driver_only: Docker isn't there yet, its part comes later."""
    st = S.gpu_state()
    if st["kind"] != "nvidia":
        return job.skip("no NVIDIA card in this computer")
    if "driver" in st["missing"]:
        if not S.os_info()["ubuntu"]:
            raise Failed("The NVIDIA driver isn't installed, and I only know how to install it on Ubuntu and systems based on it. "
                         "Install it the way your system describes, restart, and start the wizard again.")
        installed = run(["bash", "-c", "ls /usr/src | grep -c '^nvidia-' ; dpkg -l | grep -c '^ii  nvidia-driver'"])[1].split()
        if any(x != "0" for x in installed):
            why = " Secure Boot is on: at the next start the computer may show a blue 'MOK' screen; choose Enroll MOK." if st["secure_boot"] else ""
            job.pause("The NVIDIA driver is installed but isn't running yet. Restart the computer, then start the wizard again: "
                      "it continues here." + why)
        packages(job, ["ubuntu-drivers-common"])
        job.say("installing the NVIDIA driver (this takes a few minutes)")
        root_script("ubuntu-drivers install", on_line=job.detail)
    if driver_only:
        if "driver" in S.gpu_state()["missing"]:
            job.pause("The graphics driver is installed. It only starts working after a restart: restart the computer, then start the wizard again. "
                      "It remembers everything and continues here." + (" Secure Boot is on: at the next start the computer may show a blue 'MOK' screen; choose Enroll MOK."
                                                                       if st["secure_boot"] else ""))
        return None
    if "toolkit" in st["missing"]:
        job.say("adding NVIDIA's part for Docker")
        root_script("""
apt-get install -y -qq --no-install-recommends gnupg curl ca-certificates
curl -fsSL https://nvidia.github.io/libnvidia-container/gpgkey | gpg --dearmor --yes -o /usr/share/keyrings/nvidia-container-toolkit-keyring.gpg
curl -fsSL https://nvidia.github.io/libnvidia-container/stable/deb/nvidia-container-toolkit.list \\
  | sed 's#deb https://#deb [signed-by=/usr/share/keyrings/nvidia-container-toolkit-keyring.gpg] https://#g' > /etc/apt/sources.list.d/nvidia-container-toolkit.list
apt-get -o DPkg::Lock::Timeout=600 update -qq
apt-get -o DPkg::Lock::Timeout=600 install -y -qq nvidia-container-toolkit
""", on_line=job.detail)
    code, info = docker("info", "--format", "{{json .Runtimes}}")
    if '"nvidia"' not in info:
        root_script("nvidia-ctk runtime configure --runtime=docker\nsystemctl restart docker")
        docker_ready(fresh=True)
    # A driver that updates itself breaks every app that uses the card until the next restart.
    root_write("/etc/apt/apt.conf.d/52homelab-no-nvidia",
               "// Made by the homelab wizard: a graphics driver that updates by itself stops the apps that use the card.\n"
               'Unattended-Upgrade::Package-Blacklist { "nvidia-"; "libnvidia-"; "xserver-xorg-video-nvidia"; };\n')
    st = S.gpu_state()
    if not st["ready"]:
        why = " Secure Boot is on: at the next start the computer may show a blue 'MOK' screen; choose Enroll MOK." if st["secure_boot"] else ""
        job.pause("The graphics driver is installed. It only starts working after a restart: restart the computer, then start the "
                  "wizard again. It remembers everything and continues here." + why)
    job.say(f"{st['name']} is ready")


# ── Staying up ──────────────────────────────────────────────────────────────
def zram_on() -> bool:
    """From scratch, and started once: a second start while the first is busy leaves it half made."""
    on = lambda: "/dev/zram0" in Path("/proc/swaps").read_text()        # noqa: E731
    if not on():
        try:
            root_script("systemctl daemon-reload\nsystemctl stop dev-zram0.swap systemd-zram-setup@zram0.service 2>/dev/null || true\nmodprobe zram\nudevadm settle --timeout=10 || true\n"
                        "systemctl stop systemd-zram-setup@zram0.service 2>/dev/null || true\necho 1 > /sys/block/zram0/reset\n"
                        "systemctl reset-failed systemd-zram-setup@zram0.service dev-zram0.swap 2>/dev/null || true\nsystemctl start dev-zram0.swap")
        except Failed as e:
            C.log(str(e))
        time.sleep(1)
    return on()


def zram_possible(job) -> bool:
    """Slim server systems leave this part of the kernel out. Asked before the program that uses it goes in: that one makes every start
    of the computer wait a minute and a half for something that never comes."""
    if run(["modinfo", "zram"])[0]:
        extra = ["linux-image-extra-virtual"] if "ok installed" in run(["dpkg-query", "-W", "-f=${Status}", "linux-image-virtual"])[1] else []
        try:
            packages(job, [f"linux-modules-extra-{os.uname().release}", *extra])
        except Failed as e:
            C.log(str(e))
    return run(["modinfo", "zram"])[0] == 0


def memory(job):
    """Compressed swap in memory, so a busy moment makes the server slower instead of killing apps."""
    if S.ram_mb() > 33_000:
        return job.skip("plenty of memory")
    if not zram_possible(job):
        return job.skip("this system's kernel can't do it")
    packages(job, ["systemd-zram-generator"])
    size = min(4096, max(1024, S.ram_mb() // 4))
    root_write("/etc/systemd/zram-generator.conf",
               f"# Made by the homelab wizard\n[zram0]\nzram-size = {size}\ncompression-algorithm = zstd\nswap-priority = 100\n")
    root_write("/etc/sysctl.d/99-homelab-swap.conf", "# Made by the homelab wizard\nvm.swappiness=10\n")
    root(["sysctl", "-q", "-p", "/etc/sysctl.d/99-homelab-swap.conf"])
    if not zram_on():
        raise Failed("The extra memory didn't switch on. Look at: journalctl -u systemd-zram-setup@zram0")
    job.say(f"{size // 1024} GB of compressed extra memory")


def watchdog(job):
    """The computer's own watchdog restarts it when it's completely frozen."""
    if S.virtual():
        return job.skip("not in a virtual machine")
    cpu = Path("/proc/cpuinfo").read_text()
    mod = "sp5100_tco" if "AuthenticAMD" in cpu else "iTCO_wdt" if "GenuineIntel" in cpu else ""
    if not Path("/dev/watchdog0").exists() and mod:
        root(["modprobe", mod])
        time.sleep(1)
    if not Path("/dev/watchdog0").exists():
        return job.skip("this computer has no watchdog")
    if mod:
        root_write("/etc/modules-load.d/homelab-watchdog.conf", mod + "\n")
    if root_write("/etc/systemd/system.conf.d/homelab-watchdog.conf",
                  "# Made by the homelab wizard: a frozen computer restarts itself after 2 minutes.\n"
                  "[Manager]\nRuntimeWatchdogSec=2min\nRebootWatchdogSec=5min\n"):
        root(["systemctl", "daemon-reexec"])
    job.say("a frozen computer restarts itself after 2 minutes")


def updates(job):
    """Security updates for the system install themselves."""
    packages(job, ["unattended-upgrades"])
    root_write("/etc/apt/apt.conf.d/20auto-upgrades",
               'APT::Periodic::Update-Package-Lists "1";\nAPT::Periodic::Unattended-Upgrade "1";\n')
    job.say("security updates install themselves every day")


# ── Tailscale ───────────────────────────────────────────────────────────────
def tailscale(job, ssh: bool = False):
    st = S.tailscale()
    if not st["installed"]:
        job.say("downloading Tailscale's own installer")
        tmp = C.STATE_DIR / "tailscale-install.sh"
        code, out = run(["curl", "-fsSL", "--proto", "=https", "https://tailscale.com/install.sh", "-o", str(tmp)], timeout=60)
        if code:
            raise Failed(f"Couldn't download Tailscale. {out[-200:]}")
        root_script(f"sh {tmp}", on_line=job.detail)
        tmp.unlink(missing_ok=True)
    # The way in from outside must survive anything: it's the last thing to go and the first to come back.
    if root_write("/etc/systemd/system/tailscaled.service.d/keep-alive.conf",
                  "# Made by the homelab wizard\n[Unit]\nStartLimitIntervalSec=0\n[Service]\nOOMScoreAdjust=-1000\n"
                  "ManagedOOMPreference=omit\nMemoryMin=128M\nRestart=always\nRestartSec=1\n"):
        root_script("systemctl daemon-reload\nsystemctl restart tailscaled")
        time.sleep(2)
    if root_write("/etc/systemd/system/docker.service.d/after-tailscale.conf",
                  "# Made by the homelab wizard\n[Unit]\nAfter=tailscaled.service\nWants=tailscaled.service\n"):
        root(["systemctl", "daemon-reload"])
    if not S.tailscale()["up"]:
        def line(s):
            m = re.search(r"https://login\.tailscale\.com/\S+", s)
            if m:
                job.link(m.group(0), "Log in to Tailscale")
                job.say("waiting for you to log in to Tailscale (free account, 1 minute)")
        key = os.environ.get("WIZ_TAILSCALE_KEY_FILE")          # for tests: log in with a key from a file instead of the button
        code, out = root(["tailscale", "up", f"--operator={C.me().pw_name}", *(["--ssh"] if ssh else []), *([f"--auth-key=file:{key}"] if key else [])], timeout=1800, on_line=line)
        job.link("", "")
        if code or not S.tailscale()["up"]:
            raise Failed("Tailscale isn't connected yet. Press Try again and use the login button. Rather without it? Go back and switch off reaching your server from outside; you can add it later. " + out.strip()[-200:])
    else:
        root(["tailscale", "set", f"--operator={C.me().pw_name}", *(["--ssh"] if ssh else [])])
    st = S.tailscale()
    job.say(f"connected as {st['name']}")


def serve(job, wanted: dict[int, int]):
    """https addresses for the apps, only inside your own Tailscale network."""
    st = S.tailscale()
    if not st["up"]:
        raise Failed("Tailscale isn't connected.")
    import json
    now = {}
    try:
        for hp, h in (json.loads(run(["tailscale", "serve", "status", "--json"])[1]).get("Web") or {}).items():
            now[int(hp.rsplit(":", 1)[1])] = ((h.get("Handlers") or {}).get("/") or {}).get("Proxy", "")
    except ValueError:
        pass
    mine = C.read_json(C.STATE_DIR / "addresses.json", {})                    # what this wizard made earlier
    taken = []
    for https, port in dict(wanted).items():
        if now.get(https) == f"http://127.0.0.1:{port}":
            continue
        if now.get(https) and mine.get(str(https)) != now[https]:
            taken.append(f":{https} goes to {now[https]}")                # somebody's own address: not ours to change
            wanted.pop(https)
            continue

        def line(s):
            m = re.search(r"https://login\.tailscale\.com/\S+", s)
            if m:
                job.link(m.group(0), "Switch on https in Tailscale")
                job.say("Tailscale wants you to allow https once: press the button, then Enable")
        code, out = root(["tailscale", "serve", "--bg", f"--https={https}", f"http://127.0.0.1:{port}"], timeout=600, on_line=line)
        job.link("", "")
        if code:
            raise Failed(f"Tailscale couldn't make address :{https}. {out.strip()[-300:]}")
    for https, to in mine.items():
        if int(https) not in wanted and now.get(int(https)) == to:            # an app that isn't there any more
            root(["tailscale", "serve", f"--https={https}", "off"])
    C.write_private(C.STATE_DIR / "addresses.json", json.dumps({h: f"http://127.0.0.1:{p}" for h, p in wanted.items()}))
    if taken:
        job.notes.setdefault("watch", []).append(f"Tailscale already used these addresses for something of your own, so I left them alone: {', '.join(taken)}.")
    lines = ["#!/usr/bin/env bash", "# All Tailscale addresses of this server. Run it again after a reinstall:  bash tailscale-addresses.sh", "set -e"]
    lines += [f"tailscale serve --bg --https={h} http://127.0.0.1:{p}" for h, p in wanted.items()]
    C.write_private(C.WORK / "tailscale-addresses.sh", "\n".join(lines) + "\n", 0o700)
    if wanted:                                     # the certificate is made at the first visit, and that takes half a minute: be that visitor
        job.say("getting the certificate for them")
        for _ in range(3):
            if run(["curl", "-sS", "-m", "60", "-o", "/dev/null", f"https://{st['name']}:{next(iter(wanted))}/"], timeout=70)[0] == 0:
                break
    job.say(f"{len(wanted)} addresses on {st['name']}")
