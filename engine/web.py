"""The setup page. Runs only on this computer (127.0.0.1) and only opens with the one-time code from the terminal."""
from __future__ import annotations

import hmac
import json
import os
import re
import secrets as pysecrets
import threading
import time
import traceback
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from . import common as C
from . import comeback, find, host
from . import system as S
from .install import Job
from .modules import CATEGORIES, Catalog
from .plan import Plan, start_answers
from .runner import Failed, sudo_ok

UI = Path(__file__).parent / "ui"
TYPES = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8", ".css": "text/css; charset=utf-8",
         ".svg": "image/svg+xml"}


def telegram_check(token: str) -> dict:
    """Asks Telegram whether a bot token is real, and what the bot is called."""
    if not re.fullmatch(r"\d{5,}:[A-Za-z0-9_-]{30,}", token or ""):
        return {"ok": False, "text": "That isn't a complete token. It looks like 123456789:AAE… and comes from @BotFather."}
    base = os.environ.get("WIZ_TELEGRAM", "https://api.telegram.org")
    try:
        with urllib.request.urlopen(f"{base}/bot{token}/getMe", timeout=15) as r:
            me = json.loads(r.read())["result"]
        return {"ok": True, "text": f"It works: @{me.get('username')}", "username": me.get("username"), "name": me.get("first_name")}
    except urllib.error.HTTPError:
        return {"ok": False, "text": "Telegram doesn't know this token. Copy it again from @BotFather."}
    except (OSError, ValueError, KeyError):
        return {"ok": False, "text": "Couldn't reach Telegram to check it. You can go on; it's checked again later."}


def _tg(token: str, method: str, timeout: float = 15, **kw):
    base = os.environ.get("WIZ_TELEGRAM", "https://api.telegram.org")
    req = urllib.request.Request(f"{base}/bot{token}/{method}", data=json.dumps(kw).encode(), headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read())["result"]


def telegram_owner(token: str, code: str = "") -> dict:
    """Finds out who the owner is without them looking up a number: they open their new bot with a one-time code, and the
    message that comes in with that code says who sent it. Without a code: gives the link. With one: looks if it came in."""
    if not re.fullmatch(r"\d{5,}:[A-Za-z0-9_-]{30,}", token or ""):
        raise Failed("Fill in the bot token first.")
    try:
        if not code:
            code = "me" + pysecrets.token_hex(8)
            return {"code": code, "link": f"https://t.me/{_tg(token, 'getMe')['username']}?start={code}"}
        for u in _tg(token, "getUpdates", timeout=20, offset=-20, allowed_updates=["message"]):
            m = u.get("message") or {}
            if code in (m.get("text") or ""):
                return {"id": str(m["from"]["id"]), "name": m["from"].get("first_name", "")}
        return {}
    except urllib.error.HTTPError as e:
        if e.code == 409:
            raise Failed("This bot is already used by another program. Every program needs its own bot.")
        raise Failed("Telegram doesn't know this token. Copy it again from @BotFather.")
    except (OSError, ValueError, KeyError):
        raise Failed("Couldn't reach Telegram. Try again in a moment.")


def telegram_name(token: str, name: str):
    base = os.environ.get("WIZ_TELEGRAM", "https://api.telegram.org")
    req = urllib.request.Request(f"{base}/bot{token}/setMyName", data=json.dumps({"name": name[:64]}).encode(),
                                 headers={"Content-Type": "application/json"})
    try:
        urllib.request.urlopen(req, timeout=15).read()
        return True
    except OSError:
        return False


