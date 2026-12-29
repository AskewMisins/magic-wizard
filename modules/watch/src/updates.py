"""Updating apps, one at a time: download, keep a copy of its data, start, check; and the old version with its old data back when the new one doesn't run."""
from __future__ import annotations

import json
import re
import threading
import time
import traceback
import urllib.error
import urllib.request
from pathlib import Path

import control
import models
import newer

W = None
_lock = threading.Lock()
NOW: dict = {}                    # what is being updated: id, title, stage, since when
LOOK = {"now": False}             # True while looking for updates
STAGES = {"Downloading": 60, "Keeping a copy of its data": 30, "Starting": 20, "Checking that it works": 45}         # and how long that takes when nobody knows yet
BACK = "Putting the old version back"
KEPT = Path("/var/lib/homelab/keep.json")
_notes: dict = {}


def start(watch):
    global W
    W = watch
    if W.STATE.get("auto_wizard") != bool(W.CFG["auto_update"]):         # another choice in the wizard counts for more than an older one on the page
        W.STATE["auto_wizard"] = bool(W.CFG["auto_update"])
        W.STATE.pop("auto_all", None)


def by_itself(a: dict | None = None) -> bool:
    """May apps be updated at night? And this one?"""
    everything = bool(W.STATE.get("auto_all", W.CFG["auto_update"]))
    return everything if a is None else everything and bool(W.STATE.get("auto", {}).get(a["id"], a.get("updates") == "auto"))


def switch(app_id: str, on: bool) -> tuple[bool, str]:
    """On the dashboard: update by itself at night or not. Without an app: all of it."""
    if app_id:
        W.STATE.setdefault("auto", {})[app_id] = on
    else:
        W.STATE["auto_all"] = on
    W.save()
    return True, "Saved."


def busy(app_id: str) -> bool:
    return NOW.get("id") == app_id


def _stage(name: str):
    t = time.time()
    if NOW.get("stage"):
        NOW["took"][NOW["stage"]] = round(t - NOW["since"])
    NOW.update(stage=name, since=t)


def progress() -> dict | None:
    """For the bar on the dashboard: how far, and about how long still. It learns from the previous time."""
    n = dict(NOW)
    if not n.get("stage"):
        return None
    est = {**STAGES, **W.STATE.get("took", {}).get(n["id"], {}), BACK: 90}
    order = [*STAGES] + ([BACK] if n["stage"] == BACK else [])
    total, before = sum(est[x] for x in order), sum(est[x] for x in order[:order.index(n["stage"])])
    here = min(time.time() - n["since"], est[n["stage"]] * .95)          # never says a step is done before it is
    return {"id": n["id"], "title": n["title"], "stage": n["stage"], "pct": max(2, min(97, round((before + here) / max(total, 1) * 100))),
            "left": max(1, round(total - before - here))}


def _images(a: dict) -> dict[str, tuple[str, str]]:
    """container -> (image name, id of the image it runs on)"""
    out = {}
    for c in a["containers"]:
        code, t = W.run(["docker", "inspect", "-f", "{{.Config.Image}}|{{.Image}}", c])
        if code == 0:
            name, _, i = t.strip().partition("|")
            out[c] = (name, i)
    return out


def _tag_id(name: str) -> str:
    code, t = W.run(["docker", "image", "inspect", "-f", "{{.Id}}", name])
    return t.strip() if code == 0 else ""


LABELS = '|'.join('{{index .Config.Labels "org.opencontainers.image.%s"}}' % x for x in ("version", "title", "source"))


def _number(label: str, title: str, source: str) -> str:
    """The version out of an image's labels. Without a name or source of its own, the number is of the Linux underneath."""
    m = re.match(r"^v?(\d+(?:\.\d+)*)", label.strip())
    return m[1] if m and (title.strip() or source.strip()) else ""


def _version(ref: str) -> str:
    code, t = W.run(["docker", "image", "inspect", "-f", LABELS, ref])
    x = t.strip("\n").split("|")
    return _number(*x) if code == 0 and len(x) == 3 else ""


