"""The dashboard: one page with everything, for the browser and as an app on the phone's home screen.

Logging in: with the password chosen in the wizard (only a scrambled form is stored). Over Tailscale the owner's own devices may
look without a password; anything that changes something always asks for it.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import secrets
import threading
import time
import traceback
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import psutil

import bots
import control
import models
import newer
import updates

try:
    import extra                                   # an add-on's own part of the page; the wizard puts it here when there is one
except ModuleNotFoundError:
    extra = None

W = None
WEB = Path(__file__).resolve().parent / "web"
LOGIN = Path(__file__).resolve().parent / "login.json"
TYPES = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8", ".css": "text/css; charset=utf-8", ".svg": "image/svg+xml",
         ".webmanifest": "application/manifest+json"}
_wrong: dict[str, list[float]] = {}
_owner = ""


def password_ok(pw: str, who: str = "") -> tuple[bool, str]:
    """Counts wrong ones per device, so one that guesses can't lock everybody out."""
    now = time.time()
    for k in list(_wrong):
        _wrong[k] = [t for t in _wrong[k] if now - t < 900]
        if not _wrong[k]:
            del _wrong[k]
    if len(_wrong.get(who, [])) >= 8 or sum(map(len, _wrong.values())) >= 200:
        return False, "Too many wrong passwords. Try again in 15 minutes."
    try:
        d = json.loads(LOGIN.read_text())
        h = hashlib.scrypt((pw or "").encode(), salt=bytes.fromhex(d["salt"]), n=2 ** 14, r=8, p=1, dklen=32).hex()
    except (OSError, ValueError, KeyError):
        return False, "No password is set. Run the wizard again."
    if hmac.compare_digest(h, d["hash"]):
        return True, ""
    _wrong.setdefault(who, []).append(now)
    return False, "That's not the password."


def _sha(t: str) -> str:
    return hashlib.sha256(t.encode()).hexdigest()


def new_session() -> str:
    t = secrets.token_urlsafe(32)
    with W.LOCK:
        ss = {k: v for k, v in W.STATE.get("sessions", {}).items() if v > time.time()}
        ss[_sha(t)] = time.time() + 30 * 86400
        W.STATE["sessions"] = dict(sorted(ss.items(), key=lambda x: x[1])[-20:])
    W.save()
    return t


def tail_owner() -> str:
    global _owner
    if not _owner and W.manifest().get("tailscale"):
        try:
            d = json.loads(W.run(["tailscale", "status", "--json"], 15)[1])
            _owner = d["User"][str(d["Self"]["UserID"])]["LoginName"]
        except (ValueError, KeyError):
            pass
    return _owner


_cache = {"at": 0.0, "data": None}
_lock = threading.Lock()


def live() -> dict:
    """The few numbers that move, cheap enough for every 3 seconds."""
    vm, sw = psutil.virtual_memory(), psutil.swap_memory()
    return {"cpu": psutil.cpu_percent(interval=None), "load": os.getloadavg()[0], "cores": psutil.cpu_count(), "ram": vm.total - vm.available, "ram_total": vm.total,
            "swap": sw.used, "swap_total": sw.total, "temps": W.temps(), "gpu": W.gpu(), "up": time.time() - psutil.boot_time(), "progress": updates.progress(), "getting": models.coming()}


def folks():
    """Where the page gets its people from: the wishlist, or an add-on's own bot."""
    return next((x for x in (W.wishes, extra) if x and hasattr(x, "people")), None)


def moving() -> dict:
    """What has to be right the moment something is pressed."""
    f = folks()
    return {"live": live(), "updates": updates.public(), "wizard": newer.public(), "bots": bots.public(), "people": f.people() if f else None,
            "models": models.public(), "programs": control.programs(), "news": W.news.public() if W.news else None, "setup": {"open": bool(control.page()), "busy": control.working()}}


