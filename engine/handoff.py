"""What the finished server looks like, written down twice: manifest.json for programs (server watch, dashboard, backup)
and SERVER.md for people and AI helpers. No password or key ever goes in either."""
from __future__ import annotations

import json
import time

from . import common as C
from . import system as S


def manifest(job) -> dict:
    p = job.plan
    apps = []
    for i in p.ids:
        m = p.cat.modules[i]
        mine = p.apps[i]["mode"] == "install"
        b = p.fill(m.get("backup") or {}, i)
        help_file = m.file("help.md")
        apps.append({"id": i, "title": m.title, "tagline": m.get("tagline"), "category": m.get("category"), "installed_by_wizard": mine,
                     "kind": "service" if m.host else "docker", "url": p.url(i), "local": p.local_url(i),
                     "health": (m.get("health") or {}).get("path", ""), "containers": p.container_names(i) if mine and not m.host else [],
                     "stack": str(C.STACKS / i) if mine else "", "folders": {k: p.dir(k) for k in m.get("dirs") or []},
                     "backup": b, "gpu": p.gpu(i), "ram_mb": m.get("ram_mb", 0), "gpu_mb": m.get("gpu_mb", 0), "updates": m.get("updates", "auto"), "updates_why": m.get("updates_why", ""), "notes": m.get("notes", ""), "net_of": m.get("net_of", ""), "site": m.get("site"),
                     "help": p.fill(help_file.read_text(), i) if help_file else ""})
    used = p.used_dirs()
    mounts = {S.mount_of(p.dir(k)) for k in used} | {S.mount_of(p.appdata), "/"}
    drives = {d["mount"]: d for d in S.drives() if d["mount"]}
    return {"made": time.strftime("%Y-%m-%d %H:%M"), "version": C.VERSION, "host": p.lan["host"], "lan_ip": p.lan["ip"],
            "tailscale": p.ts.get("name", ""), "tz": p.a.get("tz") or "UTC", "user": C.me().pw_name, "work": str(C.WORK),
            "appdata": p.appdata, "folders": {k: {"label": p.cat.folders[k]["label"], "path": p.dir(k)} for k in used},
            "drives": [{"mount": m, "name": (drives.get(m) or {}).get("label") or ("System drive" if m == "/" else m.rsplit("/", 1)[-1]),
                        "kind": (drives.get(m) or {}).get("kind", "")} for m in sorted(mounts)],
            "gpu": p.a.get("_gpu", ""), "programs": S.os_info()["apt"], "apps": apps,
            "catalog": [{"id": i, "title": m.title, "tagline": m.get("tagline"), "about": m.get("about"), "category": m.get("category"), "ram_mb": m.get("ram_mb", 0), "disk_gb": m.get("disk_gb", 1),
                         "needs": [p.cat.modules[n].title for n in m.get("needs") or []], "settings": [s["label"] for s in m.get("settings") or [] if s["type"] not in ("generated", "made")]} for i, m in p.cat.modules.items()]}


def write(job):
    man = manifest(job)
    C.write_private(C.STATE_DIR / "manifest.json", json.dumps(man, indent=1, ensure_ascii=False))
    C.write_private(C.WORK / "SERVER.md", text(job, man), 0o600)


def text(job, man: dict) -> str:
    p = job.plan
    L = [f"# This server: {man['host']}", "",
         f"Written by the homelab wizard on {man['made']}. It describes how everything is set up, for you or for an AI helper",
         "that has to fix or change something. There are **no passwords or keys in this file**; they are in the `.env` files named below.", "",
         "## Rules for whoever works on this", "",
         "1. Look first, change second. Ask the owner before deleting, overwriting, or opening something to the internet.",
         "2. Never print the contents of a `.env` file.",
         "3. Don't delete folders under *Where files live*. Those are the owner's own files.",
         f"4. Change an app by running the wizard again, or by editing its folder in `{C.STACKS}` and then running `docker compose up -d` there.", "",
         "## The computer", ""]
    o = S.os_info()
    L += [f"- System: {o['name']}, {S.ram_mb() / 1024:.0f} GB memory", f"- User: `{man['user']}`, time zone {man['tz']}",
          f"- Home network address: {man['lan_ip'] or 'unknown'}"]
    if man["tailscale"]:
        L.append(f"- Tailscale name: `{man['tailscale']}`")
    g = S.gpu_state()
    if g["cards"]:
        L.append(f"- Graphics card: {g['name']}" + (f" (driver {g['driver_version']})" if g.get("driver_version") else ""))
    L += ["", "| Drive | Mounted at |", "|---|---|"]
    L += [f"| {d['name']} | `{d['mount']}` |" for d in man["drives"]]
    L += ["", "## Where files live", "", "| What | Folder |", "|---|---|"]
    L += [f"| {f['label']} | `{f['path']}` |" for f in man["folders"].values()]
    L += [f"| App settings and databases | `{man['appdata']}` |", f"| Setup files (one folder per app) | `{C.STACKS}` |", "",
          "## Apps", "", "| App | Address | Runs as | Setup folder |", "|---|---|---|---|"]
    for a in man["apps"]:
        runs = ", ".join(f"`{c}`" for c in a["containers"]) or ("on the computer itself" if a["installed_by_wizard"] else "installed by the owner")
        L.append(f"| {a['title']} | {a['url'] or '–'} | {runs} | {'`' + a['stack'] + '`' if a['stack'] else '–'} |")
    L += ["", "Apps talk to each other over the Docker network `homelab`, by container name.", "",
          "## Everyday commands", "", "Don't update the wizard itself with git: use the button on the dashboard, it makes a backup first. Back to before that update: `sudo homelab-back`.", "", "```bash", "docker ps                                   # what is running",
          "docker logs --tail 50 NAME                  # why something isn't",
          f"cd {C.STACKS}/APP && docker compose up -d   # start or apply changes",
          f"cd {C.STACKS}/APP && docker compose pull && docker compose up -d   # update", "```", ""]
    extra = [(a["title"], a["help"].strip()) for a in man["apps"] if a["help"].strip()]
    if extra:
        L += ["## Per app", ""]
        for t, h in extra:
            L += [f"### {t}", "", p.fill(h), ""]
    if job.notes:
        L += ["## Left to do by hand (told to the owner after the installation)", ""]
        for i, ns in job.notes.items():
            L += [f"- **{p.cat.modules[i].title}:** {n}" for n in ns]
        L.append("")
    return "\n".join(L)