def look(a: dict) -> bool:
    """Downloads what's new for an app, without touching the running one. True when there is an update.
    Downloading moves the app's version name to the new one, and then any restart would quietly install it. So the name goes back to what runs."""
    runs = _images(a)
    code, out = W.run(["docker", "compose", "pull", "-q", "--ignore-buildable"], 3600, cwd=a["stack"])
    u = W.STATE["updates"].setdefault(a["id"], {})
    if code:
        u["error"] = out.strip()[-200:]
        return False
    u.pop("error", None)
    new = {n: (i, t) for n, i in runs.values() if (t := _tag_id(n)) and t != i}
    for n, (i, _) in new.items():
        W.run(["docker", "tag", i, n])
    for x in set(u.get("pulled", {}).values()) - {t for _, t in new.values()} - {i for _, i in runs.values()}:      # downloaded earlier, never used
        W.run(["docker", "rmi", x])
    u["pulled"] = {n: t for n, (_, t) in new.items()}
    if new:
        i, t = next(iter(new.values()))
        u.update(ready=True, since=u.get("since") or time.time(), old=_version(i), new=_version(t))
    else:
        u.pop("ready", None)
        u.pop("since", None)
    u["looked"] = time.time()
    return bool(new)


def _ask(a: dict, *cmd) -> list[str]:
    return [W.run(["docker", *cmd, c])[1].strip() for c in a["containers"]]


def _well(a: dict, seconds: int = 240, most: int = 3600) -> bool:
    """Running, healthy, its page answers, and still so a bit later. A new version may first rebuild its database: as long as it keeps
    writing in its log and doesn't fall over, it gets more time, up to an hour."""
    t0 = time.time()
    end, good, falls = t0 + seconds, 0, lambda: sum(int(x) for x in _ask(a, "inspect", "-f", "{{.RestartCount}}") if x.isdigit())
    said, fell = None, falls()
    while time.time() < end:
        now = _ask(a, "logs", "--tail", "1", "-t")
        if now != said and falls() - fell < 4:
            said, end = now, min(time.time() + seconds, t0 + most)
        s = W.app_state(a, W.containers())
        page = True
        if a["health"] and a["local"]:
            try:
                urllib.request.urlopen(a["local"] + a["health"], timeout=8)
            except urllib.error.HTTPError as e:
                page = e.code < 500
            except OSError:
                page = False
        good = good + 1 if s == "ok" and page else 0
        if good >= 4:
            return True
        time.sleep(8)
    return False


def _keep(verb: str, a: dict) -> tuple[bool, str]:
    """save, back or drop: the copy of an app's data. Done by a small helper that runs as the administrator (keep.py)."""
    unit = f"homelab-keep@{verb}-{a['id']}.service"
    code, out = W.run(["systemctl", "--no-ask-password", "start", unit], 4 * 3600)
    s = W.load(KEPT, {})
    if s.get("what") != f"{verb}-{a['id']}":
        return False, f"the helper that keeps a copy of its data doesn't start ({out.strip()[-120:]})"
    return code == 0 and bool(s.get("ok")), s.get("text", "")


def followers(app_id: str):
    """Apps that share the network of another one have to be made again when that one was."""
    for x in W.manifest()["apps"]:
        if x.get("net_of") == app_id and x["stack"] and x["id"] not in W.STATE.get("off", {}):
            W.run(["docker", "compose", "up", "-d", "--force-recreate"], 600, cwd=x["stack"])