def everything() -> dict:
    with _lock:
        if _cache["data"] and time.time() - _cache["at"] < 4:
            return {**_cache["data"], **moving()}
        m, cs = W.manifest(), W.containers()
        apps = []
        for a in m["apps"]:
            if a["id"] in ("watch", "backup"):
                continue
            apps.append({"id": a["id"], "title": a["title"], "tagline": a["tagline"], "category": a["category"], "url": a["url"], "state": W.app_state(a, cs),
                         "containers": [{"name": c, "status": ((cs or {}).get(c) or {}).get("status", "not there"), "state": W.part_state((cs or {}).get(c))} for c in a["containers"]]})
        here = {a["id"] for a in m["apps"]}
        mine = {c for a in m["apps"] for c in a["containers"]}
        day = time.time() - 86400
        data = {"at": time.time(), "host": m.get("host"), "apps": apps, "others": [{"name": n, "status": c["status"], "state": W.part_state(c)} for n, c in sorted((cs or {}).items()) if n not in mine and not n.startswith("homelab-voice")],
                "docker": cs is not None, "more": [x for x in m.get("catalog") or [] if x["id"] not in here], "settings": {x["id"]: x["settings"] for x in m.get("catalog") or [] if x["id"] in here},
                "folders": [{"id": k, **f} for k, f in m["folders"].items()], "drives": W.drives(), "tailscale": W.tailscale_up(), "alerts": list(W.STATE["alerts"].values()), "log": [x for x in W.STATE["log"] if x["at"] > day][-15:][::-1],
                "backup": W.backup() if any(a["id"] == "backup" for a in m["apps"]) else None, "stuck": W.stuck(), "drops": [x for x in W.drops() if x.get("kind") == "sorted"][-6:][::-1], "virus": W.STATE.get("virus"),
                "reboot": Path("/var/run/reboot-required").exists(), "extra": extra.data(W) if extra else None}
        _cache.update(at=time.time(), data=data)
        return {**data, **moving()}


def help_page(key: str) -> str:
    """How to look after one app, or the whole server, in plain words. Built from what the wizard knows, plus the app's own help.md."""
    m = W.manifest()
    if key == "server":
        text = (WEB.parent / "manual.md").read_text()
        for k, v in {"host": m.get("host") or "this server", "user": m.get("user") or "you", "work": m.get("work") or "~/homelab",
                     "drives": "\n".join(f"- **{d['name']}** is `{d['mount']}`" for d in m["drives"])}.items():
            text = text.replace("{" + k + "}", str(v))
        return text
    a = next((x for x in m["apps"] if x["id"] == key), None)
    if not a:
        return "Unknown app."
    L = [f"# {a['title']}", a["tagline"] + ".", ""]
    if a["url"]:
        L += [f"Open: {a['url']}", ""]
    tips = [x for x in (a["help"] or "").splitlines() if x.strip()]
    if tips:
        L += ["## Good to know", *tips, ""]
    if a["containers"]:
        c = a["containers"][0]
        L += ["## Is it running?", "```", "docker ps -a --filter name=" + " --filter name=".join(a["containers"]), "```", "**Up** is good, **healthy** even better.", "",
              "## What does it say?", "The Log button shows it, or:", "```", f"docker logs --tail 50 {c}", "```", "",
              "## Start it again", "The Restart button does it, or:", "```", f"cd {a['stack']}", "docker compose up -d", "```", ""]
    L += ["## Where are its files?"] + [f"- {(m['folders'].get(k) or {}).get('label', k)}: `{p}`" for k, p in a["folders"].items()]
    L += [f"- Settings and databases: `{m.get('appdata')}`"] + ([f"- What starts it: `{a['stack']}`"] if a["stack"] else [])
    return "\n".join(L + ["", f"Official page: {a['site']}"] if a.get("site") else L)


def _docker(verb: str):
    W.STATE["quiet_until"] = time.time() + 300              # everything is away for a moment; that's not news
    code, out = W.run(["systemctl", "--no-ask-password", verb, *(["docker.socket"] if verb == "start" else []), "docker.service"], 300)
    W.tell(f"✅ Docker: {verb} is done. The apps need a minute." if code == 0 else f"❌ Docker didn't {verb}: " + W.esc(out.strip()[-300:]))


