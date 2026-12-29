"""What kind of computer is this? Only looks, never changes anything."""
from __future__ import annotations

import json
import os
import re
import shutil
import socket
import subprocess
from pathlib import Path

from . import common as C
from .runner import docker, docker_ready, root, run, sudo_ok


def os_info() -> dict:
    d = {}
    for line in Path("/etc/os-release").read_text().splitlines():
        if "=" in line:
            k, v = line.split("=", 1)
            d[k] = v.strip('"')
    like = f"{d.get('ID', '')} {d.get('ID_LIKE', '')}".split()
    return {"name": d.get("PRETTY_NAME", "Linux"), "id": d.get("ID", ""), "apt": bool(shutil.which("apt-get")),
            "ubuntu": "ubuntu" in like, "debian": "debian" in like or "ubuntu" in like}


def ram_mb() -> int:
    return int(re.search(r"MemTotal:\s+(\d+)", Path("/proc/meminfo").read_text()).group(1)) // 1024


def timezone() -> str:
    code, out = run(["timedatectl", "show", "-p", "Timezone", "--value"])
    return out.strip() if code == 0 and "/" in out else "UTC"


def lan() -> dict:
    """This computer's address at home, and the home network."""
    ip = net = ""
    code, out = run(["ip", "-j", "-4", "route", "show", "default"])
    try:
        dev = json.loads(out)[0]["dev"]
        a = json.loads(run(["ip", "-j", "-4", "addr", "show", "dev", dev])[1])[0]["addr_info"][0]
        ip = a["local"]
        import ipaddress
        net = str(ipaddress.ip_network(f"{ip}/{a['prefixlen']}", strict=False))
    except (ValueError, KeyError, IndexError):
        pass
    return {"ip": ip, "net": net or "192.168.1.0/24", "host": socket.gethostname()}


# ── Graphics cards ──────────────────────────────────────────────────────────
VENDORS = {"0x10de": "nvidia", "0x1002": "amd", "0x8086": "intel"}


def gpus() -> list[dict]:
    """Every graphics card in the computer, found by its hardware number, so also when no driver is installed."""
    out = []
    base = Path(os.environ.get("WIZ_PCI_DIR", "/sys/bus/pci/devices"))
    for d in sorted(base.iterdir()) if base.exists() else []:
        try:
            if not (d / "class").read_text().startswith("0x03"):
                continue
            vendor = VENDORS.get((d / "vendor").read_text().strip())
        except OSError:
            continue
        if not vendor:
            continue
        name = ""
        if shutil.which("lspci"):
            line = run(["lspci", "-s", d.name])[1].strip()
            m = re.search(r"\[([^\]]+)\]\s*(\(rev \w+\))?$", line)
            name = m.group(1) if m else line.split(": ", 1)[-1]
        out.append({"vendor": vendor, "name": name or {"nvidia": "NVIDIA", "amd": "AMD", "intel": "Intel"}[vendor] + " graphics",
                    "slot": d.name})
    return out


def gpu_state() -> dict:
    """kind: which GPU build of an app fits ('nvidia', 'dri' = Intel/AMD, or 'cpu').
    ready: can apps use it right now, and what is still missing."""
    cards = gpus()
    nv = [g for g in cards if g["vendor"] == "nvidia"]
    dri = [g for g in cards if g["vendor"] in ("intel", "amd")]
    st = {"cards": cards, "kind": "cpu", "driver": False, "toolkit": False, "ready": False, "missing": [], "name": "",
          "secure_boot": False}
    if nv:
        code, out = run(["nvidia-smi", "--query-gpu=name,memory.total,driver_version", "--format=csv,noheader"], timeout=20)
        st.update(kind="nvidia", name=nv[0]["name"], driver=code == 0, toolkit=bool(shutil.which("nvidia-ctk")))
        if code == 0:
            p = [x.strip() for x in out.strip().splitlines()[0].split(",")]
            st.update(name=p[0], memory=p[1], driver_version=p[2])
        else:
            st["missing"].append("driver")
            st["secure_boot"] = "enabled" in run(["mokutil", "--sb-state"])[1]
        if not st["toolkit"]:
            st["missing"].append("toolkit")
        st["ready"] = not st["missing"]
    elif dri:
        nodes = sorted(str(p) for p in Path("/dev/dri").glob("renderD*"))
        st.update(kind="dri", name=dri[0]["name"], driver=bool(nodes), node=nodes[0] if nodes else "", ready=bool(nodes))
        if not nodes:
            st.update(kind="cpu", missing=["driver"])
    return st


