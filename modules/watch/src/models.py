"""The AI models on this computer: what's here, what fits, downloading and removing. Talks to Ollama, which only listens on this computer."""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import threading
import time
import traceback
import urllib.error
import urllib.request
from pathlib import Path

import psutil

import fits

W = None
AT = os.environ.get("WATCH_OLLAMA", "http://127.0.0.1:11434")
GET: dict = {}                                   # what's coming in now: name, got, total, text
LOOKED: dict = {}                                # the one that was looked up last: name, gb, need, fit, says or bad
_have = {"at": 0.0, "list": None}
_room = {"at": 0.0, "room": None}
_lock = threading.Lock()


def app() -> dict | None:
    return next((a for a in W.manifest()["apps"] if a["id"] == "ai" and a["containers"]), None)


def ask(path: str, body=None, method: str = "", wait: float = 10):
    req = urllib.request.Request(AT + path, data=None if body is None else json.dumps(body).encode(), method=method or ("GET" if body is None else "POST"), headers={"Content-Type": "application/json"})
    return urllib.request.urlopen(req, timeout=wait)


def version() -> str:
    try:
        with ask("/api/version", wait=5) as r:
            return str(json.loads(r.read()).get("version") or "")[:20]
    except (OSError, ValueError):
        return ""


def have(fresh: bool = False) -> list[dict] | None:
    """None when Ollama doesn't answer."""
    if fresh or time.time() - _have["at"] > 15:
        try:
            with ask("/api/tags") as r:
                tags = json.loads(r.read())["models"]
            with ask("/api/ps") as r:
                runs = {x["name"]: x.get("size_vram", 0) / max(1, x.get("size", 1)) for x in json.loads(r.read()).get("models") or []}
            _have["list"] = [{"name": x["name"], "gb": round(x["size"] / 1e9, 1), "params": (x.get("details") or {}).get("parameter_size", ""), "digest": x.get("digest", ""),
                              "thinks": "thinking" in (x.get("capabilities") or []), "in_use": x["name"] in runs, "card": round(100 * runs.get(x["name"], 0))} for x in tags]
        except (OSError, ValueError, KeyError):
            _have["list"] = None
        _have["at"] = time.time()
    return _have["list"]


def cards_mb() -> tuple[float, float]:
    """All NVIDIA cards together: how much memory they have, and how much of it other programs than the AI use now."""
    code, out = W.run(["nvidia-smi", "--query-gpu=memory.total,memory.used", "--format=csv,noheader,nounits"], 10)
    rows = [[float(y) for y in x.split(",")] for x in out.splitlines() if re.fullmatch(r"\s*[\d.]+\s*,\s*[\d.]+\s*", x)] if code == 0 else []
    total, used = sum(x[0] for x in rows), sum(x[1] for x in rows)
    try:
        with ask("/api/ps") as r:
            used -= sum(x.get("size_vram", 0) for x in json.loads(r.read()).get("models") or []) / 2 ** 20
    except (OSError, ValueError):
        pass
    return total, max(0, used)


def room() -> dict:
    if time.time() - _room["at"] > 60 or not _room["room"]:
        a, off = app(), W.STATE.get("off", {})
        rest = [x for x in W.manifest()["apps"] if x["id"] not in off and x["id"] != "ai"]
        total, used = cards_mb() if a and a.get("gpu") == "nvidia" else (0, 0)
        # what they can use, or what they do use when that's more
        _room.update(at=time.time(), room=fits.room(psutil.virtual_memory().total / 2 ** 20, sum(x.get("ram_mb") or 0 for x in rest), total,
                                                     max(used, sum(x.get("gpu_mb") or 0 for x in rest if x.get("gpu") == "nvidia")), unknown=bool(a and a.get("gpu") == "nvidia" and not total)))
    return _room["room"]


def free() -> float:
    try:
        return shutil.disk_usage(W.manifest()["appdata"]).free / 1e9
    except (OSError, KeyError):
        return 0