def act(action: str, target: str, data=None) -> tuple[bool, str]:
    m = W.manifest()
    a = next((x for x in m["apps"] if x["id"] == target), None)
    _cache["at"] = 0
    if newer.busy():
        return False, "The wizard is being updated. Wait until that's done."
    if action == "wizard-update":
        return (False, "An app is being updated. Try again when that's done.") if updates.NOW or updates.LOOK["now"] else newer.begin(target)
    if action == "wizard-back":
        return (False, "An app is being updated. Try again when that's done.") if updates.NOW or updates.LOOK["now"] else newer.back()
    if action.startswith("bot-"):
        return bots.act(action, target, data)
    if action == "auto":
        return updates.switch(a["id"] if a else "", bool((data or {}).get("on"))) if a or not target else (False, "Unknown app.")
    if r := models.act(action, target) or (W.news.act(action, target, data) if W.news else None) or control.act(action, target, a):
        return r
    if action == "person":
        f = folks()
        return f.person(target, data if isinstance(data, dict) else {}) if f else (False, "There's no bot other people can use.")
    if extra and (r := extra.act(action, target, W)):
        return r
    if action == "restart" and a and a["containers"]:
        W.STATE.get("off", {}).pop(a["id"], None)
        code, out = W.run(["docker", "compose", "up", "-d", "--no-recreate"], 300, cwd=a["stack"])       # only what's missing; never another version
        if code == 0:
            code, out = W.run(["docker", "compose", "restart"], 300, cwd=a["stack"])
        return code == 0, f"{a['title']} is restarted." if code == 0 else f"That didn't work: {out.strip()[-250:]}"
    if action == "restart-part" and target in (W.containers() or {}):
        code, out = W.run(["docker", "restart", target], 180)
        return code == 0, f"{target} is restarted." if code == 0 else f"That didn't work: {out.strip()[-250:]}"
    if action == "update" and a:
        if updates.NOW:
            return False, "Another update is running."
        updates.background(a["id"])
        return True, f"Updating {a['title']}. You can follow it here."
    if action == "check":
        return updates.check_now()
    if action == "docker" and target in ("start", "restart"):
        threading.Thread(target=_docker, args=(target,), daemon=True).start()
        return True, f"Docker: {target} is on its way. The apps are back in a minute or two."
    if action == "backup" and any(x["id"] == "backup" for x in m["apps"]):
        code, out = W.run(["systemctl", "--no-ask-password", "start", "--no-block", "homelab-backup.service"], 20)
        return code == 0, "The backup is running. It takes a few minutes." if code == 0 else out.strip()[-250:]
    if action == "reboot":
        W.STATE["planned"] = True
        W.save()

        def go():
            time.sleep(2)
            code, out = W.run(["systemctl", "--no-ask-password", "reboot"], 30)
            if code:
                W.STATE.pop("planned", None)
                W.tell("❌ The server didn't want to restart: " + W.esc(out[-200:]))
        threading.Thread(target=go, daemon=True).start()
        return True, "The server restarts now. It's back in 3 to 5 minutes."
    return False, "I don't know that one."


