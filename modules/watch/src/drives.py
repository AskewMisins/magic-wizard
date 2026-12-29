#!/usr/bin/env python3
"""Reads the health of every drive (SMART) and writes a short summary the server watch can read. Runs as root every 30 minutes.
Sleeping hard drives are left asleep."""
import json
import subprocess
import time
from pathlib import Path

OUT = Path("/var/lib/homelab/drives.json")
BAD = {5: "replaced sectors", 187: "read errors", 197: "sectors that are failing", 198: "unreadable sectors"}


def smartctl(*args):
    try:
        return json.loads(subprocess.run(["smartctl", "-j", *args], capture_output=True, text=True, timeout=60).stdout)
    except (ValueError, OSError, subprocess.TimeoutExpired):
        return {}


def main():
    try:
        old = json.loads(OUT.read_text())["drives"]
    except (OSError, ValueError, KeyError):
        old = {}
    drives = {}
    for dev in smartctl("--scan").get("devices", []):
        name = dev["name"]
        i = smartctl("-a", "-n", "standby", "-d", dev.get("type", "auto"), name)
        if not i.get("model_name"):
            if name in old:
                drives[name] = {**old[name], "asleep": True}
            continue
        d = {"model": i["model_name"], "temp": i.get("temperature", {}).get("current"), "hours": i.get("power_on_time", {}).get("hours"),
             "ssd": i.get("rotation_rate", 1) == 0 or "nvme" in name, "problems": []}
        if i.get("smart_status", {}).get("passed") is False:
            d["problems"].append("its own health check failed")
        for a in i.get("ata_smart_attributes", {}).get("table", []):
            if a.get("id") in BAD and a.get("raw", {}).get("value", 0) > 0:
                d["problems"].append(f"{a['raw']['value']} {BAD[a['id']]}")
        n = i.get("nvme_smart_health_information_log")
        if n:
            d["wear"] = n.get("percentage_used")
            if n.get("critical_warning"):
                d["problems"].append("it reports a critical warning")
            if n.get("media_errors"):
                d["problems"].append(f"{n['media_errors']} read errors")
            if (n.get("percentage_used") or 0) >= 90:
                d["problems"].append(f"{n['percentage_used']}% worn out")
        drives[name] = d
    OUT.parent.mkdir(parents=True, exist_ok=True)
    tmp = OUT.with_suffix(".tmp")
    tmp.write_text(json.dumps({"at": time.time(), "drives": drives}))
    tmp.chmod(0o644)
    tmp.replace(OUT)


if __name__ == "__main__":
    main()