def install(app_id: str, tell: bool = True) -> tuple[bool, str]:
    a = next((x for x in W.manifest()["apps"] if x["id"] == app_id and x["containers"]), None)
    if not a:
        return False, "Unknown app."
    if newer.busy():
        return False, "The wizard itself is being updated. Try again when that's done."
    if app_id in W.STATE.get("off", {}):
        return False, f"{a['title']} is switched off. Switch it on first, then it can be checked after the update."
    if control.working() or control.programs_busy() not in ("", "look"):
        return False, "Something else is being changed or updated right now. Try again when that's done."
    if not _lock.acquire(blocking=False):
        return False, "Another update is running."
    try:
        NOW.update(id=a["id"], title=a["title"], took={})
        _stage("Downloading")
        before = _images(a)
        if not look(a):
            err = W.STATE["updates"][a["id"]].get("error")
            return (False, f"The download failed: {err}") if err else (True, f"{a['title']} already has the newest version.")
        u = W.STATE["updates"][a["id"]]
        _stage("Keeping a copy of its data")
        W.run(["docker", "compose", "stop"], 600, cwd=a["stack"])
        kept, why = _keep("save", a)
        if not kept:
            W.run(["docker", "compose", "up", "-d"], 600, cwd=a["stack"])
            followers(a["id"])
            u["failed"] = time.time()
            text = f"I didn't update {a['title']}: {why}. It runs on as it was."
            _done(a, "skipped", text)
            if tell:
                W.tell("⚠️ " + text, kind="updates")
            return False, text
        _stage("Starting")
        for n, i in u["pulled"].items():
            W.run(["docker", "tag", i, n])
        code, out = W.run(["docker", "compose", "up", "-d"], 600, cwd=a["stack"])
        followers(a["id"])
        _stage("Checking that it works")
        ok = code == 0 and _well(a)
        if ok:
            _keep("drop", a)
            old = u.pop("keep", {})
            u.update(done=time.time(), keep={n: i for n, i in before.values()})
            for k in ("ready", "since", "failed", "pulled"):
                u.pop(k, None)
            for i in set(old.values()) - {i for _, i in before.values()}:     # the version before the previous one can go
                W.run(["docker", "rmi", i])
            _stage("")
            W.STATE.setdefault("took", {})[a["id"]] = {k: max(2, v) for k, v in NOW["took"].items() if k in STAGES}
            text = f"{a['title']} is updated" + (f" to {u['new']}." if u.get("new") else ".")
            _done(a, "ok", text)
            return True, text
        _stage(BACK)
        W.run(["docker", "compose", "stop"], 600, cwd=a["stack"])
        data, why = _keep("back", a)
        for n, i in before.values():
            W.run(["docker", "tag", i, n])
        W.run(["docker", "compose", "up", "-d", "--force-recreate"], 600, cwd=a["stack"])
        followers(a["id"])
        back = _well(a) and data
        if back:
            _keep("drop", a)
        u["failed"] = time.time()
        text = f"The update of {a['title']} didn't work. " + ("The old version is running again, with its data from just before." if back else
                                                             f"Its data from before couldn't be put back ({why}): it needs you." if not data else
                                                             "The old version doesn't start either: it needs you.")
        _done(a, "back" if back else "failed", text)
        if tell:
            W.tell("⚠️ " + text, kind="updates")
        return False, text
    except Exception as e:
        traceback.print_exc()
        return False, f"Something went wrong: {e}"
    finally:
        NOW.clear()
        _lock.release()
        W.save()


def _done(a: dict, result: str, text: str):
    W.STATE["log"].append({"at": time.time(), "text": text})
    W.STATE["history"] = [*W.STATE.get("history", []), {"at": time.time(), "id": a["id"], "result": result, "text": text}][-20:]


def _updatable() -> list[dict]:
    return [a for a in W.manifest()["apps"] if a["containers"] and a["stack"]]


def check_now() -> tuple[bool, str]:
    """The button: only looks (and downloads what's new), installs nothing."""
    if LOOK["now"] or NOW or newer.busy():
        return False, "It's busy already."

    def go():
        LOOK["now"] = True
        try:
            newer.look()
            for a in _updatable():
                look(a)
            if models.app():
                models.newest()
            control.program("look")
            W.STATE["checked"] = time.time()
            W.save()
        except Exception:
            traceback.print_exc()
        finally:
            LOOK["now"] = False
    threading.Thread(target=go, daemon=True).start()
    return True, "Checking. New versions are downloaded right away, so this can take a few minutes. The list fills itself."


def night(auto: bool):
    """Looks for updates; installs the ones that may go by themselves. One that failed is not tried again for a week."""
    W.STATE["checked"] = time.time()
    for _ in range(360):                           # the backup of tonight goes first; it reads the same files
        if W.run(["systemctl", "is-active", "homelab-backup.service"])[1].strip() != "activating":
            break
        time.sleep(30)
    if auto and any(a["id"] == "backup" for a in W.manifest()["apps"]):
        b = W.backup()
        if not b.get("ok") or time.time() - b.get("at", 0) > 26 * 3600:
            auto = False                           # only look: without a good backup nothing changes by itself
    for _ in range(120):                           # somebody is changing something with the wizard
        if not control.working():
            break
        time.sleep(30)
    for a in _updatable():
        u = W.STATE["updates"].setdefault(a["id"], {})
        if a["id"] in W.STATE.get("off", {}):
            continue
        try:
            if auto and by_itself(a):
                if time.time() - u.get("failed", 0) > 7 * 86400:
                    install(a["id"])
            elif look(a) and not u.get("told"):
                u["told"] = True
                W.tell(f"⬆️ There is an update for {a['title']}. Install it from the dashboard when it suits you.", kind="updates")
            if not u.get("ready"):
                u.pop("told", None)
        except Exception:
            traceback.print_exc()
    try:
        if models.app():
            models.newest()
        control.program("look")
    except Exception:
        traceback.print_exc()
    W.save()


def background(app_id: str):
    threading.Thread(target=install, args=(app_id,), daemon=True).start()


def _parts(v: str):
    m = re.match(r"^v?(\d+)\.(\d+)(?:\.(\d+))?", (v or "").strip())
    return tuple(int(x or 0) for x in m.groups()) if m else None