class Handler(BaseHTTPRequestHandler):
    server_version, sys_version, protocol_version = "homelab", "", "HTTP/1.1"
    timeout = 30

    def log_message(self, *a):
        pass

    def send(self, code: int, body, ctype="application/json", extra=None):
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(code)
        for k, v in {"Content-Type": ctype, "Content-Length": str(len(data)), "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff",
                     "Referrer-Policy": "no-referrer", "Content-Security-Policy": "default-src 'self'; img-src 'self' data:; frame-ancestors 'none'; base-uri 'none'",
                     **(extra or {})}.items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def sound(self, f: Path):
        """In pieces when it's asked for: an iPhone doesn't play it otherwise."""
        if not f.is_file():
            return self.send(404, {"error": "There's no voice message yet."})
        data = f.read_bytes()
        m = re.fullmatch(r"bytes=(\d+)-(\d*)", self.headers.get("Range") or "")
        if not m:
            return self.send(200, data, "audio/ogg", {"Accept-Ranges": "bytes"})
        a, b = int(m[1]), min(int(m[2] or len(data)), len(data) - 1)
        if a > b:
            return self.send(416, b"", "audio/ogg", {"Content-Range": f"bytes */{len(data)}"})
        return self.send(206, data[a:b + 1], "audio/ogg", {"Accept-Ranges": "bytes", "Content-Range": f"bytes {a}-{b}/{len(data)}"})

    def who(self) -> str:
        """'full' = logged in, 'look' = the owner's own device over Tailscale, '' = nobody"""
        m = re.search(r"(?:^|;\s*)home=([^;]+)", self.headers.get("Cookie") or "")
        until = W.STATE.get("sessions", {}).get(_sha(m.group(1)), 0) if m else 0
        # 30 days, and only as long as the password is the one it was made with
        if until > time.time() and until - 30 * 86400 >= LOGIN.stat().st_mtime - 2:
            return "full"
        # tailscale serve adds this name itself and always comes from this computer; from anywhere else it could be made up
        name = self.headers.get("Tailscale-User-Login")
        if name and self.client_address[0] == "127.0.0.1" and name == tail_owner():
            return "look"
        return ""

    def do_GET(self):
        path, _, q = self.path.partition("?")
        try:
            if path == "/api/hello":
                return self.send(200, {"ok": True, "who": self.who(), "host": W.manifest().get("host")})
            if path == "/setup" or path.startswith("/setup/"):              # it can change everything, so only with the password
                if self.who() != "full":
                    return self.send(401, {"error": "Log in on the dashboard first."}) if "/api/" in path else self.send(303, b"", "text/plain", {"Location": "/"})
                return control.forward(self, "GET") if path != "/setup" else self.send(303, b"", "text/plain", {"Location": "/setup/"})
            if path.startswith("/api/"):
                if not self.who():
                    return self.send(401, {"error": "login"})
                if path == "/api/all":
                    return self.send(200, everything())
                if path == "/api/live":
                    return self.send(200, live())
                ask = urllib.parse.parse_qs(q)
                if path == "/api/help":
                    return self.send(200, {"text": help_page(ask.get("a", [""])[0])})
                if path == "/api/news":
                    return self.send(200, {"text": (W.STATE.get("news") or {}).get("text") or "There's no news yet."})
                if path == "/api/voice" and W.news:
                    return self.sound(W.news.SAMPLE if ask.get("a") == ["sample"] else W.news.SOUND)
                if path == "/api/notes" and ask.get("a") == ["wizard"]:
                    return self.send(200, {"text": W.STATE.get("wizard", {}).get("notes") or "Nothing was written about it."})
                if path == "/api/notes":
                    return self.send(200, {"text": updates.notes(ask.get("a", [""])[0])})
                if path == "/api/logs":
                    c = ask.get("c", [""])[0]
                    if c not in (W.containers() or {}):
                        return self.send(404, {"text": "Unknown app."})
                    out = re.sub(r"\x1b\[[0-9;]*m", "", W.run(["docker", "logs", "--tail", "200", c], 30)[1])
                    return self.send(200, {"text": out[-40000:] or "(nothing yet)"})
                return self.send(404, {"error": "?"})
            f = (WEB / ("index.html" if path == "/" else path.lstrip("/"))).resolve()
            if path == "/extra.js" and not f.is_file():
                return self.send(200, b"", TYPES[".js"])
            if f.parent != WEB or f.suffix not in TYPES or not f.is_file():
                return self.send(404, b"not found", "text/plain")
            self.send(200, f.read_bytes(), TYPES[f.suffix])
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception:
            traceback.print_exc()
            self.send(500, {"error": "Something went wrong. Details are in: journalctl -u homelab-watch"})

    def do_POST(self):
        try:
            if self.path.startswith("/setup/"):
                return control.forward(self, "POST") if self.who() == "full" else self.send(401, {"error": "Log in on the dashboard first."})
            n = int(self.headers.get("Content-Length") or 0)
            if not 0 <= n <= 40_000 or self.headers.get("X-Home") != "1":
                return self.send(403, {"error": "no"})
            b = json.loads(self.rfile.read(n) or b"{}")
            if self.path == "/api/login":
                who = self.client_address[0]
                if who in ("127.0.0.1", "::1"):              # through Tailscale: it says who's behind it
                    who = (self.headers.get("X-Forwarded-For") or who).split(",")[0].strip()[:60]
                ok, why = password_ok(str(b.get("password", "")), who)
                if not ok:
                    return self.send(200, {"ok": False, "text": why})
                https = "; Secure" if self.headers.get("X-Forwarded-Proto") == "https" else ""
                return self.send(200, {"ok": True}, extra={"Set-Cookie": f"home={new_session()}; HttpOnly; SameSite=Strict; Path=/; Max-Age=2592000{https}"})
            if self.path == "/api/act":
                if self.who() != "full":
                    return self.send(401, {"error": "login"})
                ok, text = act(str(b.get("action", "")), str(b.get("target", "")), b.get("data"))
                return self.send(200, {"ok": ok, "text": text})
            self.send(404, {"error": "?"})
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception:
            traceback.print_exc()
            self.send(500, {"error": "Something went wrong."})


def start(watch):
    global W
    W = watch
    psutil.cpu_percent(interval=None)

    def serve():
        for _ in range(30):
            try:
                srv = ThreadingHTTPServer((os.environ.get("DASH_BIND") or W.CFG["bind"], W.CFG["port"]), Handler)
                srv.daemon_threads = True
                return srv.serve_forever()
            except OSError:
                time.sleep(2)
        print("dashboard: its port is taken")
    threading.Thread(target=serve, daemon=True).start()
