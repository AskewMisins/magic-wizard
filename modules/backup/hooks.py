"""Installs the nightly backup. It runs as the administrator, because some apps' files belong to other users."""
import json
import os
from pathlib import Path

from engine import common as C
from engine import handoff
from engine import system as S
from engine.runner import Failed, root, root_script, root_write, run

STATUS = "/var/lib/homelab/backup.json"


def after(app):
    plan = app.plan
    man = handoff.manifest(app.job)
    dirs = {k: v["path"] for k, v in man["folders"].items()}
    cfg = {"out": dirs["backups"], "uid": os.getuid(), "gid": os.getgid(), "keep": [str(C.STACKS), str(C.STATE_DIR), str(C.WORK / "SERVER.md")],
           "apps": [{"id": a["id"], **a["backup"]} for a in man["apps"] if a["backup"] and a["installed_by_wizard"]],
           "copy": [dirs[k] for k in ("photos", "documents") if k in dirs] if app.env["COPY_FILES"] == "true" else [],
           "mounts": sorted({d["mount"] for d in man["drives"] if d["mount"] != "/"}),
           "stacks": str(C.STACKS), "state": str(C.STATE_DIR), "off": str(C.WORK / "watch/state.json"), "home": str(Path.home()), "folders": dirs}
    root_write("/etc/homelab/backup.json", json.dumps(cfg, indent=1) + "\n", "600")
    root(["install", "-D", "-o", "root", "-g", "root", "-m", "755", str(app.stack / "src/backup.py"), "/usr/local/lib/homelab/backup.py"])
    root(["install", "-D", "-o", "root", "-g", "root", "-m", "755", str(app.stack / "src/restore.py"), "/usr/local/lib/homelab/restore.py"])
    root_write("/etc/systemd/system/homelab-backup.service",
               "[Unit]\nDescription=Home server: nightly backup\nAfter=docker.service local-fs.target\n[Service]\nType=oneshot\nExecStart=/usr/bin/python3 /usr/local/lib/homelab/backup.py\n"
               "Nice=19\nIOSchedulingClass=idle\n")
    root_write("/etc/systemd/system/homelab-backup.timer",
               "[Unit]\nDescription=Home server: backup every night\n[Timer]\nOnCalendar=*-*-* 03:00:00\nPersistent=true\nRandomizedDelaySec=5min\n[Install]\nWantedBy=timers.target\n")
    user = C.me().pw_name
    root_write("/etc/polkit-1/rules.d/50-homelab-backup.rules", f"""// Made by the homelab wizard: the dashboard may start the backup.
polkit.addRule(function(action, subject) {{
  if (action.id == "org.freedesktop.systemd1.manage-units" && action.lookup("unit") == "homelab-backup.service" && action.lookup("verb") == "start" && subject.user == "{user}") return polkit.Result.YES;
}});
""")
    root_script("systemctl daemon-reload\nsystemctl enable --now homelab-backup.timer")
    fs = next((d["fs"] for d in S.drives() if d["mount"] == S.mount_of(dirs["backups"])), "")
    if fs in ("vfat", "exfat", "ntfs"):
        app.note(f"The backups are on a drive with a Windows format ({fs}). Such a drive can't keep files private: everybody with a login on this computer can read them, with the passwords "
                 "of all your apps in it. Better: a drive that was formatted on Linux (ext4).")
    if S.mount_of(dirs["backups"]) == S.mount_of(plan.appdata):
        app.note("The backups are on the same drive as the apps. If that drive dies, both are gone: choose another drive for them when you have one.")


def last(app) -> dict:
    """The last page of the setup: what is kept, the first one right now, and one outside this computer."""
    d = app.plan.dir("backups") + "/settings"
    big = [app.plan.dir(k) for k in ("photos", "documents") if k in app.plan.used_dirs()]
    steps = ["Plug in a USB drive that normally lies somewhere else.",
             f"Open the folder {d} and copy the newest file onto it. Its name is homelab- with the date.",
             "Take the drive out and keep it away from this computer: at work, with family, in another building.",
             "Do that once a month."]
    away = {"title": "Once a month: a copy outside this computer",
            "text": "Everything above lives in this one computer. If it's stolen, burns or dies with its drives, the backups are gone too. So save one a month on a second drive that is NOT in this computer.",
            "steps": steps, "warn": "This file holds the passwords of all your apps. Whoever has it can get in everywhere, so keep it as private as your house key."}
    if os.path.exists("/usr/sbin/sshd"):
        away["command"] = {"title": "Is there no screen on this computer? Do it from your own computer",
                           "cmd": f"scp \"{C.me().pw_name}@{app.plan.lan['ip'] or app.plan.lan['host']}:{d}/homelab-newest.tar.zst\" .",
                           "does": "Paste this in a terminal on your own computer. It copies the newest backup to the folder you're in. It asks for the password you log in with on the server; you don't see it while you type.",
                           "see": "A line that ends in 100%."}
    return {"title": "Your backups", "lines": [
        "Backups are part of your server now. Every night at 3 it saves the settings, accounts and databases of all your apps in one file, and reads that file back to be sure it's good.",
        "It keeps the last 7 days, 8 Sundays, and the first one of every month for a year. Older ones go by themselves.",
        f"They are in {d}." + (f" Your big files are not in it. Copy these folders too if you can't miss them: {', '.join(big)}." if big and app.env.get("COPY_FILES") != "true" else "")],
        "button": "Make the first backup now", "busy": "Making the first backup. It takes a few minutes; you can leave this page open.",
        "command": {"title": "Rather do it yourself?", "cmd": f"sudo systemctl start homelab-backup; cat {STATUS}",
                    "does": "Paste this in a terminal on this computer. It makes a backup right away. It asks for your password; you don't see it while you type. Then it's quiet for a few minutes.",
                    "see": 'A line with "ok": true in it.'}, "away": away}


def last_go(app) -> str:
    """Makes it and tells what came out. Raises when it didn't work."""
    def now():
        return C.read_json(Path(STATUS), {})
    before = now().get("at", 0)
    start = ["systemctl", "--no-ask-password", "start", "homelab-backup.service"]
    if run(start, timeout=6 * 3600)[0] and now().get("at", 0) <= before:       # you may start it without a password; if not, the administrator can
        try:
            root(start, timeout=6 * 3600)
        except Failed:
            raise Failed("This needs your password. Paste the line below in a terminal on this computer; it does the same.") from None
    s = now()
    if s.get("at", 0) <= before or not s.get("ok"):
        raise Failed("The backup didn't work: " + (s.get("text") if s.get("at", 0) > before else "it didn't start") + ". Details: sudo journalctl -u homelab-backup -n 30")
    size = f"{s['size'] / 1e9:.1f} GB" if s["size"] >= 1e9 else f"{max(1, round(s['size'] / 1e6))} MB"
    return f"It worked. {s['files']} files and {s['databases']} databases, {size}, read back and all good. It's here: {s['file']}"


def last_without() -> dict:
    return {"title": "You have no backups", "lines": ["You left the nightly backup out. If a drive dies or an update goes wrong, your settings, accounts and databases are gone.",
                                                      "Changed your mind? Start the wizard again and tick Nightly backup."]}


def off(job):
    root_script("systemctl disable --now homelab-backup.timer")
