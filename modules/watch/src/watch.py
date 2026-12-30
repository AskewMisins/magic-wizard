#!/usr/bin/env python3
"""The server watch: looks at everything once a minute, warns once when something breaks and once when it's fixed.

Runs on the computer itself, not in Docker, so it still works when Docker doesn't. What there is to watch comes from the
wizard's manifest.json. Telegram is optional; the dashboard (dash.py) shows the same things.
"""
from __future__ import annotations

import html
import json
import os
import re
import subprocess
import threading
import time
import traceback
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime
from html import escape as esc
from pathlib import Path

import psutil

import bots
import control
import dash
import models
import newer
import updates

try:
    import wishes                               # only there when the wishlist is chosen
except ImportError:
    wishes = None
try:
    import news                                 # and this one when the morning news is
except ImportError:
    news = None

HERE = Path(__file__).resolve().parent
CFG = json.loads((HERE / "settings.json").read_text())
STATE_FILE = HERE / "state.json"
DRIVES_FILE = Path("/var/lib/homelab/drives.json")
OWNER = int(CFG["owner"] or 0)
ENV = {**os.environ, "DOCKER_HOST": "unix:///var/run/docker.sock", "DOCKER_CONFIG": CFG["docker_config"], "COMPOSE_ANSI": "never"}
LIMITS = {"Processor": (90, 78), "Graphics card": (88, 78), "SSD": (72, 62), "Hard drive": (54, 47)}     # warn at, fine again below
LOCK = threading.RLock()


def load(path: Path, default):
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return default


STATE = load(STATE_FILE, {})
for k, v in (("alerts", {}), ("log", []), ("since", {}), ("updates", {})):
    STATE.setdefault(k, v)


def save():
    with LOCK:
        tmp = STATE_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(STATE, indent=1, ensure_ascii=False))
        tmp.chmod(0o600)
        tmp.replace(STATE_FILE)


def manifest() -> dict:
    return load(Path(CFG["manifest"]), {"apps": [], "drives": [], "folders": {}})


def run(cmd: list[str], timeout: float = 30, cwd=None) -> tuple[int, str]:
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, env=ENV, cwd=cwd, errors="replace")
        return p.returncode, p.stdout + p.stderr
    except (OSError, subprocess.TimeoutExpired) as e:
        return 1, str(e)


# ── Telegram ────────────────────────────────────────────────────────────────
OUTBOX: list[tuple[str, str, list | None]] = []          # which bot, the text, the buttons
SENDING = threading.Lock()


def base(token: str) -> str:
    return os.environ.get("WIZ_TELEGRAM", "https://api.telegram.org") + f"/bot{token}/"


def tg(method: str, wait: float = 30, bot: str = "", **kw):
    req = urllib.request.Request((bot or base(bots.token(bots.main()))) + method, data=json.dumps(kw).encode(), headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=wait) as r:
        return json.loads(r.read())["result"]


def tell(text: str, buttons: list | None = None, kind: str = "", bot: str = ""):
    """Sends a message to the owner; keeps it for later when the internet is down. buttons: rows of (text, data).
    kind = the switch on the dashboard it belongs to: it goes to every bot that has it on. bot = only that one, for an answer."""
    if OWNER:
        OUTBOX.extend((n, text[:4000], buttons) for n in ([bot] if bot else bots.which(kind)))
        del OUTBOX[:-100]
        flush()