def full(name: str) -> str:
    return name if ":" in name.split("/")[-1] else name + ":latest"


def look(name: str) -> tuple[bool, str]:
    """What a model needs, before anything is downloaded."""
    name = fits.clean(name)[:200]
    size, bad = fits.look_up(name)
    LOOKED.clear()
    if bad:
        LOOKED.update(name=name, bad=bad)
        return False, bad
    fit, says = fits.judge(size, room())
    LOOKED.update(name=name, gb=size, need=fits.need(size), fit=fit, says=says, free=round(free()))
    return True, "Saved."


def get(name: str) -> tuple[bool, str]:
    """Downloads one. It goes on when the page is closed, and after a restart of this program."""
    name = fits.clean(name)
    size, bad = fits.look_up(name)
    if bad:
        return False, bad
    if not app() or have(True) is None:
        return False, "The local AI isn't running, so it can't download anything."
    if size + 5 > free() and full(name) not in [x["name"] for x in have() or []]:
        return False, f"That's {size:.0f} GB, and there's only {free():.0f} GB free on the drive with the apps' data. Remove something first."
    if not _lock.acquire(blocking=False):
        return False, f"{GET.get('name', 'Another one')} is still coming in. One at a time."
    GET.update(name=name, got=0, total=size * 1e9, text="Starting", since=time.time(), stop=False)
    W.STATE["getting"] = name
    W.save()
    threading.Thread(target=_pull, args=(name, size), daemon=True).start()
    return True, f"{name} is coming in: {size} GB. You can close this page, it goes on."


def damaged() -> bool:
    """A power cut can leave a half download that Ollama can't go on with. That one goes, so it starts again."""
    code, out = W.run(["docker", "exec", "ollama", "sh", "-c", fits.DAMAGED], 60)
    gone = re.findall(r"^sha256-[0-9a-f]{64}$", out, re.M) if not code else []
    if gone:
        print("models: threw away a damaged half download:", *gone, flush=True)
    return bool(gone)


def _pull(name: str, size: float):
    layers, bad = {}, ""
    try:
        for n in range(5):                         # a hiccup in the internet: what's in stays, it goes on from there
            bad = ""
            try:
                with ask("/api/pull", {"model": name, "stream": True}, wait=300) as r:
                    for line in r:
                        if GET.get("stop"):
                            break
                        d = json.loads(line)
                        if d.get("error"):
                            bad = str(d["error"])
                            break
                        if d.get("total") and d.get("digest"):
                            layers[d["digest"]] = d.get("completed") or 0
                            GET.update(got=sum(layers.values()), text="Downloading")
                        elif d.get("status") and not d["status"].startswith("pulling"):
                            GET["text"] = "Checking it" if "verif" in d["status"] else "Almost done"
            except urllib.error.HTTPError as e:
                bad = e.read(500).decode(errors="replace")[:200] or f"code {e.code}"
            except (OSError, ValueError) as e:
                bad = str(e)[:200]
            if GET.get("stop") or full(name) in [x["name"] for x in have(True) or []] and not bad:
                break
            bad = bad or "it stopped halfway"
            if damaged():
                layers.clear()
                GET.update(got=0, text="The last download was damaged, starting again")
                continue
            GET["text"] = "The download stopped, trying again"
            time.sleep(min(60, 5 * 2 ** n) if "WATCH_OLLAMA" not in os.environ else .1)
        W.STATE.pop("getting", None)
        if GET.get("stop"):
            text = f"The download of {name} was stopped."
        elif bad:
            text = f"The model {name} didn't download: {bad}"
            W.tell("⚠️ " + W.esc(text), kind="updates")
        else:
            text = f"The AI model {name} is ready to use."
            W.STATE.get("model_new", {}).pop(name, None)
            W.tell("🧠 " + W.esc(text), kind="updates")
        W.STATE["log"] = [*W.STATE["log"], {"at": time.time(), "text": text}][-200:]
        W.save()
    except Exception:
        traceback.print_exc()
    finally:
        GET.clear()
        _have["at"] = 0
        _lock.release()


