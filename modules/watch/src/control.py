"""Everything the wizard set up, changeable from the dashboard: the wizard's own setup page shown inside it, apps off and on, and the computer's own programs."""
from __future__ import annotations

import http.client
import json
import os
import re
import threading
import time
from pathlib import Path

import newer
import updates

W = None
PROGRAMS = Path("/var/lib/homelab/programs.json")
SAID = Path("/var/lib/homelab/setup.json")
_job = {"at": 0.0, "on": False}
_prog = {"at": 0.0, "on": ""}


def start(watch):
    global W
    W = watch


# ── the wizard's setup page ─────────────────────────────────────────────────
def page() -> dict | None:
    """Where it is, when it's open."""
    d = W.load(Path(W.CFG["manifest"]).with_name("open.json"), None)
    try:
        os.kill(int(d["pid"]), 0)
        return d
    except (TypeError, KeyError, ValueError, OSError):
        return None


def working() -> bool:
    """Is it installing or changing something right now?"""
    if time.time() - _job["at"] > 3:
        on, d = False, page()
        if d:
            try:
                c = http.client.HTTPConnection("127.0.0.1", d["port"], timeout=5)
                c.request("GET", "/api/progress", headers={"Host": "localhost", "Cookie": f"wiz={d['code']}", "X-Quiet": "1"})
                on = json.loads(c.getresponse().read()).get("state") == "running"
                c.close()
            except (OSError, ValueError, http.client.HTTPException):
                on = _job["on"]
        _job.update(at=time.time(), on=on)
    return _job["on"]


def open_page() -> tuple[bool, str]:
    if page():
        return True, "open"
    if newer.busy():
        return False, "The wizard is being updated. Wait until that's done."
    W.run(["systemctl", "--no-ask-password", "reset-failed", "homelab-setup.service"], 20)
    since = time.time()
    code, out = W.run(["systemctl", "--no-ask-password", "start", "homelab-setup.service"], 60)
    if code:
        return False, "The wizard didn't open: " + out.strip()[-200:]
    while time.time() - since < 60:
        if page():
            return True, "open"
        s = W.load(SAID, {})
        if s.get("at", 0) > since:
            return False, "The wizard didn't open: " + str(s.get("text") or "no reason given")[:250]
        time.sleep(.5)
    return False, "The wizard takes too long to open. The computer is probably very busy. Try again in a minute."


def forward(h, method: str):
    """Passes the setup page on. It only listens on this computer and wants its own code; whoever gets here has logged in with the password."""
    d, path = page(), h.path[len("/setup"):] or "/"
    if not d:
        return h.send(404, {"error": "The wizard is closed. Go back to the dashboard and open it again."}) if "/api/" in path else h.send(303, b"", "text/plain", {"Location": "/"})
    head, body = {"Host": "localhost", "Cookie": f"wiz={d['code']}"}, None
    if method == "POST":
        n = int(h.headers.get("Content-Length") or 0)
        if h.headers.get("X-Wizard") != "1" or not 0 <= n <= 2_000_000:
            return h.send(403, {"error": "no"})
        body = h.rfile.read(n)
        head |= {"X-Wizard": "1", "Content-Type": "application/json"}
        if path.startswith("/api/install") and updates.NOW:
            return h.send(400, {"error": f"{updates.NOW.get('title', 'An app')} is being updated right now. Press Install again when that's done."})
        if path.startswith("/api/install"):
            _job.update(at=time.time() + 5, on=True)
    c = http.client.HTTPConnection("127.0.0.1", d["port"], timeout=150)
    try:
        c.request(method, path, body, head)
        r = c.getresponse()
        data = r.read()
        h.send(r.status, data, r.getheader("Content-Type") or "text/plain")
    except (OSError, http.client.HTTPException):
        h.send(502, {"error": "The wizard doesn't answer. Try again in a moment."})
    finally:
        c.close()


