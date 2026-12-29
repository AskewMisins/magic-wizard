"""Installs the watch as a system service that always comes back, plus a small helper that reads the drives' health."""
import hashlib
import json
import os
import re
import secrets
import shutil
from pathlib import Path

from engine import common as C
from engine.runner import Failed, root, root_script, root_write


def check(plan):
    if plan.setting("watch", "WATCH_TOKEN") and not re.fullmatch(r"\d{4,15}", str(plan.setting("watch", "WATCH_OWNER"))):
        yield "WATCH_OWNER", "Server watch: press Connect my Telegram, so the bot knows who you are."


def after(app):
    d = C.WORK / "watch"
    d.mkdir(exist_ok=True)
    shutil.copytree(app.stack / "src", d, dirs_exist_ok=True)
    # an add-on pack isn't in the releases, so with one on top an update would take it away
    site = {} if app.plan.cat.packs else C.read_json(C.ROOT / "engine/release.json", {})
    wizard = {"version": C.VERSION, "check": app.env["WIZARD_CHECK"] == "true", **site}
    C.write_private(d / "settings.json", json.dumps({
        "port": int(app.env["PORT"]), "bind": app.env["BIND"], "token": app.env["WATCH_TOKEN"], "owner": app.env["WATCH_OWNER"],
        "auto_update": app.env["AUTO_UPDATE"] == "true", "manifest": str(C.STATE_DIR / "manifest.json"), "docker_config": str(C.STATE_DIR / "docker-client"),
        "owner_name": app.owner["name"], "wizard": wizard}))
    if not (d / "bots.json").exists():           # bots and switches from the dashboard; the backup wants to find it
        C.write_private(d / "bots.json", "{}")
    if app.owner["password"]:                    # only a scrambled form of the password is kept
        scramble = lambda salt: hashlib.scrypt(app.owner["password"].encode(), salt=salt, n=2 ** 14, r=8, p=1, dklen=32).hex()      # noqa: E731
        old = C.read_json(d / "login.json", {})
        if not old or scramble(bytes.fromhex(old["salt"])) != old["hash"]:         # another password logs everybody out; the same one doesn't
            salt = secrets.token_bytes(16)
            C.write_private(d / "login.json", json.dumps({"salt": salt.hex(), "hash": scramble(salt)}))
    from engine import handoff
    handoff.write(app.job)                       # so it starts with the full list of apps
    user = C.me().pw_name
    root(["install", "-D", "-o", "root", "-g", "root", "-m", "755", str(d / "drives.py"), "/usr/local/lib/homelab/drives.py"])
    root_write("/etc/systemd/system/homelab-drives.service",
               "[Unit]\nDescription=Home server: read the drives' health\n[Service]\nType=oneshot\n"
               # rights that a power cut left behind go too
               "ExecStartPre=-/bin/sh -c 'systemctl -q is-active homelab-setup.service || rm -f /etc/sudoers.d/homelab-setup'\n"
               "ExecStart=/usr/bin/python3 /usr/local/lib/homelab/drives.py\nNice=10\n")
    root(["install", "-D", "-o", "root", "-g", "root", "-m", "755", str(d / "keep.py"), "/usr/local/lib/homelab/keep.py"])
    what = {}
    for i in app.plan.install:
        if not app.plan.cat.modules[i].host:
            b = app.plan.cat.modules[i].get("backup") or {}
            what[i] = {"folders": sorted({i} | {x.split("/")[1] for x in b.get("paths", []) if x.startswith("{apps}/")}), "exclude": b.get("exclude", [])}
    root_write("/etc/homelab/keep.json", json.dumps({"apps": app.plan.appdata, "what": what}, indent=1) + "\n")
    root_write("/etc/systemd/system/homelab-keep@.service",
               "[Unit]\nDescription=Home server: a copy of an app's data around an update (%i)\n[Service]\nType=oneshot\n"
               "ExecStart=/usr/bin/python3 /usr/local/lib/homelab/keep.py %i\nNice=10\n")
    root_write("/etc/polkit-1/rules.d/50-homelab-keep.rules", f"""// Made by the homelab wizard: around an update the server watch may keep a copy of an app's data, and put it back.
polkit.addRule(function(action, subject) {{
  if (action.id == "org.freedesktop.systemd1.manage-units" && /^homelab-keep@(save|back|drop)-[a-z0-9-]+\\.service$/.test(action.lookup("unit")) && action.lookup("verb") == "start" && subject.user == "{user}") return polkit.Result.YES;
}});
""")
    root(["install", "-D", "-o", "root", "-g", "root", "-m", "755", str(d / "renew.py"), "/usr/local/lib/homelab/renew.py"])
    root_write("/etc/homelab/wizard.json", json.dumps({**site, "version": C.VERSION, "root": str(C.ROOT), "work": str(C.WORK), "apps": app.plan.appdata, "user": user, "uid": os.getuid(), "gid": os.getgid()},
                                                      indent=1) + "\n")
    root_write("/etc/systemd/system/homelab-wizard@.service",
               "[Unit]\nDescription=Home server: a newer version of the wizard (%i)\nAfter=docker.service\n[Service]\nType=oneshot\n"
               "ExecStart=/usr/bin/python3 /usr/local/lib/homelab/renew.py %i\nExecStopPost=/bin/rm -f /etc/sudoers.d/homelab-updating\n")
    root_write("/etc/polkit-1/rules.d/50-homelab-wizard.rules", f"""// Made by the homelab wizard: the dashboard may start an update of the wizard. What comes in has to be signed by its makers.
polkit.addRule(function(action, subject) {{
  if (action.id == "org.freedesktop.systemd1.manage-units" && /^homelab-wizard@([0-9.]{{3,14}}|tidy)\\.service$/.test(action.lookup("unit")) && action.lookup("verb") == "start" && subject.user == "{user}") return polkit.Result.YES;
  if (action.id == "org.freedesktop.systemd1.manage-units" && /^homelab-(setup|programs@(look|docker|tailscale|nvidia|system))\\.service$/.test(action.lookup("unit")) && action.lookup("verb") == "start" && subject.user == "{user}") return polkit.Result.YES;
}});
""")
    # the wizard's own page, opened from the dashboard; and the computer's own programs
    for f in ("setup.py", "programs.py"):
        root(["install", "-D", "-o", "root", "-g", "root", "-m", "755", str(d / f), f"/usr/local/lib/homelab/{f}"])
    root_write("/etc/systemd/system/homelab-setup.service",
               "[Unit]\nDescription=Home server: the wizard, opened from the dashboard\nAfter=docker.service\n[Service]\nType=exec\nExecStart=/usr/bin/python3 /usr/local/lib/homelab/setup.py\n"
               "ExecStopPost=/bin/rm -f /etc/sudoers.d/homelab-setup\n")
    root_write("/etc/systemd/system/homelab-programs@.service",
               "[Unit]\nDescription=Home server: the computer's own programs (%i)\nAfter=network-online.target\n[Service]\nType=oneshot\nExecStart=/usr/bin/python3 /usr/local/lib/homelab/programs.py %i\nNice=10\n")
    root_write("/etc/systemd/system/homelab-drives.timer",
               "[Unit]\nDescription=Home server: drive health every 30 minutes\n[Timer]\nOnBootSec=2min\nOnUnitActiveSec=30min\n[Install]\nWantedBy=timers.target\n")
    root_write("/etc/systemd/system/homelab-watch.service", f"""[Unit]
Description=Home server: watch and dashboard
After=network-online.target tailscaled.service docker.service
Wants=network-online.target
StartLimitIntervalSec=0
[Service]
User={user}
SupplementaryGroups=docker
WorkingDirectory={d}
ExecStart=/usr/bin/python3 -u {d}/watch.py
Restart=always
RestartSec=10
OOMScoreAdjust=-900
ManagedOOMPreference=omit
[Install]
WantedBy=multi-user.target
""")
    # the dashboard's rescue buttons: only this user, only these
    verbs = " || ".join(f'action.lookup("verb") == "{v}"' for v in app.module.get("docker_buttons") or ["start", "restart"])
    root_write("/etc/polkit-1/rules.d/50-homelab-reboot.rules", f"""// Made by the homelab wizard: the dashboard may restart the computer, and Docker when it hangs.
polkit.addRule(function(action, subject) {{
  if ((action.id == "org.freedesktop.login1.reboot" || action.id == "org.freedesktop.login1.reboot-multiple-sessions") && subject.user == "{user}") return polkit.Result.YES;
  if (action.id == "org.freedesktop.systemd1.manage-units" && (action.lookup("unit") == "docker.service" || action.lookup("unit") == "docker.socket") && ({verbs}) && subject.user == "{user}") return polkit.Result.YES;
}});
""")
    root_script("systemctl daemon-reload\nsystemctl enable --now homelab-drives.timer\nsystemctl start homelab-drives.service || true\n"
                "systemctl start --no-block homelab-programs@look.service || true\nsystemctl enable homelab-watch.service\nsystemctl restart homelab-watch.service")
    app.wait_http("/api/hello", 40, ok=lambda c, a: c == 200)
    if not app.env["WATCH_TOKEN"] and not C.read_json(d / "bots.json", {}).get("bots"):
        app.note("No Telegram bot, so warnings only show on the dashboard. You can add one there any time, under Telegram bots.")
    app.note("Bookmark the dashboard. You log in with the password you chose here.")


def off(job):
    root_script("systemctl disable --now homelab-watch.service homelab-drives.timer")