def remove(name: str) -> tuple[bool, str]:
    if name not in [x["name"] for x in have(True) or []]:
        return False, "That model isn't here."
    if GET.get("name") and full(GET["name"]) == name:
        return False, "It's coming in right now. Stop the download first."
    try:
        ask("/api/delete", {"model": name}, "DELETE", 60).close()
    except OSError as e:
        return False, f"That didn't work: {e}"
    _have["at"] = 0
    W.STATE.get("model_new", {}).pop(name, None)
    return True, f"{name} is removed. You can download it again any time."


def newest():
    """Is there a newer build of the models that are here? Compares codes, downloads nothing. Every night."""
    out = {}
    for x in have(True) or []:
        path, _, tag = x["name"].partition(":")
        hub, parts = "registry.ollama.ai", path.split("/")
        if "." in parts[0]:
            if parts[0] not in fits.HUBS:
                continue
            hub, parts = fits.HUBS[parts[0]], parts[1:]
        parts = ["library", *parts] if len(parts) == 1 else parts
        try:
            req = urllib.request.Request(f"https://{hub}/v2/{'/'.join(parts)}/manifests/{tag}", headers={"Accept": "application/vnd.docker.distribution.manifest.v2+json", "User-Agent": "ollama"})
            with urllib.request.urlopen(req, timeout=20) as r:
                if x["digest"] and hashlib.sha256(r.read(1_000_000)).hexdigest() != x["digest"].removeprefix("sha256:"):
                    out[x["name"]] = time.time()
        except OSError:                              # one somebody made himself isn't in the list
            continue
    W.STATE["model_new"] = out


def coming() -> dict | None:
    """For the bar on the page."""
    g = dict(GET)
    if not g.get("name"):
        return None
    took, got, total = time.time() - g["since"], g["got"], max(g["total"], g["got"], 1)
    return {"name": g["name"], "text": g["text"], "got": got, "total": total, "pct": min(99, int(100 * got / total)), "left": round((total - got) / (got / took)) if got > 5e6 and took > 5 else None}


def public() -> dict | None:
    if not app():
        return None
    h, new = have(), W.STATE.get("model_new", {})
    return {"up": h is not None, "off": "ai" in W.STATE.get("off", {}), "have": [{k: v for k, v in {**x, "new": x["name"] in new}.items() if k != "digest"} for x in h or []], "auto": fits.recommend(room()), "why": fits.why(room()),
            "list": fits.table(room()), "getting": coming(), "looked": dict(LOOKED) or None, "free": round(free())}


def best() -> str:
    """For a job like the morning news: the biggest one that's here and fits well, or else the smallest."""
    r, all_ = room(), sorted((x for x in have(True) or []), key=lambda x: (x["thinks"] and "instruct" not in x["name"], x["gb"]))
    good = [x for x in all_ if fits.judge(x["gb"], r)[0] == "good"]
    return (max(good, key=lambda x: x["gb"]) if good else min(all_, key=lambda x: x["gb"]))["name"] if all_ else ""


def act(action: str, target: str) -> tuple[bool, str] | None:
    if action == "model-look":
        return look(target)
    if action == "model-get":
        return get(target)
    if action == "model-stop":
        GET["stop"] = bool(GET)
        return True, "It stops. What's in already is kept, so it can go on later."
    if action == "model-remove":
        return remove(target)
    return None


def start(watch):
    global W
    W = watch
    if W.STATE.get("getting"):                       # this program was restarted in the middle of one

        def on():
            for _ in range(30):
                if have(True) is not None:
                    return get(W.STATE["getting"])
                time.sleep(20)
        threading.Thread(target=on, daemon=True).start()