def notes(app_id: str) -> str:
    """What the makers wrote about the versions between the old and the new one, from their page on GitHub."""
    a = next((x for x in W.manifest()["apps"] if x["id"] == app_id), None)
    u = W.STATE["updates"].get(app_id, {})
    repo = (a or {}).get("notes", "")
    if not repo:
        return "The makers of this app don't publish notes I can read." + (f" Official page: {a['site']}" if a and a.get("site") else "")
    key = (repo, u.get("old"), u.get("new"))
    if key in _notes:
        return _notes[key]
    try:
        req = urllib.request.Request(f"https://api.github.com/repos/{repo}/releases?per_page=30", headers={"Accept": "application/vnd.github+json", "User-Agent": "server-update-check"})
        with urllib.request.urlopen(req, timeout=20) as r:
            rel = [x for x in json.loads(r.read()) if not x.get("prerelease") and not x.get("draft")]
    except (OSError, ValueError):
        return f"I can't reach the notes right now. They are here: https://github.com/{repo}/releases"
    lo, hi = _parts(u.get("old")), _parts(u.get("new"))
    pick = [x for x in rel if (v := _parts(x.get("tag_name", ""))) and (lo is None or v > lo) and (hi is None or v <= hi)] if lo or hi else []
    out = []
    for x in (pick or rel[:1])[:4]:
        body = re.sub(r"\n{3,}", "\n\n", re.sub(r"<!--.*?-->|<[^>]+>", "", x.get("body") or "", flags=re.S)).strip()
        out.append(f"## {x.get('name') or x.get('tag_name')}\n{body[:1500]}" + ("…" if len(body) > 1500 else ""))
    _notes[key] = "\n\n".join(out)[:7000] + f"\n\nAll notes: https://github.com/{repo}/releases"
    return _notes[key]


_vers: dict = {"at": 0.0, "by": {}}


def versions() -> dict[str, str]:
    """app -> the version that runs"""
    if time.time() - _vers["at"] > 60:
        apps = _updatable()
        names = [c for a in apps for c in a["containers"]]
        out = W.run(["docker", "inspect", "-f", "{{.Name}}|{{.Config.Image}}|" + LABELS, *names], 30)[1] if names else ""
        by = {}
        for x in out.splitlines():
            if x.count("|") == 4:
                n, image, *labels = x.strip().lstrip("/").split("|")
                tag = re.search(r":v?(\d+(?:\.\d+)*)[^:/]*$", image.split("@")[0])
                by[n] = _number(*labels), tag[1] if tag else ""
        ver = lambda a: next((by[c][0] for c in a["containers"] if c in by and by[c][0]), "") or (by.get(a["containers"][0], ("", ""))[1] if len(a["containers"]) == 1 else "")       # noqa: E731
        _vers.update(at=time.time(), by={a["id"]: models.version() if a["id"] == "ai" else ver(a) for a in apps})
    return _vers["by"]


def every() -> list[dict]:
    """Every app with its version, also when there's nothing to update."""
    v, off = versions(), W.STATE.get("off", {})
    return [{"id": a["id"], "title": a["title"], "version": v.get(a["id"], ""), "off": a["id"] in off, "ready": bool(W.STATE["updates"].get(a["id"], {}).get("ready")), "auto": by_itself(a), "why": a.get("updates_why") or "",
             "looked": W.STATE["updates"].get(a["id"], {}).get("looked")} for a in _updatable()]


def public() -> dict:
    """The Updates part of the dashboard."""
    items = []
    for a in _updatable():
        u = W.STATE["updates"].get(a["id"], {})
        if u.get("ready") or NOW.get("id") == a["id"]:
            auto = by_itself(a)
            bad = time.time() - u.get("failed", 0) < 7 * 86400
            items.append({"id": a["id"], "title": a["title"], "old": u.get("old"), "new": u.get("new"), "auto": auto and not bad, "failed": bad, "notes": bool(a.get("notes")),
                          "why": a.get("updates_why") or ("you chose to do updates yourself" if a["updates"] == "auto" else "this one is better done when you have a moment")})
    items.sort(key=lambda x: (x["auto"], x["title"]))
    return {"items": items, "checked": W.STATE.get("checked"), "checking": LOOK["now"], "busy": bool(NOW), "now": NOW.get("id"), "progress": progress(),
            "history": W.STATE.get("history", [])[-4:][::-1], "night": by_itself(), "all": every(),
            "errors": [{"title": a["title"], "text": e} for a in _updatable() if (e := W.STATE["updates"].get(a["id"], {}).get("error"))]}
