"""A new computer from the nightly backup of an earlier one: the answers are filled in from it, and every app gets its data before it starts."""
from __future__ import annotations

import json
import os
import re
from pathlib import Path

from . import common as C
from . import handoff, host
from .runner import Failed, root, run, sudo_ok

TOOL = C.ROOT / "modules/backup/src/restore.py"
TMP = C.STATE_DIR / "from-backup"
CFG = C.STATE_DIR / "from-backup.json"


def look_for(look: dict) -> str:
    """The newest backup on the drives that are open. The folder is closed to other users, so this looks as administrator."""
    if not sudo_ok():
        return ""
    tops = [d["mount"] or d["open"] for d in look["drives"] if (d["mount"] or d["open"]) not in ("", "/")] + [str(Path.home()), "/media", "/mnt"]
    out = root(["find", *dict.fromkeys(tops), "-xdev", "-maxdepth", "5", "-name", "homelab-????-??-??.tar.zst"], timeout=60)[1]
    return max((x for x in out.splitlines() if x.startswith("/")), key=lambda p: (os.path.basename(p), p), default="")


def _read(file: str, name: str) -> dict:
    code, out = root(["tar", "-xO", "--zstd", "-f", file, name], timeout=1800)
    try:
        return json.loads(out) if code == 0 else {}
    except ValueError:
        return {}


def answers(file: str, look: dict) -> dict:
    """What was filled in on the earlier server, made to fit this one."""
    if not re.fullmatch(r"/[^\0\n]+\.tar\.zst", file) or root(["test", "-f", file])[0]:
        raise Failed("That file isn't there. It's the whole path, like /media/you/USB/homelab-2026-12-01.tar.zst.")
    if run(["zstd", "--version"])[0]:
        host.packages(type("Job", (), {"say": staticmethod(C.log), "detail": staticmethod(C.log)}), ["zstd"])
    then = _read(file, "backup.json")
    if not then.get("state"):
        raise Failed("This isn't a backup from this wizard, or it's damaged.")
    a = _read(file, f"files{then['state']}/answers.json")
    if not a.get("apps"):
        raise Failed("This backup doesn't hold the answers of the earlier setup.")
    if then["home"] != str(Path.home()):                      # another user name here
        for k, d in a["folders"].items():
            a["folders"][k] = str(Path.home()) + d[len(then["home"]):] if d.startswith(then["home"] + "/") else d
    if look["gpu"]["kind"] == "cpu":                          # no graphics card any more
        for x in a["apps"].values():
            x["gpu"] = "cpu"
    a["from_backup"] = {"file": file, "made": re.search(r"\d{4}-\d\d-\d\d|$", os.path.basename(file))[0] or "an unknown day"}
    return a


def unpack(job):
    """The folders with each app's settings and passwords. Then the apps start with the passwords their data knows."""
    p = job.plan
    file = p.a["from_backup"]["file"]
    if root(["test", "-f", file])[0]:
        raise Failed(f"The backup isn't there any more: {file}. Connect that drive again, then press Try again.")
    host.packages(job, ["zstd", "rsync"])
    then = _read(file, "backup.json")
    root(["rm", "-rf", str(TMP)])
    TMP.mkdir(parents=True)
    TMP.chmod(0o700)
    name = "files" + then["stacks"]
    code, out = root(["tar", "-x", "--zstd", "-f", file, "-C", str(TMP), f"--strip-components={name.count('/')}", name], timeout=3600)
    if code:
        raise Failed("Reading the backup went wrong: " + out.strip()[-200:])
    root(["chown", "-R", f"{os.getuid()}:{os.getgid()}", str(TMP)])
    n = 0
    for i in p.install:
        old, new = TMP / Path(then["stacks"]).name / i, C.STACKS / i
        if old.is_dir() and not (new / ".env").exists():
            new.parent.mkdir(parents=True, exist_ok=True)
            root(["cp", "-a", "-T", str(old), str(new)])
            (new / ".on").unlink(missing_ok=True)            # it doesn't run here yet
            n += 1
    root(["rm", "-rf", str(TMP)])
    # where everything goes here, in the shape the backup itself uses
    man = handoff.manifest(job)
    dirs = {k: v["path"] for k, v in man["folders"].items()}
    C.write_private(CFG, json.dumps({"out": dirs.get("backups", str(Path(file).parent.parent)), "uid": os.getuid(), "gid": os.getgid(), "stacks": str(C.STACKS), "folders": dirs,
                                     "apps": [{"id": a["id"], **a["backup"]} for a in man["apps"] if a["backup"] and a["installed_by_wizard"]]}))
    job.say("looking for copies of your own files")
    _tool(job, "--stage", "files", "--file", file)
    job.say(f"the settings of {n} apps are back; their data comes with each app")


def _tool(job, *a) -> int:
    code, out = root(["env", f"BACKUP_CONFIG={CFG}", "python3", str(TOOL), *a], timeout=48 * 3600, on_line=job.detail)
    if code not in (0, 3):
        raise Failed(out.strip().splitlines()[-1].removeprefix("It didn't work: ") if out.strip() else "the backup couldn't be read")
    return code


def bring(job, mid: str, stage: str = "bring") -> str:
    """'' when this app has nothing in the backup, 'kept' when its data was still on the drive, else 'back'."""
    b = job.cat.modules[mid].get("backup") or {}
    if not (b.get("paths") or b.get("postgres")) or not any(a["id"] == mid for a in _read(job.plan.a["from_backup"]["file"], "backup.json").get("apps", [])):
        return ""
    if stage == "bring":
        job.say("bringing its data back")
        for k in job.cat.modules[mid].get("dirs") or []:                # the list of them is in the backup, the files themselves aren't
            d = job.plan.dir(k)
            if k in ("photos", "documents") and not root(["find", d, "-type", "f", "-print", "-quit"])[1].startswith("/"):
                job.notes.setdefault(mid, []).insert(0, f"Your {k} are listed again, but the files themselves weren't in the backup, so they don't open yet. "
                                                        f"Copy the old {k} folder (from the old drive, or your own copy) into {d}, and they're there again.")
    return "kept" if _tool(job, mid, "--stage", stage, "--file", job.plan.a["from_backup"]["file"]) == 3 else "back"
