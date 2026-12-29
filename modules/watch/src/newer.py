"""Is there a newer version of the wizard itself? Only looks and tells; installing starts with a tap, and is done by renew.py.

Once a day it asks GitHub for the newest release. That request holds nothing about you or this server; GitHub does see the address it comes from, like
every site you visit. Without an address in the settings nothing is asked at all.
"""
from __future__ import annotations

import json
import re
import time
import urllib.error
import urllib.request
from pathlib import Path

W = None
STATUS = Path("/var/lib/homelab/wizard.json")
NOW = Path("/run/homelab-wizard.json")                    # only there when the system drive is full
_run = {"at": 0.0, "on": False}


def start(watch):
    global W
    W = watch


def cfg() -> dict:
    return W.CFG.get("wizard") or {}


def parts(v: str) -> tuple:
    m = re.fullmatch(r"v?(\d{1,4})\.(\d{1,4})(?:\.(\d{1,4}))?", (v or "").strip())
    return tuple(int(x or 0) for x in m.groups()) if m else ()


def status() -> dict:
    return W.load(NOW, None) or W.load(STATUS, {})


def busy() -> bool:
    """Is it really being updated or put back now? The status alone can be a leftover of a power cut."""
    if not status().get("busy"):
        return False
    if time.time() - _run["at"] > 3:
        code, out = W.run(["systemctl", "list-units", "--plain", "--no-legend", "--state=activating,deactivating", "homelab-wizard@*", "homelab-goback*"], 15)
        _run.update(at=time.time(), on=bool(out.strip()) if code == 0 else True)
    return _run["on"]


def look() -> bool:
    c, s = cfg(), W.STATE.setdefault("wizard", {})
    if not c.get("repo") or not c.get("key") or not c.get("check"):
        s.clear()
        return False
    try:
        req = urllib.request.Request(f"{c['api']}/repos/{c['repo']}/releases/latest", headers={"Accept": "application/vnd.github+json", "User-Agent": "homelab-wizard"})
        with urllib.request.urlopen(req, timeout=20) as r:
            d = json.loads(r.read(1_000_000))
        v = str(d.get("tag_name") or "")
        s.pop("error", None)
        s["looked"] = time.time()
        if parts(v) > parts(c["version"]) and not d.get("draft") and not d.get("prerelease"):
            s.update(version=v.removeprefix("v"), notes=str(d.get("body") or "")[:8000])
        else:
            s.pop("version", None)
    except urllib.error.HTTPError as e:
        if e.code == 404:                                    # nothing published yet
            s["looked"] = time.time()
            s.pop("version", None)
        else:
            s["error"] = f"GitHub answered {e.code}"
    except (OSError, ValueError, AttributeError) as e:
        s["error"] = str(e)[:120]
    return bool(s.get("version"))


def daily():
    if look() and W.STATE["wizard"].get("told") != W.STATE["wizard"]["version"]:
        W.STATE["wizard"]["told"] = W.STATE["wizard"]["version"]
        W.tell(f"⬆️ There is a newer version of the wizard: {W.esc(W.STATE['wizard']['version'])}. Install it from the dashboard when it suits you. It makes a backup first, and there's a way back.", kind="updates")
    if status().get("back"):
        W.run(["systemctl", "--no-ask-password", "start", "--no-block", "homelab-wizard@tidy.service"], 20)


def news():
    """Tells once how it ended. This program itself was replaced in the meantime, so it reads that from the updater's own notes."""
    s = status()
    if s.get("text") and not s.get("busy") and s.get("at", 0) > W.STATE.get("wizard_told", 0):
        W.STATE["wizard_told"] = s["at"]
        W.STATE["log"] = [*W.STATE["log"], {"at": s["at"], "text": s["text"]}][-200:]
        if time.time() - s["at"] < 2 * 86400:                # after going back, this program's own memory is old too
            W.tell({"ok": "✅ ", "back": "↩️ "}.get(s.get("result"), "⚠️ ") + W.esc(s["text"]), kind="updates")


def begin(version: str) -> tuple[bool, str]:
    s = W.STATE.get("wizard", {})
    if busy():
        return False, "It's busy already."
    if status().get("phase"):
        return False, "An earlier update stopped halfway. Finish that one first: press Go back, or restart the server."
    if not s.get("version") or version != s["version"]:
        return False, "That version isn't there any more. Press Check now."
    return _go(f"homelab-wizard@{version}.service", "It starts now. First the backup, then the new version. Your apps are off meanwhile. This page goes away for a moment and comes back.")


def back() -> tuple[bool, str]:
    if busy():
        return False, "It's busy already."
    if not status().get("back"):
        return False, "There is nothing to go back to."
    return _go("homelab-goback.service", "It starts now. Your apps are off for a while, and this page goes away for a moment and comes back.")


def _go(unit: str, text: str) -> tuple[bool, str]:
    _run["at"] = 0
    W.run(["systemctl", "--no-ask-password", "reset-failed", unit], 20)
    code, out = W.run(["systemctl", "--no-ask-password", "start", "--no-block", unit], 20)
    return code == 0, text if code == 0 else "It didn't start: " + out.strip()[-200:]


def public() -> dict | None:
    c, w, s = cfg(), W.STATE.get("wizard", {}), status()
    if not c.get("version"):
        return None
    b, back = busy(), s.get("back") if isinstance(s.get("back"), dict) else None
    return {"on": bool(c.get("repo") and c.get("key")), "version": c["version"], "new": w.get("version"), "notes": bool(w.get("notes")), "looked": w.get("looked"), "error": w.get("error"),
            "busy": b, "stage": (s.get("stage") or "Starting") if b else "", "detail": s.get("detail", "") if b else "", "back": back, "halfway": not b and bool(s.get("phase")),
            "result": s.get("result"), "text": s.get("text"), "at": s.get("at")}