class Session:
    """Everything the page works on: the answers so far, the typed secrets, and the running job."""

    def __init__(self, cat: Catalog):
        self.cat = cat
        self.dash = False                             # opened from the dashboard: nobody sits at a terminal
        self.seen = time.time()
        self.secrets = C.read_json(C.SECRETS, {})
        self.job: Job | None = None
        self.look = S.look()
        self.answers = start_answers(cat, self.look, C.read_json(C.ANSWERS, None))
        self.lock = threading.Lock()
        for v in self.secrets.values():
            C.remember_secret(v)
        for w in cat.ways.values():
            if self.job is None and hasattr(w, "resume"):
                self.job = w.resume(self.look)
                if self.job:
                    self.job.way = next(k for k, x in cat.ways.items() if x is w)

    def info(self) -> dict:
        saved = {k: True for k, v in self.secrets.items() if v}
        for i in self.cat.modules:                    # passwords from an earlier run count as filled in
            from .plan import read_env
            for k, v in read_env(C.STACKS / i / ".env").items():
                if v:
                    saved[f"{i}.{k}"] = True
        if self.job and self.job.way and self.job.state != "running":
            self.look["drives"] = S.drives()          # it may have connected some
        ways = [{"id": k, "title": w.TITLE, "text": w.TEXT, "button": w.BUTTON, "fields": w.fields(self.look)} for k, w in self.cat.ways.items()]
        for w in ways:                                # stopped halfway: the answers of last time, to change one
            if self.job and self.job.way == w["id"]:
                for f in w["fields"]:
                    f["default"] = self.job.v.get(f["key"], f["default"])
        return {"dash": self.dash, "version": C.VERSION, "pack": self.cat.pack, "categories": CATEGORIES, "folders": self.cat.folders,
                "modules": [m.public() for m in self.cat.modules.values()], "defaults": self.cat.defaults,
                "answers": self.answers, "saved": saved, "again": self.been_here(), "look": self.look, "sudo": sudo_ok(), "work": str(C.WORK),
                "job": self.job.public() if self.job else None,
                "ways": ways, "can_come_back": not self.cat.ways and not self.been_here()}

    def from_backup(self, file: str) -> dict:
        """Everything filled in the way it was on an earlier server. Without a file name it only looks for one."""
        if not file:
            return {"found": comeback.look_for(self.look)}
        a = comeback.answers(file, self.look)
        with self.lock:
            self.answers = a
            C.write_private(C.ANSWERS, json.dumps(a, indent=1, ensure_ascii=False))
        return {"ok": True, "made": a["from_backup"]["made"]}

    def been_here(self) -> bool:
        """Has this wizard installed apps here before? Then the login exists already."""
        return bool(C.read_json(C.STATE_DIR / "manifest.json", {}).get("apps"))

    def save(self, answers: dict, typed: dict):
        """Answers and passwords are kept apart; the passwords' file disappears when everything is installed."""
        with self.lock:
            self.answers = answers
            done = isinstance(self.job, Job) and self.job.state == "done"
            if done:                                          # it's all back: from now on this is a server of its own
                self.answers.pop("from_backup", None)
            for k, v in (typed or {}).items():
                if v == "" or v is None:
                    self.secrets.pop(k, None)
                else:
                    self.secrets[k] = str(v)
                    C.remember_secret(str(v))
            C.write_private(C.ANSWERS, json.dumps(self.answers, indent=1, ensure_ascii=False))
            if not done or typed:                             # when everything runs, looking around on the page doesn't bring the passwords' file back
                C.write_private(C.SECRETS, json.dumps(self.secrets))

    def _moved(self, p: Plan):
        """Apps whose usual port was taken get another one, and keep it."""
        for i, ports in p.moved.items():
            self.answers["apps"].setdefault(i, {"mode": "install"}).setdefault("ports", {}).update(ports)

    def plan(self) -> Plan:
        return Plan(self.cat, json.loads(json.dumps(self.answers)), self.secrets)

    def summary(self) -> dict:
        p = self.plan()
        errs = p.errors()
        folders = [{"key": k, "label": self.cat.folders[k]["label"], "path": p.dir(k)} for k in p.used_dirs()]
        folders.append({"key": "appdata", "label": self.cat.folders["appdata"]["label"], "path": p.appdata})
        for f in folders:
            try:
                f["free"] = S.free_bytes(f["path"])
                f["drive"] = S.mount_of(f["path"])
            except OSError:
                f["free"], f["drive"] = None, ""
        steps = [] if errs else [{"title": s["title"], "app": s["app"]} for s in Job(self.cat, json.loads(json.dumps(self.answers)), self.secrets).steps]
        warns = p.warnings(self.look["ram_mb"], S.listening(), S.containers())
        self._moved(p)
        return {"errors": errs, "warnings": warns, "folders": folders,
                "apps": [{"id": i, "blocked": i in p.blocked, "title": self.cat.modules[i].title, "mode": p.apps[i]["mode"], "gpu": p.gpu(i),
                          "extra": i not in (self.answers.get("apps") or {})} for i in p.ids], "steps": steps,
                "ram_mb": sum(self.cat.modules[i].get("ram_mb", 0) for i in p.install),
                "disk_gb": round(sum(self.cat.modules[i].get("disk_gb", 1) for i in p.install), 1)}

    def way(self, wid: str, values: dict) -> dict:
        """Another way to begin than picking apps."""
        with self.lock:
            if self.job and self.job.state == "running":
                return {"ok": True}
            w = self.cat.ways[wid]
            errs = w.check(values, self.look)
            if errs:
                return {"ok": False, "errors": errs}
            self.job = w.job(values, self.look)
            self.job.way = wid
            self.job.start()
            return {"ok": True}

    def again(self) -> dict:
        """Goes on with a job that stopped: only what isn't done yet."""
        for s in self.job.steps:
            if s["status"] in ("fail", "pause", "wait"):
                s["status"] = "wait"
        self.job.start()
        return {"ok": True}

    def install(self) -> dict:
        with self.lock:
            if self.job and self.job.state == "running":
                return {"ok": True}
            if self.job and not isinstance(self.job, Job) and self.job.state in ("failed", "paused"):
                return self.again()
            changed = isinstance(self.job, Job) and self.job.answers != self.answers
            errs = self.plan().errors()
            if errs:
                return {"ok": False, "errors": errs}
            p = self.plan()
            hard = [w[1:] for w in p.warnings(self.look["ram_mb"], S.listening(), S.containers()) if w.startswith("!")]
            if not self.job or changed:
                self._moved(p)
            if hard and (changed or not self.job):
                return {"ok": False, "errors": [{"app": "", "key": "", "text": w} for w in hard]}
            if self.job and self.job.state in ("failed", "paused") and not changed:
                self.job.plan.secrets = self.secrets
                return self.again()
            self.job = Job(self.cat, json.loads(json.dumps(self.answers)), dict(self.secrets))
            self.job.start()
            return {"ok": True}