def card_mb() -> int:
    """The memory of all NVIDIA cards together. 0 when it can't be read."""
    code, out = run(["nvidia-smi", "--query-gpu=memory.total", "--format=csv,noheader,nounits"], timeout=20)
    return sum(int(x) for x in out.split() if x.isdigit()) if code == 0 else 0


# ── Drives ──────────────────────────────────────────────────────────────────
SKIP_FS = {"swap", "crypto_LUKS", "LVM2_member", "linux_raid_member", "squashfs", "iso9660", "zfs_member"}
GOOD_FS = {"ext4", "ext3", "xfs", "btrfs"}


def _flat(devs, parent=None):
    for d in devs:
        d["_parent"] = parent or d
        yield d
        yield from _flat(d.get("children") or [], parent or d)


def fixed(mount: str) -> bool:
    """Is this drive there again after a restart? A drive the desktop opened by itself isn't, until somebody opens it again."""
    if mount == "/":
        return True
    try:
        rows = [x.split() for x in Path("/etc/fstab").read_text().splitlines() if x.strip() and not x.lstrip().startswith("#")]
    except OSError:
        rows = []
    if any(len(r) > 1 and re.sub(r"\\([0-7]{3})", lambda m: chr(int(m[1], 8)), r[1]).rstrip("/") == mount for r in rows):
        return True
    code, unit = run(["systemd-escape", "-p", "--suffix=mount", mount])
    return code == 0 and bool(run(["systemctl", "show", "-P", "FragmentPath", "--", unit.strip()])[1].strip())


def drives() -> list[dict]:
    """Drives with a file system: the ones in use (with free space) and the ones that don't have a fixed folder yet ('open' is where
    one of those is for the moment)."""
    code, out = run(["lsblk", "-J", "-b", "-o", "NAME,PATH,TYPE,SIZE,FSTYPE,LABEL,UUID,MOUNTPOINTS,ROTA,RM,MODEL,TRAN"])
    if code:
        return []
    res = []
    for d in _flat(json.loads(out)["blockdevices"]):
        fs, mounts = d.get("fstype") or "", [m for m in d.get("mountpoints") or [] if m and m.startswith("/")]
        if not fs or fs in SKIP_FS or d["type"] == "loop":
            continue
        mounts = [m for m in mounts if not re.match(r"^/(boot|snap|var/snap|var/lib|run/(?!media)|sysroot)", m)]
        if (d.get("mountpoints") or [None])[0] and not mounts:
            continue
        if fs == "vfat" and not mounts and int(d["size"]) < 3_000_000_000:
            continue                                # the start-up partition
        mount = "/" if "/" in mounts else (min(mounts, key=len) if mounts else "")
        now = ""
        if mount and not fixed(mount):
            mount, now = "", mount
        p = d["_parent"]
        x = {"dev": d["path"], "mount": mount, "open": now, "fs": fs, "uuid": d.get("uuid") or "", "label": d.get("label") or "",
             "size": int(d["size"]), "free": None, "model": (p.get("model") or "").strip(),
             "kind": "USB drive" if p.get("tran") == "usb" else "hard drive" if d.get("rota") else "SSD",
             "system": mount == "/", "good": fs in GOOD_FS}
        if mount or now:
            s = os.statvfs(mount or now)
            x["free"] = s.f_bavail * s.f_frsize
            x["size"] = s.f_blocks * s.f_frsize
        res.append(x)
    res.sort(key=lambda x: (not x["mount"], x["system"], -x["size"]))
    return res