# ── apps off and on ─────────────────────────────────────────────────────────
def off(a: dict) -> tuple[bool, str]:
    """Stays off, also after a restart of the server. Nothing of it is removed."""
    needed = [x["title"] for x in W.manifest()["apps"] if x.get("net_of") == a["id"] and x["id"] not in W.STATE.get("off", {})]
    W.STATE.setdefault("off", {})[a["id"]] = time.time()                # first, or the watch reports it as broken
    W.save()
    code, out = W.run(["docker", "compose", "stop"], 300, cwd=a["stack"])
    if code:
        W.STATE["off"].pop(a["id"], None)
        return False, f"That didn't work: {out.strip()[-250:]}"
    return True, f"{a['title']} is off, and stays off until you switch it on. Everything in it is kept." + (f" {' and '.join(needed)} can't reach the internet without it." if needed else "")


def on(a: dict) -> tuple[bool, str]:
    code, out = W.run(["docker", "compose", "up", "-d", "--no-recreate"], 600, cwd=a["stack"])
    if code:
        return False, f"That didn't work: {out.strip()[-250:]}"
    W.STATE.get("off", {}).pop(a["id"], None)
    W.save()
    updates.followers(a["id"])
    return True, f"{a['title']} is on. It needs a moment to start."


# ── the computer's own programs ─────────────────────────────────────────────
def programs_busy() -> str:
    if time.time() - _prog["at"] > 3:
        code, out = W.run(["systemctl", "list-units", "--plain", "--no-legend", "--state=activating", "homelab-programs@*"], 15)
        m = re.search(r"homelab-programs@(\w+)", out) if code == 0 else None
        _prog.update(at=time.time(), on=m[1] if m else "")
    return _prog["on"]


def programs() -> dict | None:
    if not W.manifest().get("programs"):
        return None
    s = W.load(PROGRAMS, {})
    return {"items": s.get("items") or [], "looked": s.get("looked"), "error": s.get("error") or "", "result": s.get("result"), "busy": programs_busy()}


def program(what: str, wait: bool = False) -> tuple[bool, str]:
    """what: look, docker, tailscale, nvidia or system"""
    known = {x["id"]: x["title"] for x in W.load(PROGRAMS, {}).get("items") or []}
    if what != "look" and what not in known:
        return False, "I don't know that one."
    if programs_busy() or updates.NOW or working() or newer.busy():
        return False, "Something else is being updated or changed. Try again when that's done."
    if what in ("docker", "system"):
        W.STATE["quiet_until"] = time.time() + 900                       # every app is away for a moment; that's not news
    unit = f"homelab-programs@{what}.service"
    W.run(["systemctl", "--no-ask-password", "reset-failed", unit], 20)
    code, out = W.run(["systemctl", "--no-ask-password", "start", *([] if wait else ["--no-block"]), unit], 3600 if wait else 20)
    _prog.update(at=time.time(), on=what if code == 0 and not wait else "")
    return code == 0, ("Looking for newer versions. The list fills itself." if what == "look" else f"Updating {known[what]}. You can follow it here.") if code == 0 else "It didn't start: " + out.strip()[-200:]


def tell_result():
    """Says once how an update of the computer's programs ended. Every minute."""
    r = W.load(PROGRAMS, {}).get("result") or {}
    if r.get("at", 0) > W.STATE.get("programs_told", 0):
        first = "programs_told" not in W.STATE
        W.STATE["programs_told"] = r["at"]
        if not first or time.time() - r["at"] < 3600:
            W.STATE["log"] = [*W.STATE["log"], {"at": r["at"], "text": r["text"]}][-200:]
            W.tell(("✅ " if r.get("ok") else "⚠️ ") + W.esc(r["text"]), kind="updates")


def act(action: str, target: str, a: dict | None) -> tuple[bool, str] | None:
    if action == "setup":
        return open_page()
    if action == "program":
        return program(target)
    if action in ("off", "on") and a and a["containers"] and a["stack"]:
        if updates.busy(a["id"]) or working():
            return False, "This app is being updated or changed right now. Try again when that's done."
        return off(a) if action == "off" else on(a)
    return None