def close_when_forgotten(session: Session, srv: ThreadingHTTPServer, minutes: float = 20):
    """Opened from the dashboard, it has administrator rights and nobody at a keyboard. So it closes by itself when nobody looks at it any more."""
    def loop():
        while True:
            time.sleep(min(10, minutes * 6))
            if session.job and session.job.state == "running":
                session.seen = time.time()
            elif time.time() - session.seen > minutes * 60:
                return srv.shutdown()
    threading.Thread(target=loop, daemon=True).start()


def make_server(session: Session, port: int = 8700, code: str | None = None) -> tuple[ThreadingHTTPServer, str]:
    code = code or pysecrets.token_urlsafe(18)

    class Handler(BaseHTTPRequestHandler):
        server_version, sys_version, protocol_version = "homelab", "", "HTTP/1.1"

        def log_message(self, *a):
            pass

        def _send(self, status: int, body: bytes, ctype: str, extra: dict | None = None):
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Content-Security-Policy", "default-src 'self'; img-src 'self' data:; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
            for k, v in (extra or {}).items():
                self.send_header(k, v)
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        def _json(self, data, status=200):
            self._send(status, json.dumps(data).encode(), "application/json")

        def _allowed(self) -> bool:
            # Only as "localhost", so another website can't talk to this page through the browser
            h = (self.headers.get("Host") or "").rsplit(":", 1)[0].strip("[]")
            if h not in ("localhost", "127.0.0.1", "::1"):
                self._send(403, b"Open this page as http://localhost", "text/plain")
                return False
            m = re.search(r"(?:^|;\s*)wiz=([^;]+)", self.headers.get("Cookie") or "")
            if m and hmac.compare_digest(m.group(1), code):
                if not self.headers.get("X-Quiet"):           # the dashboard asking "are you busy?" isn't somebody looking
                    session.seen = time.time()
                return True
            self._send(403, (UI / "locked.html").read_bytes(), TYPES[".html"])
            return False

        def do_GET(self):
            path, _, query = self.path.partition("?")
            m = re.search(r"(?:^|&)code=([^&]+)", query)
            host_ok = (self.headers.get("Host") or "").rsplit(":", 1)[0] in ("localhost", "127.0.0.1")
            if path == "/" and m and host_ok and hmac.compare_digest(m.group(1), code):
                return self._send(303, b"", "text/plain", {"Location": "/", "Set-Cookie": f"wiz={code}; HttpOnly; SameSite=Strict; Path=/"})
            if not self._allowed():
                return
            try:
                if path == "/api/info":
                    return self._json(session.info())
                if path == "/api/progress":
                    return self._json(session.job.public() if session.job else {"state": "none", "steps": []})
                if path == "/api/log":
                    text = C.LOGFILE.read_text()[-60000:] if C.LOGFILE.exists() else ""
                    return self._send(200, C.mask(text).encode(), "text/plain; charset=utf-8")
                f = (UI / ("index.html" if path == "/" else path.lstrip("/"))).resolve()
                if f.parent == UI and f.suffix in TYPES and f.exists():
                    return self._send(200, f.read_bytes(), TYPES[f.suffix])
                self._send(404, b"not found", "text/plain")
            except Exception as e:
                C.log(traceback.format_exc())
                self._json({"error": C.mask(str(e))}, 500)

        def do_POST(self):
            if not self._allowed():
                return
            n = int(self.headers.get("Content-Length") or 0)
            if self.headers.get("X-Wizard") != "1" or n > 2_000_000:
                return self._send(403, b"no", "text/plain")
            try:
                b = json.loads(self.rfile.read(n) or b"{}")
                self._json(self._do(self.path, b))
            except Failed as e:
                self._json({"error": C.mask(str(e))}, 400)
            except Exception as e:
                C.log(traceback.format_exc())
                self._json({"error": C.mask(str(e))}, 500)

        def _do(self, path: str, b: dict):
            if path == "/api/save":
                session.save(b.get("answers") or {}, b.get("secrets") or {})
                return {"ok": True}
            if path == "/api/summary":
                session.save(b.get("answers") or {}, b.get("secrets") or {})
                return session.summary()
            if path == "/api/look":
                session.look = S.look()
                return {"look": session.look, "sudo": sudo_ok()}
            if path == "/api/drive":
                mount = host.connect_drive(b.get("uuid", ""), b.get("name", ""))
                session.look["drives"] = S.drives()
                return {"mount": mount, "drives": session.look["drives"]}
            if path == "/api/backup":
                return session.from_backup(b.get("file") or "")
            if path == "/api/find":
                return find.find(session.cat.modules[b["app"]])
            if path in ("/api/models", "/api/model"):              # which AI models fit, and how big is any other one
                from . import fit
                session.save(b.get("answers") or session.answers, {})
                return fit.panel(session.plan()) if path == "/api/models" else fit.one(session.plan(), str(b.get("name", ""))[:200])
            if path == "/api/telegram":
                return telegram_check(b.get("token") or session.secrets.get(b.get("saved", ""), ""))
            if path == "/api/telegram_id":
                return telegram_owner(b.get("token") or session.secrets.get(b.get("saved", ""), ""), b.get("code", ""))
            if path == "/api/install":
                return session.install()
            if path == "/api/press":
                session.job.press(b["id"])
                return {"ok": True}
            if path == "/api/way":
                return session.way(b["id"], b.get("values") or {})
            if path == "/api/quit":
                threading.Timer(0.5, srv.shutdown).start()
                return {"ok": True}
            raise Failed("unknown request")

    for p in range(port, port + 20):
        try:
            srv = ThreadingHTTPServer(("127.0.0.1", p), Handler)
            srv.daemon_threads = True
            return srv, code
        except OSError:
            continue
    raise Failed("No free port for the setup page.")