def upload(method: str, n: str, field: str, name: str, ctype: str, data: bytes, **more):
    """A picture or a sound goes to the owner as a file, straight from this computer."""
    edge = "x" + os.urandom(12).hex()
    body = b"".join(f'--{edge}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode() for k, v in {"chat_id": OWNER, **more}.items())
    body += f'--{edge}\r\nContent-Disposition: form-data; name="{field}"; filename="{name}"\r\nContent-Type: {ctype}\r\n\r\n'.encode() + data + f"\r\n--{edge}--\r\n".encode()
    urllib.request.urlopen(urllib.request.Request(base(bots.token(n)) + method, data=body, headers={"Content-Type": f"multipart/form-data; boundary={edge}"}), timeout=60).close()


def flush():
    with SENDING:
        for x in list(OUTBOX):
            if deliver(*x):
                OUTBOX.remove(x)


def deliver(n: str, text: str, rows: list | None) -> bool:
    """-> can it be forgotten? Not when Telegram couldn't be reached: then it goes out later."""
    kb = {"reply_markup": {"inline_keyboard": [[{"text": t, "callback_data": d} for t, d in r] for r in rows]}} if rows else {}
    if not bots.token(n):                          # that bot was taken away
        return True
    where = base(bots.token(n))
    try:
        tg("sendMessage", bot=where, chat_id=OWNER, text=text, parse_mode="HTML", link_preview_options={"is_disabled": True}, **kb)
    except urllib.error.HTTPError as e:
        if e.code != 400:
            return False
        try:                                       # Telegram can't read the markup, for instance because a long text was cut in the middle: then without it
            tg("sendMessage", bot=where, chat_id=OWNER, text=html.unescape(re.sub(r"<[^>]*>?", "", text)) or "(empty message)", **kb)
        except urllib.error.HTTPError as again:
            return again.code == 400
        except (OSError, ValueError, KeyError):
            return False
    except (OSError, ValueError, KeyError):
        return False
    return True


def help_text(n: str) -> str:
    L = [f"/{c}: {d}" for c, _, d in bots.COMMANDS if bots.can(n, c) and bots.fits(c)]
    if bots.wish() == n:
        L += ["", "The wishlist: send me the name of a movie, show, song or album.", *[f"/{c['command']}: {c['description']}" for c in (*wishes.COMMANDS, wishes.PEOPLE)]]
    return "\n".join(L or ["This bot has no commands switched on."]) + "\n\nWhat I do is chosen on the dashboard, under Telegram bots."


def update(u: dict, pos: int, n: str):
    """Answers the owner. Anyone else is ignored, or gets no further than the wishlist when that lives in this bot."""
    q, m = u.get("callback_query"), u.get("message") or {}
    here = bots.wish() == n
    if q:
        if (q.get("data") or "").startswith("s:"):
            if q["from"]["id"] == OWNER:
                press(q, pos, n)
        elif here:
            wishes.button(q)
        return
    if here and m.get("from") and wishes.message(m):
        return
    if not OWNER or (m.get("from") or {}).get("id") != OWNER or (m.get("chat") or {}).get("type") != "private":
        return
    t = (m.get("text") or "").lower().split()
    what = t[0][1:].split("@")[0] if t and t[0].startswith("/") else ""
    if what in ANSWERS and not bots.can(n, what):
        tell("That's switched off for this bot. You can switch it on on the dashboard, under Telegram bots.", bot=n)
    elif what in ANSWERS:
        if not bots.fits(what):
            return tell("The app for that isn't installed.", bot=n)
        if what == "news":                      # that one sends more than one message, or takes a while
            return news.answer(n)
        r = ANSWERS[what]()
        tell(*(r if isinstance(r, tuple) else (r,)), bot=n)
    elif what or not bots.can(n, "status"):
        tell(help_text(n), bot=n)
    else:
        tell(status_text(), bot=n)


# There's no button to switch the computer off, on purpose: away from home nobody could switch it on again.
def restart_menu() -> tuple:
    apps = [(a["title"][:30], f"s:ask:restart:{a['id']}") for a in manifest()["apps"] if a["containers"]]
    return "What should I restart? I ask once more before I do it.", [*[apps[i:i + 2] for i in range(0, len(apps), 2)], [("🐳 Docker, so every app", "s:ask:docker:restart")], [("🖥 The computer", "s:ask:reboot:")]]


# which switch a button belongs to: an old button in the chat does nothing any more once that is off
SWITCH = {"restart": ("restart", "m:apps"), "docker": ("restart", "m:apps"), "reboot": ("restart",), "update": ("updates",), "backup": ("backup",), "cam": ("cams",)}


def press(q: dict, pos: int, n: str):
    """s:ask:… asks first, s:do:…:time does it, s:up:… starts something that is down. s:up:cam:… sends a picture."""
    a = (q.get("data") or "").split(":") + ["", "", ""]
    how, action, target, note = a[1], a[2], a[3], ""
    app = next((x for x in manifest()["apps"] if x["id"] == target), None)
    if action in SWITCH and not any(bots.can(n, x) for x in SWITCH[action]):
        note = "That's switched off for this bot."
    elif how == "up" and action == "cam" and bots.fits("cams"):
        note = "One moment."
        threading.Thread(target=snap, args=(target, n), daemon=True).start()
    elif how == "up" and action == "backup" and bots.fits("backup"):
        note = "On its way."
        ok, text = dash.act("backup", "")
        tell(("🛟 " if ok else "❌ ") + esc(text), bot=n)
    elif how == "ask" and action == "update" and app and STATE["updates"].get(target, {}).get("ready"):
        tell(f"Update <b>{esc(app['title'])}</b> now? It's checked afterwards, and the old version comes back if the new one doesn't work.", [[("Yes, update", f"s:do:update:{target}:{int(time.time())}"), ("No", "s:no")]], bot=n)
    elif (action, target) in (("docker", "restart"), ("docker", "start"), ("reboot", "")) or (action == "restart" and app and app["containers"]) or (action == "update" and app and how == "do"):
        what = app["title"] if app else "Docker" if action == "docker" else "the computer"
        if how == "ask":
            away = {"restart": "It's away for a moment.", "docker": "Every app is away for a minute or two.", "reboot": "Everything is away for 3 to 5 minutes. You get a message when it's back."}[action]
            tell(f"Restart <b>{esc(what)}</b>? {away}", [[("Yes, restart", f"s:do:{action}:{target}:{int(time.time())}"), ("No", "s:no")]], bot=n)
        elif how == "do" and not 0 <= time.time() - int(a[4] if a[4].isdigit() else 0) < 120:
            note = f"That question is too old. Send /{'updates' if action == 'update' else 'restart'} again."                # an old Yes further up in the chat does nothing
        elif how == "up" and (app_state(app, containers()) == "ok" if app else containers() is not None):
            note = "It's running already."
        elif how in ("do", "up"):
            note = "On its way."
            tg("getUpdates", bot=base(bots.token(n)), offset=pos, timeout=0, limit=1)                       # tells Telegram this tap is dealt with; otherwise it would come again after the restart

            def go():
                ok, text = updates.install(target, tell=False) if action == "update" else dash.act(action, target)
                tell(("✅ " if ok else "❌ ") + esc(text), bot=n)
            threading.Thread(target=go, daemon=True).start()
    elif how == "no":
        note = "Nothing is done."
    else:
        note = "I don't know that one any more."
    try:
        tg("answerCallbackQuery", bot=base(bots.token(n)), callback_query_id=q["id"], **({"text": note} if note else {}))
    except (OSError, ValueError, KeyError):
        pass


# ── Reading the computer ────────────────────────────────────────────────────
def containers() -> dict[str, dict] | None:
    code, out = run(["docker", "ps", "-a", "--format", "{{json .}}"])
    if code:
        return None
    res = {}
    for line in out.splitlines():
        try:
            c = json.loads(line)
        except ValueError:
            continue
        s = c.get("Status", "")
        res[c["Names"]] = {"state": c.get("State", ""), "status": s, "health": "unhealthy" if "(unhealthy)" in s else "starting" if "health: starting" in s else ""}
    return res


def health() -> dict:
    return load(DRIVES_FILE, {"drives": {}})


def temps() -> dict[str, float]:
    out: dict[str, float] = {}
    try:
        sensors = psutil.sensors_temperatures()
    except (AttributeError, OSError):
        sensors = {}
    for chip, es in sensors.items():
        v = [e.current for e in es if e.current and 0 < e.current < 130]
        if v and chip in ("k10temp", "coretemp", "zenpower", "cpu_thermal"):
            out["Processor"] = max(v)
        elif v and chip in ("amdgpu", "nouveau"):
            out["Graphics card"] = max(v)
    g = gpu()
    if g:
        out["Graphics card"] = g["temp"]
    for dev, d in health()["drives"].items():
        if d.get("temp"):
            k = "SSD" if d.get("ssd") else "Hard drive"
            out[f"{k} ({d['model']})"] = d["temp"]
    return out


_gpu = {"at": 0.0, "data": None}


def gpu() -> dict | None:
    if time.time() - _gpu["at"] < 2.5:
        return _gpu["data"]
    code, out = run(["nvidia-smi", "--query-gpu=name,utilization.gpu,memory.used,memory.total,temperature.gpu,power.draw", "--format=csv,noheader,nounits"], 10)
    data = None
    if code == 0:
        try:
            n, u, mu, mt, t, w = [x.strip() for x in out.splitlines()[0].split(",")]
            data = {"name": n, "use": float(u), "used": float(mu), "total": float(mt), "temp": float(t), "watt": float(w) if re.fullmatch(r"[\d.]+", w) else None}
        except (ValueError, IndexError):
            pass
    _gpu.update(at=time.time(), data=data)
    return data


def read_only(mount: str) -> bool:
    """Linux stops writing to a drive with errors on it, to save what's there. Apps then fail one by one without saying why."""
    try:
        for line in Path("/proc/mounts").read_text().splitlines():
            f = line.split()
            if len(f) > 3 and f[1].replace("\\040", " ") == mount:
                return "ro" in f[3].split(",")
    except OSError:
        pass
    return False


def drives() -> list[dict]:
    out = []
    for d in manifest()["drives"]:
        try:
            x = dict(d, there=d["mount"] == "/" or os.path.ismount(d["mount"]))
            if x["there"]:
                u = psutil.disk_usage(d["mount"])
                x.update(free=u.free, total=u.total, pct=u.percent, stuck=read_only(d["mount"]))
        except OSError:                            # still listed, but it doesn't answer any more
            x = dict(d, there=False)
        out.append(x)
    return out


def tailscale_up() -> bool | None:
    if not manifest().get("tailscale"):
        return None
    code, out = run(["tailscale", "status", "--json"], 15)
    try:
        return json.loads(out).get("BackendState") == "Running"
    except ValueError:
        return False


def online() -> bool:
    for host in ("https://1.1.1.1", "https://9.9.9.9"):
        try:
            urllib.request.urlopen(urllib.request.Request(host, method="HEAD"), timeout=6)
            return True
        except urllib.error.HTTPError:
            return True
        except OSError:
            continue
    return False


def backup() -> dict:
    return load(Path("/var/lib/homelab/backup.json"), {})


def sorter_dir() -> Path | None:
    a = next((a for a in manifest()["apps"] if a["id"] == "sorter"), None)
    return Path(manifest()["appdata"]) / "sorter" if a else None


def stuck() -> dict:
    d = sorter_dir()
    return load(d / "state.json", {}).get("stuck", {}) if d else {}


def drops(n: int = 0) -> list[dict]:
    """What the drop folder did, the newest last."""
    d = sorter_dir()
    try:
        with open(d / "events.jsonl", "rb") as f:
            f.seek(max(0, f.seek(0, 2) - 200_000))
            out = []
            for x in f.read().splitlines():
                try:
                    out.append(json.loads(x))
                except ValueError:                        # the first one can be cut in half
                    pass
            return out[-n:]
    except (OSError, TypeError):
        return []


def gb(n: float) -> str:
    return f"{n / 1e12:.1f} TB" if n >= 1e12 else f"{n / 1e9:.0f} GB"


def app_state(a: dict, cs: dict | None) -> str:
    """ok, starting, bad, down, off, unknown"""
    if not a["containers"]:
        return "ok" if a["kind"] == "service" else "unknown"
    if cs is None:
        return "down"
    st = [cs.get(c) for c in a["containers"]]
    if any(s is None or s["state"] != "running" for s in st):
        return "off" if a["id"] in STATE.get("off", {}) else "down"          # switched off on the dashboard: then nothing is wrong
    return "bad" if any(s["health"] == "unhealthy" for s in st) else "starting" if any(s["health"] == "starting" for s in st) else "ok"


def part_state(c: dict | None) -> str:
    return "down" if not c or c["state"] != "running" else {"unhealthy": "bad", "starting": "starting"}.get(c["health"], "ok")


def status_text() -> str:
    cs = containers()
    m = manifest()
    bad = [a["title"] for a in m["apps"] if app_state(a, cs) in ("down", "bad")]
    vm = psutil.virtual_memory()
    L = ["✅ <b>Everything is running</b>" if not bad and not STATE["alerts"] else "⚠️ <b>Needs a look</b>"]
    L += [f"• {esc(x['text'])}" for x in STATE["alerts"].values()]
    L.append(f"\nProcessor {psutil.cpu_percent(interval=0.5):.0f}%, memory {vm.percent:.0f}% of {vm.total / 2**30:.0f} GB")
    L += [f"{esc(d['name'])}: {gb(d['free'])} free" if d["there"] else f"{esc(d['name'])}: ❌ missing" for d in drives()]
    t = temps()
    if t:
        L.append("Warmest: " + "{}, {:.0f}°".format(*max(t.items(), key=lambda x: x[1])))
    b = backup()
    if b:
        L.append(f"Last backup: {datetime.fromtimestamp(b['at']):%d %b %H:%M} " + ("✅" if b.get("ok") else "❌"))
    return "\n".join(L)


def docker_text() -> str:
    """Every app with the parts it's made of. Also what somebody runs next to the wizard's apps."""
    cs = containers()
    if cs is None:
        return "🔴 <b>Docker isn't running</b>, so none of your apps are."
    n = sum(c["state"] == "running" for c in cs.values())
    icon = lambda c: "🔴" if c["state"] != "running" else "🟡" if c["health"] else "🟢"       # noqa: E731
    order = {"🔴": 0, "🟡": 1, "🟢": 2}
    L = [f"<b>Docker</b>: {n} of {len(cs)} running", ""]
    L += [f"{icon(c)} {esc(name)}: {esc(c['status'])}" for name, c in sorted(cs.items(), key=lambda x: (order[icon(x[1])], x[0]))]
    return "\n".join(L)


def problems_text() -> str:
    a = sorted(STATE["alerts"].values(), key=lambda x: x["at"])
    return "\n".join([f"⚠️ <b>Wrong right now: {len(a)}</b>"] + [f"• {esc(x['text'])} <i>Since {datetime.fromtimestamp(x['at']):%d %b %H:%M}.</i>" for x in a]) if a else "✅ <b>Nothing is wrong right now.</b>"


def temps_text() -> str:
    t = temps()
    return "\n".join(["🌡 <b>Temperatures</b>"] + [f"• {esc(k)}: <b>{v:.0f}°</b>, I warn at {LIMITS.get(k.split(' (')[0], (90, 80))[0]}°" for k, v in sorted(t.items(), key=lambda x: -x[1])]) if t else "This computer doesn't tell how warm it is."


def drives_text() -> str:
    L = ["💾 <b>Drives</b>"] + [f"• {esc(d['name'])}: " + (f"{gb(d['free'])} free of {gb(d['total'])}" + (", ❌ nothing can be saved on it" if d["stuck"] else "") if d["there"] else "❌ missing") for d in drives()]
    h = health()["drives"].values()
    return "\n".join(L + (["", "<b>Health</b>"] if h else []) + [f"• {esc(str(x['model']))}: " + (f"⚠️ {esc(', '.join(x['problems']))}" if x["problems"] else "✅ fine") + (f", {x['temp']}°" if x.get("temp") else "") for x in h])


def backup_text() -> tuple:
    b = backup()
    return (f"🛟 Last backup: {datetime.fromtimestamp(b['at']):%d %b %H:%M} " + ("✅" if b.get("ok") else "❌") + (f"\n{esc(str(b['text']))}" if b.get("text") else "") if b.get("at") else "🛟 There's no backup yet. It runs every night at 3."), [[("Back up now", "s:up:backup:")]]


def updates_text() -> tuple:
    u = [a for a in manifest()["apps"] if STATE["updates"].get(a["id"], {}).get("ready")]
    if not u:
        return ("✅ Every app has its newest version, as far as I know. I look every night.",)
    v = lambda a: (lambda x: f": {x['old']} → {x['new']}" if x.get("old") and x.get("new") and x["old"] != x["new"] else "")(STATE["updates"][a["id"]])       # noqa: E731
    return "⬆️ <b>Updates</b>\n" + "\n".join(f"• {esc(a['title'] + v(a))}" for a in u), [[(f"Update {a['title'][:40]}", f"s:ask:update:{a['id']}")] for a in u]


def sorted_text() -> str:
    d = [x for x in drops() if x.get("kind") == "sorted"][-10:][::-1]
    L = [f"• {datetime.fromtimestamp(x['at']):%d %b %H:%M}: {esc(str(x['text']))}" for x in d]
    S = [f"• {esc(k[:200])}: {esc(str(x['why'])[:300])}" for k, x in list(stuck().items())[:6]]
    return "\n".join(["🗂 <b>Last sorted</b>", *(L or ["Nothing yet. Put a movie or show in the drop folder and it's sorted by itself."]), *(["", "<b>Needs you</b>", *S] if S else [])])


def links_text() -> str:
    return "\n".join(f"• <a href=\"{esc(a['url'])}\">{esc(a['title'])}</a>" for a in manifest()["apps"] if a["url"]) or "No apps yet."


def warnings_text() -> str:
    return "\n".join(f"• {datetime.fromtimestamp(x['at']):%d %b %H:%M}: {esc(x['text'])}" for x in STATE["log"][-12:]) or "Nothing went wrong lately. ✅"


def frigate(path: str) -> bytes:
    """Frigate's door for programs on this computer. Only its number is read from the settings, not the cameras' logins."""
    a = next(a for a in manifest()["apps"] if a["id"] == "frigate")
    port = next((x.split("=", 1)[1].strip().strip("'\"") for x in (Path(a["stack"]) / ".env").read_text().splitlines() if x.startswith("API_PORT=")), "5000")
    with urllib.request.urlopen(f"http://127.0.0.1:{int(port)}/api/{path}", timeout=20) as r:
        return r.read()


def cams_text() -> tuple:
    try:
        c = [k for k, x in json.loads(frigate("config"))["cameras"].items() if x.get("enabled", True)]
    except (OSError, ValueError, KeyError, StopIteration):
        return ("📷 The cameras don't answer right now.",)
    return ("📷 Which camera?", [[(k.replace("_", " ")[:40], f"s:up:cam:{k[:50]}")] for k in c]) if c else ("There are no cameras yet.",)


def snap(cam: str, n: str):
    try:
        if not re.fullmatch(r"[A-Za-z0-9_-]+", cam):
            raise ValueError
        upload("sendPhoto", n, "photo", "camera.jpg", "image/jpeg", frigate(f"{cam}/latest.jpg?h=720"), caption=f"{cam.replace('_', ' ')}, {datetime.now():%H:%M}")
    except (OSError, ValueError, StopIteration):
        tell("📷 That camera doesn't give a picture right now.", bot=n)


ANSWERS = {"status": lambda: status_text(), "problems": problems_text, "docker": lambda: docker_text(), "restart": restart_menu, "temps": temps_text, "drives": drives_text, "backup": backup_text,
           "updates": updates_text, "cams": cams_text, "sorted": sorted_text, "links": links_text, "warnings": warnings_text, "news": None}


# ── Warnings: once when it breaks, once when it's fixed ─────────────────────
def alert(key: str, bad: bool, text: str, fixed: str = "", wait: float = 0, button: tuple | None = None, kind: str = "apps"):
    """kind = its switch on the dashboard. wait = how long it has to be wrong before it's worth a message. button = (text, data) under it."""
    with LOCK:
        t = time.time()
        if bad:
            since = STATE["since"].setdefault(key, t)
            if key not in STATE["alerts"] and t - since >= wait:
                STATE["alerts"][key] = {"at": t, "text": text}
                STATE["log"] = [*STATE["log"], {"at": t, "text": text}][-200:]
                tell("⚠️ " + esc(text), [[button]] if button else None, kind)
        else:
            STATE["since"].pop(key, None)
            if STATE["alerts"].pop(key, None) and fixed:
                tell("✅ " + esc(fixed), kind=kind)


def rejoin(a: dict, host: dict | None, cs: dict):
    code, out = run(["docker", "inspect", "-f", "{{.Name}}|{{.HostConfig.NetworkMode}}|{{.State.StartedAt}}", *[c for c in a["containers"] + (host or {}).get("containers", []) if c in cs]])
    rows = [x.lstrip("/").split("|") for x in out.splitlines() if x.count("|") == 2]
    ids = {}
    for n in (host or {}).get("containers", []):
        ids[run(["docker", "inspect", "-f", "{{.Id}}", n])[1].strip()] = next((r[2] for r in rows if r[0] == n), "")
    for name, mode, since in rows:
        if name in a["containers"] and mode.startswith("container:"):
            t = ids.get(mode.split(":", 1)[1])
            if t is None:                       # that container was made again: this one has to be too
                run(["docker", "compose", "up", "-d", "--force-recreate"], 600, cwd=a["stack"])
                return
            if t > since:
                run(["docker", "restart", name], 120)


def check():
    m = manifest()
    if newer.busy():                            # the wizard itself is being updated: apps are off on purpose
        STATE["quiet_until"] = time.time() + 300
    quiet = time.time() < STATE.get("quiet_until", 0)
    if not newer.busy():
        newer.news()
    # drives
    for d in drives():
        alert(f"gone:{d['mount']}", not d["there"], f"The drive {d['name']} is gone. Its apps are waiting for it.", f"The drive {d['name']} is back.", 60, kind="drives")
        if d["there"]:
            alert(f"stuck:{d['mount']}", d["stuck"], f"Nothing can be saved on {d['name']} any more. That usually means the drive has errors: make sure the backup is fresh, then restart the server.",
                  f"{d['name']} can be written to again.", 60, kind="drives")
            low = min(50e9, d["total"] * .05)
            full = d["free"] < (low if f"full:{d['mount']}" not in STATE["alerts"] else low * 1.3)
            alert(f"full:{d['mount']}", full, f"{d['name']} is almost full: {gb(d['free'])} left.", f"{d['name']} has room again: {gb(d['free'])} free.", kind="drives")
    for dev, h in health()["drives"].items():
        alert(f"smart:{dev}", bool(h["problems"]), f"The drive {h['model']} may be failing: {', '.join(h['problems'])}. Make sure the backup is fresh and plan a new drive.", kind="drives")
    # warmth
    for name, t in temps().items():
        hot, cool = LIMITS.get(name.split(" (")[0], (90, 80))
        k = f"hot:{name}"
        alert(k, t >= (cool if k in STATE["alerts"] else hot), f"{name} is hot: {t:.0f}°.", f"{name} has cooled down to {t:.0f}°.", 180, kind="heat")
    # apps
    cs = containers()
    alert("docker", cs is None and not quiet, "Docker isn't running, so no app is.", "Docker is running again.", 120, ("▶️ Start Docker", "s:up:docker:start"))
    with LOCK:                                  # an app that was switched off on purpose isn't broken
        here = {f"app:{a['id']}" for a in m["apps"]}
        for part in ("alerts", "since"):
            for k in [k for k in STATE[part] if k.startswith("app:") and k not in here]:
                del STATE[part][k]
    if cs is not None and not quiet:
        for a in m["apps"]:
            if a["containers"] and not updates.busy(a["id"]):
                s = app_state(a, cs)
                if s == "ok" and time.time() - STATE.get("off", {}).get(a["id"], time.time()) > 120:       # somebody started it in another way
                    STATE["off"].pop(a["id"], None)
                alert(f"app:{a['id']}", s in ("down", "bad"), f"{a['title']} is {'down' if s == 'down' else 'running but not well'}.", f"{a['title']} is running again.", 180 if s == "down" else 600,
                      ("▶️ Start", f"s:up:restart:{a['id']}") if s == "down" else ("🔁 Restart", f"s:ask:restart:{a['id']}"))
        for a in m["apps"]:                     # an app that shares another one's network loses it when that one restarts
            if a.get("net_of") and cs and not updates.busy(a["net_of"]) and not {a["id"], a["net_of"]} & set(STATE.get("off", {})):
                rejoin(a, next((x for x in m["apps"] if x["id"] == a["net_of"]), None), cs)
    # ways in and out
    up = online()
    if up:
        flush()
    alert("internet", not up, "The internet was gone.", "The internet is back.", 300, kind="net")
    ts = tailscale_up()
    if ts is not None and up:
        alert("tailscale", not ts, "Tailscale isn't connected, so you can't reach the server from outside.", "Tailscale is connected again.", 300, kind="net")
    # backup
    if any(a["id"] == "backup" for a in m["apps"]):
        b = backup()
        old = time.time() - b.get("at", STATE.setdefault("born", time.time())) > 50 * 3600
        alert("backup", old or b.get("ok") is False, "The nightly backup didn't work" + (f": {b['text']}" if b.get("ok") is False and b.get("text") else "."), "The backup works again.", kind="backup")
    # drop folder: one message when something needs a better name
    n = stuck()
    new = [k for k in n if k not in STATE.get("told_stuck", [])]
    for k in [k for k in new if n[k].get("virus")]:
        new.remove(k)
        STATE["log"] = [*STATE["log"], {"at": time.time(), "text": f"Virus in the drop folder: {k}"}][-200:]
        tell(f"🦠 <b>Virus in the drop folder: {esc(k[:200])}</b>\n{esc(n[k]['why'][:600])}", kind="virus")
    if new:
        tell("🗂 <b>In the drop folder, needs you:</b>\n" + "\n".join(f"• {esc(k)}: {esc(n[k]['why'])}" for k in new[:6]), kind="drop")
    STATE["told_stuck"] = list(n)
    control.tell_result()


def after_start():
    """Was the server off or restarted?"""
    boot, last = psutil.boot_time(), STATE.get("boot")
    if last and abs(boot - last) > 60:
        gone = boot - STATE.get("alive", boot)
        planned = STATE.pop("planned", False)
        tell("🔁 The server restarted and is back." if planned else f"⚡ The server was off for about {max(1, round(gone / 60))} minutes and is back. If you didn't do that, it was a power cut or a crash.", kind="power")
        STATE["quiet_until"] = time.time() + 600        # apps need a moment to come up
    STATE["boot"] = boot


def virus_scan():
    m = manifest()
    folders = sorted({f["path"] for k, f in m["folders"].items() if k not in ("backups", "cameras")})
    if not folders:                             # without a folder it would look in its own container and say all is well
        STATE["virus"] = {"at": time.time(), "found": [], "ok": False}
        return
    code, out = run(["docker", "exec", "clamav", "clamdscan", "--multiscan", "--infected", "--no-summary", *folders], 12 * 3600)
    found = [x for x in out.splitlines() if x.endswith(" FOUND") and "Heuristics.Limits.Exceeded" not in x]
    STATE["virus"] = {"at": time.time(), "found": found[:50], "ok": code in (0, 1)}
    if found:
        STATE["log"].append({"at": time.time(), "text": f"Virus scan: {len(found)} suspicious file(s)"})
        tell("🦠 <b>The virus scan found something.</b> Nothing was deleted, look at these files:\n" + "\n".join("• " + esc(x[:200]) for x in found[:8]), kind="virus")


def daily():
    """Work for the night, each at most once a day."""
    d = datetime.now()
    today = f"{d:%F}"
    ids = {a["id"] for a in manifest()["apps"]}
    if newer.busy():
        return
    if news:
        news.tick()
    if d.hour == 8 and STATE.get("morning") != today:
        STATE["morning"] = today
        tell("☀️ <b>Good morning</b>\n" + status_text(), kind="morning")
    if d.hour == 4 and STATE.get("updated") != today:
        STATE["updated"] = today
        threading.Thread(target=newer.daily, daemon=True).start()
        threading.Thread(target=updates.night, args=(updates.by_itself(),), daemon=True).start()
    if d.weekday() == 6 and d.hour == 1 and "clamav" in ids and STATE.get("scanned") != today:
        STATE["scanned"] = today
        threading.Thread(target=virus_scan, daemon=True).start()


def main():
    bots.W = control.W = models.W = sys_module()
    updates.start(sys_module())
    newer.start(sys_module())
    if wishes:
        wishes.start(sys_module())
    if news:
        news.start(sys_module())
    dash.start(sys_module())
    bots.start(sys_module())
    models.start(sys_module())
    after_start()
    if not STATE.get("hello"):
        STATE["hello"] = True
        tell("👋 I'm watching your server now. I only write when something needs you. Send /help to see what I can do.")
    while True:
        try:
            check()
            daily()
            STATE["alive"] = time.time()
            save()
        except Exception:
            traceback.print_exc()
        time.sleep(60)


def sys_module():
    import sys
    return sys.modules[__name__]


if __name__ == "__main__":
    main()