def mount_of(path: str) -> str:
    """The mount point a folder is (or will be) on."""
    p = Path(path)
    while not p.exists():
        p = p.parent
    p = p.resolve()
    while not os.path.ismount(p):
        p = p.parent
    return str(p)


def free_bytes(path: str) -> int:
    s = os.statvfs(mount_of(path))
    return s.f_bavail * s.f_frsize


def docker_kind() -> str:
    """Which Docker is this: '' for the normal Engine, else 'snap', 'podman' or 'desktop'."""
    where = os.path.realpath(shutil.which("docker") or "")
    if "/snap" in where or "podman" in where or "podman" in run(["docker", "--version"])[1].lower():
        return "snap" if "/snap" in where else "podman"
    if run(["systemctl", "cat", "docker.service"])[0] and (Path("/opt/docker-desktop").exists() or (Path.home() / ".docker/desktop").exists()):
        return "desktop"
    return ""


# ── What is already here ────────────────────────────────────────────────────
def listening() -> set[int]:
    """TCP ports something already listens on."""
    out = set()
    for line in run(["ss", "-Hltn"])[1].splitlines():
        m = re.search(r":(\d+)\s", line.split(None, 3)[3] + " ")
        if m:
            out.add(int(m.group(1)))
    return out


def containers() -> list[dict]:
    how = docker_ready()
    if how in ("missing", "stopped"):
        return []
    if how and not sudo_ok():
        return []
    ask = ["ps", "-a", "--format", "{{json .}}"]
    code, out = root(["docker", *ask], timeout=30) if how else docker(*ask)      # Docker is there, but this person may not use it yet
    res = []
    for line in out.splitlines() if code == 0 else []:
        try:
            c = json.loads(line)
        except ValueError:
            continue
        labels = c.get("Labels", "")
        m = re.search(r"com\.docker\.compose\.project\.working_dir=([^,]*)", labels)
        project = re.search(r"com\.docker\.compose\.project=([^,]*)", labels)
        res.append({"name": c["Names"], "image": c["Image"], "state": c.get("State", ""), "ports": c.get("Ports", ""), "project": project.group(1) if project else "",
                    "ours": bool(m and m.group(1).startswith(str(C.STACKS)))})
    return res


def tailscale() -> dict:
    if not shutil.which("tailscale"):
        return {"installed": False, "up": False}
    code, out = run(["tailscale", "status", "--json"], timeout=15)
    try:
        s = json.loads(out)
    except ValueError:
        return {"installed": True, "up": False}
    me = s.get("Self") or {}
    return {"installed": True, "up": s.get("BackendState") == "Running", "name": (me.get("DNSName") or "").rstrip("."),
            "ip": next((i for i in me.get("TailscaleIPs") or [] if "." in i), ""),
            "https": bool(s.get("CertDomains")), "login": s.get("AuthURL") or "",
            "others": sorted({p.get("HostName", "") for p in (s.get("Peer") or {}).values() if p.get("Online")})}


def virtual() -> bool:
    return subprocess.run(["systemd-detect-virt", "-q"], check=False).returncode == 0 if shutil.which("systemd-detect-virt") else False


def look() -> dict:
    """Everything the first page shows."""
    d = docker_ready(fresh=True)
    version = root_dir = ""
    if not d:
        version = docker("version", "--format", "{{.Server.Version}}")[1].strip()
        root_dir = docker("info", "--format", "{{.DockerRootDir}}")[1].strip()
    compose = not d and docker("compose", "version")[0] == 0
    return {"os": os_info(), "ram_mb": ram_mb(), "cpus": os.cpu_count() or 1, "tz": timezone(), "lan": lan(),
            "gpu": gpu_state(), "drives": drives(), "docker": {"problem": d, "version": version, "root": root_dir, "compose": compose},
            "tailscale": tailscale(), "containers": containers(), "user": C.me().pw_name, "home": C.me().pw_dir,
            "virtual": virtual()}
