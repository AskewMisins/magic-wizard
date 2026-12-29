"""From answers to files: checks what was filled in, works out every setting, writes one folder per app."""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import time
from pathlib import Path
from urllib.parse import unquote

from . import common as C
from . import system as S
from .modules import Catalog
from .runner import root

COMMON_KEYS = ("TZ", "PUID", "PGID", "APPS", "BIND", "HOST_NAME", "LAN_SUBNET")


OWN = "compose.override.yml"              # the owner's own changes to an app; Docker's usual name for it


def _sum(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def env_line(k: str, v) -> str:
    """One line of a .env file, safe for any password (Docker reads $, #, quotes and backslashes in these files)."""
    v = str(v)
    if re.fullmatch(r"[A-Za-z0-9_./:@,+=%-]*", v):
        return f"{k}={v}"
    if "'" not in v and "\n" not in v and "\\" not in v:
        return f"{k}='{v}'"
    esc = v.replace("\\", "\\\\").replace('"', '\\"').replace("$", "\\$").replace("\n", "\\n")
    return f'{k}="{esc}"'


def read_env(path: Path) -> dict:
    out = {}
    try:
        text = path.read_text()
    except OSError:
        return out
    for line in text.splitlines():
        m = re.match(r"^([A-Za-z_][A-Za-z0-9_]*)=(.*)$", line)
        if not m:
            continue
        k, v = m.groups()
        if len(v) > 1 and v[0] == v[-1] == "'":
            v = v[1:-1]
        elif len(v) > 1 and v[0] == v[-1] == '"':
            v = re.sub(r"\\(.)", lambda x: {"n": "\n"}.get(x.group(1), x.group(1)), v[1:-1])
        out[k] = v
    return out


def start_answers(cat: Catalog, look: dict, saved: dict | None = None) -> dict:
    """The answers to begin with: what was saved, what an add-on pack wants, and what fits this computer."""
    if (saved or {}).get("apps"):
        return saved
    d = cat.defaults
    a = {"tz": look["tz"], "owner": {}, "reach": {"lan": True, "tailscale": True}, "folders": {},
         "system": {"memory": True, "watchdog": True, "updates": True}, "apps": {}}
    a = C.deep_merge(a, {k: v for k, v in d.items() if k != "apps"})
    big = next((x for x in look["drives"] if x["mount"] and not x["system"] and x["good"]), None)
    a["folders"].setdefault("_main", big["mount"] if big else str(C.WORK / "files"))
    other = next((x for x in look["drives"] if x["mount"] and not x["system"] and x["good"]
                  and not a["folders"]["_main"].startswith(x["mount"])), None)
    a["folders"].setdefault("appdata", other["mount"] + "/Apps" if other else str(C.WORK / "apps"))
    if other and not look["containers"]:
        a["system"].setdefault("docker_root", other["mount"] + "/docker-engine")
    for i, m in cat.modules.items():
        if i in d["apps"] if "apps" in d else m.get("default"):
            a["apps"][i] = {"mode": "install", "gpu": best_gpu(m, look), **((d.get("apps") or {}).get(i) or {})}
    return a


def best_gpu(m, look: dict) -> str:
    """The graphics card when the app can use the one that's there, also when its driver still has to be installed."""
    k = look["gpu"]["kind"]
    return k if k in (m.get("gpu") or {}) else "cpu"


class Plan:
    def __init__(self, cat: Catalog, answers: dict, secrets: dict | None = None):
        self.cat, self.a, self.secrets = cat, answers, secrets or {}
        self.apps: dict = answers.get("apps") or {}
        picked = [i for i, x in self.apps.items() if x.get("mode") in ("install", "self") and i in cat.modules]
        self.ids = cat.order(picked)
        for i in self.ids:                       # things that came along because another app needs them
            self.apps.setdefault(i, {}).setdefault("mode", "install")
            if self.apps[i].get("mode") not in ("install", "self"):
                self.apps[i]["mode"] = "install"
        self.install = [i for i in self.ids if self.apps[i]["mode"] == "install"]
        self.reach = answers.get("reach") or {}
        self.ts: dict = {}
        self.lan = S.lan()
        self._gen: dict = {}
        self._models: dict = {}
        for v in self.secrets.values():
            C.remember_secret(v)

    # ── places ──
    def dir(self, key: str) -> str:
        d = (self.a.get("folders") or {}).get(key)
        if not d:
            f = self.cat.folders[key]
            d = f"{(self.a.get('folders') or {}).get('_main') or C.WORK / 'files'}/{f['name']}"
        return os.path.normpath(os.path.expanduser(d))

    @property
    def appdata(self) -> str:
        return os.path.normpath((self.a.get("folders") or {}).get("appdata") or str(C.WORK / "apps"))

    def used_dirs(self) -> list[str]:
        """The kinds of files the picked apps work with, in the order of folders.json."""
        use = {d for i in self.install for d in self.cat.modules[i].get("dirs") or []}
        return [k for k in self.cat.folders if k in use]

    # ── addresses ──
    def port(self, mid: str, n: int = 0) -> int:
        p = (self.cat.modules[mid].get("ports") or [{}])[n]
        k, d = p.get("env", "PORT"), C.STACKS / mid
        now = read_env(d / ".env").get(k) if (d / ".on").exists() else ""       # one that runs keeps the door it has
        return int((self.apps.get(mid, {}).get("ports") or {}).get(k) or now or p.get("default") or 0)

    def bind(self, mid: str) -> str:
        m = self.cat.modules[mid]
        forced = m.get("bind")
        if forced:
            return forced
        return "0.0.0.0" if self.reach.get("lan") and not m.get("private") else "127.0.0.1"

    def local_url(self, mid: str) -> str:
        """How the wizard itself reaches the app on this computer."""
        x = self.apps.get(mid, {})
        if x.get("mode") == "self" and x.get("self_url"):
            return x["self_url"].rstrip("/")
        return f"http://127.0.0.1:{self.port(mid)}" if self.port(mid) else ""

    def url(self, mid: str) -> str:
        """The address a person uses."""
        m = self.cat.modules[mid]
        x = self.apps.get(mid, {})
        if x.get("mode") == "self":
            return x.get("self_url", "")
        ports = m.get("ports") or []
        if not ports:
            return ""
        path = ports[0].get("path", "")
        https = ports[0].get("https")
        if self.reach.get("tailscale") and self.ts.get("up") and self.ts.get("name") and https:
            return f"https://{self.ts['name']}{'' if https == 443 else f':{https}'}{path}"
        if self.bind(mid) == "0.0.0.0" and self.lan["ip"]:
            return f"http://{self.lan['ip']}:{self.port(mid)}{path}"
        return f"http://localhost:{self.port(mid)}{path}"

    def inside(self, mid: str) -> str:
        """How other containers reach an app. '' when it isn't there."""
        x = self.apps.get(mid, {})
        if mid not in self.ids:
            return ""
        if x.get("mode") == "self":
            return re.sub(r"//(localhost|127\.0\.0\.1)", "//host.docker.internal", x.get("self_url") or "").rstrip("/")
        return self.cat.modules[mid].get("inside") or ""

    # ── settings ──
    def rows(self, mid: str, key: str) -> list[dict]:
        """A list setting (like cameras) with its passwords filled in."""
        s = next(x for x in self.cat.modules[mid].get("settings") if x["key"] == key)
        old = read_env(C.STACKS / mid / ".env")
        out = []
        for r in (self.apps.get(mid, {}).get("settings") or {}).get(key) or []:
            r = dict(r)
            for f in s["fields"]:
                if f["type"] == "secret":
                    kept = old.get(self.row_env(s, r, f)) or ""
                    if f.get("saved_as") == "address":      # written the way an address wants it; without this, @ would be rewritten at every run
                        kept = unquote(kept)
                    r[f["key"]] = self.secrets.get(f"{mid}.{key}.{r.get('id')}.{f['key']}") or kept
                    C.remember_secret(r[f["key"]])
            out.append(r)
        return out

    @staticmethod
    def row_env(s: dict, row: dict, f: dict) -> str:
        return f"{s['prefix']}_{C.slug(row.get('name') or 'x')}_{f['key']}".upper()

    def gpu(self, mid: str) -> str:
        """Which build of an app: 'nvidia', 'dri' or 'cpu'."""
        g = self.apps.get(mid, {}).get("gpu") or "cpu"
        return g if g in (self.cat.modules[mid].get("gpu") or {}) else "cpu"

    def fill(self, text, mid: str = ""):
        """Replaces {placeholders} in a module's text."""
        if isinstance(text, list):
            return [self.fill(x, mid) for x in text]
        if isinstance(text, dict):
            return {k: self.fill(v, mid) for k, v in text.items()}
        if not isinstance(text, str):
            return text
        owner = self.a.get("owner") or {}

        def one(m):
            k, _, arg = m.group(1).partition(":")
            if k == "dir":
                return self.dir(arg)
            if k == "url":
                return self.url(arg or mid)
            if k == "local":
                return self.local_url(arg or mid)
            if k == "port":
                return str(self.port(arg or mid))
            if k == "set":
                other, _, key = arg.partition(".")
                return str(self.setting(other, key))
            if k == "inside":
                return self.inside(arg)
            if k == "random":
                return C.random_text(int(arg or 40))
            if k == "render_gid":
                node = next(iter(sorted(Path("/dev/dri").glob("renderD*"))), None)
                return str(node.stat().st_gid) if node else str(os.getgid())
            if k == "half_cpus":
                return str(max(1, (os.cpu_count() or 2) // 2))
            simple = {"apps": self.appdata, "tz": self.a.get("tz") or "UTC", "uid": str(os.getuid()), "gid": str(os.getgid()),
                      "user": C.me().pw_name, "home": C.me().pw_dir, "host": self.lan["host"], "lan_ip": self.lan["ip"],
                      "lan_net": self.lan["net"], "work": str(C.WORK), "stack": str(C.STACKS / mid), "id": mid,
                      "ts_name": self.ts.get("name", ""), "ts_ip": self.ts.get("ip", ""), "bind": self.bind(mid) if mid else "",
                      "owner_name": owner.get("name", ""), "owner_email": owner.get("email") or f"{C.slug(owner.get('name') or 'me')}@home.lan",
                      "owner_password": self.secrets.get("owner.password", "")}
            return simple.get(k, m.group(0))
        return re.sub(r"\{([a-z_]+(?::[A-Za-z0-9_.\-]+)?)\}", one, text)

    def setting(self, mid: str, key: str):
        """The value of one setting: typed now > saved before > made up once > default."""
        m = self.cat.modules[mid]
        d = next((s for s in m.get("settings") or [] if s["key"] == key), None)
        old = read_env(C.STACKS / mid / ".env")
        if d is None:
            return old.get(key, "")
        typed = (self.apps.get(mid, {}).get("settings") or {}).get(key)
        if d["type"] in ("secret", "telegram_token", "password"):
            typed = self.secrets.get(f"{mid}.{key}") or None
        if typed is None and d["type"] != "list" and key in old:
            typed = old[key]
        if d["type"] == "made":              # a key the app made itself, saved by its hooks
            C.remember_secret(old.get(key, ""))
            return old.get(key, "")
        if d["type"] == "generated":
            typed = old.get(key) or self._gen.get((mid, key)) or self.secrets.get(f"{mid}.{key}")
            if not typed:
                typed = C.random_text(d.get("length", 40))
            self._gen[(mid, key)] = typed
            C.remember_secret(typed)
        if typed is None:
            typed = self.fill(d.get("default", ""), mid)
        if d["type"] == "model":
            if typed == "auto" and old.get(key):       # chosen in an earlier run: more apps don't bring another download by themselves
                return old[key]
            if typed == "auto":              # what fits this computer, next to the other apps
                if mid not in self._models:
                    from . import fit
                    self._models[mid] = fit.fits.recommend(fit.room(self))
                return self._models[mid]
            return re.sub(r"\s.*", "", str(typed))
        if d["type"] == "bool":
            yes = typed in (True, "true", "1", "yes")
            return "true" if yes else "false"
        if d["type"] in ("secret", "telegram_token", "password"):
            C.remember_secret(typed)
        return typed

    # ── checks ──
    def errors(self) -> list[dict]:
        """Everything that still has to be fixed, as [{app, key, text}]."""
        bad = []

        def say(app, key, text):
            bad.append({"app": app, "key": key, "text": text})
        if not self.install:
            say("", "apps", "Pick at least one app to install.")
        owner = self.a.get("owner") or {}
        if any(self.cat.modules[i].get("account") for i in self.install):
            if not re.fullmatch(r"[A-Za-z][A-Za-z0-9._-]{1,30}", owner.get("name") or ""):
                say("", "owner.name", "Pick a login name: letters and numbers, no spaces, at least 2 characters.")
            if len(self.secrets.get("owner.password") or "") < 12 and not C.UPDATING:
                say("", "owner.password", "The password needs at least 12 characters.")
            if owner.get("email") and not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", owner["email"]):
                say("", "owner.email", "That doesn't look like an e-mail address.")
        dirs = {k: self.dir(k) for k in self.used_dirs()}
        for k, d in {"appdata": self.appdata, **dirs}.items():
            label = self.cat.folders[k]["label"]
            if not d.startswith("/") or len(Path(d).parts) < 3 or re.match(r"^/(etc|usr|bin|sbin|boot|dev|proc|sys|run|lib)(/|$)", d):
                say("", f"folder.{k}", f"{label}: pick a folder of its own, like /media/you/drive/{self.cat.folders[k]['name']}.")
            elif re.search(r"[:$\n\"'\\]", d):
                say("", f"folder.{k}", f"{label}: the folder name can't have : $ quotes or backslashes in it.")
            else:
                on = S.mount_of(d)
                if on == "/" and re.match(r"^/(media|mnt)/", d):
                    say("", f"folder.{k}", f"{label}: {d} isn't on a connected drive. Connect the drive first, or pick another place.")
                elif re.match(r"^/(media|mnt|run/media)/", on) and not S.fixed(on):
                    say("", f"folder.{k}", f"{label}: the drive at {on} is only open for now. After a restart it isn't there. Connect it first, with the button at that drive.")
        same = {}
        for k, d in dirs.items():
            if d in same:
                say("", f"folder.{k}", f"{self.cat.folders[k]['label']} and {self.cat.folders[same[d]]['label']} can't be the same folder.")
            same[d] = k
        for k, d in dirs.items():
            for k2, d2 in dirs.items():
                if k != k2 and d2.startswith(d + "/") and not self.cat.folders[k].get("holds_others"):
                    say("", f"folder.{k2}", f"{self.cat.folders[k2]['label']} can't be inside {self.cat.folders[k]['label']}.")
        used: dict[int, str] = {}
        for i in self.ids:
            m = self.cat.modules[i]
            x = self.apps[i]
            if x["mode"] == "self":
                if m.get("ports") and not re.match(r"^https?://", x.get("self_url") or ""):
                    say(i, "self_url", f"{m.title}: fill in its address (like http://localhost:8096), or press Find it.")
                continue
            for n in m.get("needs") or []:
                if self.apps.get(n, {}).get("mode") == "self" and not self.cat.modules[n].get("self", {}).get("ok_for_others"):
                    say(n, "mode", f"{m.title} only works with the {self.cat.modules[n].title} this wizard installs.")
            for n, p in enumerate(m.get("ports") or []):
                num = self.port(i, n)
                if num in used:
                    say(i, "ports", f"{m.title} and {self.cat.modules[used[num]].title} both want port {num}.")
                used[num] = i
            for s in m.get("settings") or []:
                v = self.setting(i, s["key"])
                if s["type"] == "list":
                    rows = self.rows(i, s["key"])
                    names = [C.slug(r.get("name") or "") for r in rows]
                    if len(set(names)) != len(names):
                        say(i, s["key"], f"{m.title}: give every {s.get('one', 'entry')} its own name.")
                    for row in rows:
                        for f in s["fields"]:
                            if f.get("required") and not row.get(f["key"]) and all(row.get(k) in x for k, x in (f.get("when") or {}).items()):
                                say(i, s["key"], f"{m.title}: {s.get('one', 'entry')} '{row.get('name') or '?'}' is missing its {f['label'].lower()}.")
                    if s.get("required") and not rows:
                        say(i, s["key"], f"{m.title}: add at least one {s.get('one', 'entry')}.")
                    continue
                if s.get("required") and str(v).strip() == "" and self._shown(i, s):
                    say(i, s["key"], f"{m.title}: {s['label']} is still empty.")
                elif v and s.get("pattern") and not re.fullmatch(s["pattern"], str(v)):
                    say(i, s["key"], f"{m.title}: {s.get('pattern_help') or s['label'] + ' does not look right.'}")
            for h in m.hooks():
                if hasattr(h, "check"):
                    for key, text in h.check(self) or []:
                        say(i, key, text)
        return bad

    def _shown(self, mid: str, s: dict) -> bool:
        w = s.get("when")
        if s.get("for_files") and not set(s["for_files"]) & set(self.used_dirs()):        # nobody makes such files here
            return False
        return not w or all(str(self.setting(mid, k)) == str(v) for k, v in w.items())

    def has_model(self, name: str) -> bool:
        """Is it here already? Then it needs no more room."""
        path, _, tag = name.partition(":")
        path = path if "/" in path else "library/" + path
        return any(Path(self.appdata).glob(f"ai/ollama/models/manifests/*/{path}/{tag or 'latest'}"))

    def leaving(self) -> list[str]:
        """Apps an earlier run installed that aren't chosen any more. The ones that need others go first."""
        return [i for i in reversed(list(self.cat.modules)) if i not in self.install and (C.STACKS / i / ".on").exists()]

    def warnings(self, ram: int, taken: set[int], conts: list[dict]) -> list[str]:
        """Things that are allowed but worth knowing. With a ! in front: this can't be installed like that (self.blocked says which apps)."""
        out, self.blocked, self.moved = [], set(), {}
        need = sum(self.cat.modules[i].get("ram_mb", 0) for i in self.install)
        if need > ram - 1500:
            out.append(f"Together these apps can use about {need / 1024:.0f} GB of memory; this computer has {ram / 1024:.0f} GB. "
                       "They don't all peak at once, so it can work, but if it gets slow, switch a few off.")
        mine = {c["name"] for c in conts if c["ours"]}
        our_ports = {int(p) for c in conts if c["ours"] for p in re.findall(r":(\d+)->", c["ports"])}
        for i, m in self.cat.modules.items():             # parts that run outside Docker, put there by an earlier run
            if m.host:
                our_ports |= {int(v) for x in m.get("ports") or [] if (v := read_env(C.STACKS / i / ".env").get(x["env"], "")).isdigit()}
        for i in self.install:
            foreign = any(x["name"] in self.container_names(i) and x["name"] not in mine for x in conts)      # said below
            if C.UPDATING and (C.STACKS / i / ".env").exists():      # it has its address already, and everybody's bookmarks and phones know it
                continue
            for n in range(len(self.cat.modules[i].get("ports") or [])):
                p = self.port(i, n)
                if p in taken and p not in our_ports and not foreign:
                    used = {self.port(x, y) for x in self.install for y in range(len(self.cat.modules[x].get("ports") or []))}
                    new = next(x for x in range(p + 1, 65000) if x not in taken and x not in used)
                    k = self.cat.modules[i].get("ports")[n].get("env", "PORT")
                    self.apps[i].setdefault("ports", {})[k] = new
                    self.moved.setdefault(i, {})[k] = new
                    out.append(f"Port {p} is already used by something else on this computer, so {self.cat.modules[i].title} gets {new}.")
            for p in self.cat.modules[i].get("fixed_ports") or []:
                if isinstance(p, dict):                       # only with that setting on
                    if self.setting(i, p["if"]) != "true":
                        continue
                    p = p["port"]
                if p in taken and p not in our_ports and not foreign:
                    self.blocked.add(i)
                    out.append(f"!{self.cat.modules[i].title} needs port {p}, and something else on this computer uses it. Stop that first, or leave this app out.")
            theirs = [x["name"] for x in conts if x.get("project") == self.project(i) and not x["ours"]]
            if theirs:
                self.blocked.add(i)
                out.append(f"!Docker already has a group called '{self.project(i)}' that this wizard didn't make ({', '.join(theirs[:3])}). {self.cat.modules[i].title} "
                           "would take its place, so it can't be installed.")
            there = [c for c in self.container_names(i) if any(x["name"] == c for x in conts) and c not in mine]
            if there:
                self.blocked.add(i)
                out.append(f"!There is already a container called '{there[0]}' that this wizard didn't make. {self.cat.modules[i].title} "
                           "can't be installed next to it: pick \"I'll do it myself\" for this app and point at the one you have.")
        for i in self.install:
            old = read_env(C.STACKS / i / ".env")
            m = self.cat.modules[i]
            if not (C.STACKS / i / ".on").exists():
                continue
            for was, now, must, name in [(f"{old.get('APPS')}/{i}", f"{self.appdata}/{i}", True, "Its data is")] + [
                    (old.get("DIR_" + k.upper(), ""), self.dir(k), k in ("photos", "documents"), f"{self.cat.folders[k]['label']}: the files are") for k in m.get("dirs") or []]:
                if was != now and _filled(was) and not _filled(now):
                    if must:
                        self.blocked.add(i)
                    out.append(("!" if must else "") + f"{m.title} would start empty. {name} still in {was}, and you now chose {now}. The wizard doesn't move files. "
                               "Move that folder there first, or choose the old place again.")
        for i in self.install if not C.UPDATING else []:
            for s in self.cat.modules[i].get("settings") or []:
                if s["type"] == "model" and (self.apps.get(i, {}).get("settings") or {}).get(s["key"]):       # only one that was picked by hand can be too big
                    from . import fit
                    out += fit.warnings(self, self.setting(i, s["key"]), self.cat.modules[i].title, self.appdata)
        off = [self.cat.modules[i].title for i in self.leaving()]
        if off:
            one = len(off) == 1
            out.append(f"You had {off[0] if one else ', '.join(off[:-1]) + ' and ' + off[-1]}. " + (
                "It isn't ticked now, so it will be switched off. Its files and settings stay; tick it again later to get it back." if one else
                "They aren't ticked now, so they will be switched off. Their files and settings stay; tick them again later to get them back."))
        slow = [self.cat.folders[k]["label"] for k in self.used_dirs() if S.mount_of(self.dir(k)) == "/"]
        if slow and any(d["mount"] and not d["system"] for d in S.drives()):
            out.append(f"On the system drive: {', '.join(slow)}. That drive fills up fastest; a big drive is a better place.")
        return out

    def project(self, mid: str) -> str:
        """What Docker calls the group of containers of one app. Not just 'paperless': somebody's own folder can have that name, and then Docker sees
        their containers as leftovers of ours. An app that runs keeps the name it has."""
        d = C.STACKS / mid
        return ((d / ".on").exists() and read_env(d / ".env").get("COMPOSE_PROJECT_NAME")) or f"homelab-{mid}"

    def container_names(self, mid: str) -> list[str]:
        f = self.cat.modules[mid].file("compose.yml")
        return re.findall(r"^\s*container_name:\s*\"?([\w.-]+)", f.read_text(), re.M) if f else []

    # ── writing ──
    def env(self, mid: str) -> dict:
        m = self.cat.modules[mid]
        e = {"TZ": self.a.get("tz") or "UTC", "PUID": os.getuid(), "PGID": os.getgid(), "APPS": self.appdata, "BIND": self.bind(mid),
             "HOST_NAME": self.lan["host"], "LAN_SUBNET": self.lan["net"]}
        for d in m.get("dirs") or []:
            e["DIR_" + d.upper()] = self.dir(d)
        for n, p in enumerate(m.get("ports") or []):
            e[p.get("env", "PORT")] = self.port(mid, n)
        for s in m.get("settings") or []:
            if s["type"] != "list":
                e[s["key"]] = self.setting(mid, s["key"])
                continue
            for r in self.rows(mid, s["key"]):
                for f in s["fields"]:
                    if f.get("env"):
                        e[self.row_env(s, r, f)] = r.get(f["key"], "")
        for k, v in (m.get("env") or {}).items():
            e[k] = self.fill(v, mid)
            if "{owner_password}" in str(v) and not self.secrets.get("owner.password"):      # nobody typed it this time: never put an empty one over it
                e[k] = read_env(C.STACKS / mid / ".env").get(k, "")
        for h in m.hooks():
            if hasattr(h, "env"):
                e.update(h.env(self, e) or {})
        return e

    def mount_roots(self, keys: list[str]) -> list[str]:
        """Folders that have to be ONE mount per drive, so files can be moved between them instantly instead of copied."""
        by: dict[str, list[str]] = {}
        for k in keys:
            by.setdefault(S.mount_of(self.dir(k)), []).append(self.dir(k))
        out = []
        for ds in by.values():
            top = os.path.commonpath(ds) if len(ds) > 1 else ds[0]
            out += [top] if len(Path(top).parts) > 3 or top == S.mount_of(top) and top != "/" else ds
        return sorted(set(out))

    def compose_files(self, mid: str) -> list[tuple[str, str]]:
        """[(file name, text)] in the order Docker has to read them."""
        m = self.cat.modules[mid]
        out = [("compose.yml", m.file("compose.yml").read_text())]
        g = (m.get("gpu") or {}).get(self.gpu(mid)) or {}
        if g.get("compose"):
            out.append((g["compose"], m.file(g["compose"]).read_text()))
        for h in m.hooks():
            for name in h.extra_compose(self) if hasattr(h, "extra_compose") else []:
                out.append((name, m.file(name).read_text()))
        for f in m.folders[1:]:
            for x in sorted(f.glob("compose.extra*.yml")):
                out.append((x.name, x.read_text()))
        mr = m.get("mount_roots")
        if mr:
            keys = [k for k in self.used_dirs() if k != "backups"] if mr["dirs"] == "*" else mr["dirs"]
            vols = [f"{d}:{d}{':ro' if mr.get('read_only') else ''}" for d in self.mount_roots(keys)]
            out.append(("compose.folders.yml", json.dumps({"services": {mr["service"]: {"volumes": vols}}}, indent=2) + "\n"))
        return out

    def write(self, mid: str) -> list[str]:
        """Writes one app's folder. Existing passwords and keys are kept, always. Returns what the owner should know.
        compose.override.yml and extra lines in .env are the owner's own; a file of ours that was changed is set aside first."""
        notes: list[str] = []
        m = self.cat.modules[mid]
        d = C.STACKS / mid
        d.mkdir(parents=True, exist_ok=True)
        env = self.env(mid)
        made = {"files": {}, "keys": [], **C.read_json(d / ".made", {})}
        if not m.host:
            files = self.compose_files(mid)
            env["COMPOSE_PROJECT_NAME"] = self.project(mid)
            env["COMPOSE_FILE"] = ":".join(n for n, _ in files)
            if (d / OWN).exists():
                env["COMPOSE_FILE"] += ":" + OWN
            for n, text in files:
                now = (d / n).read_text() if (d / n).exists() else None
                if n in made["files"] and now not in (None, text) and made["files"][n] != _sum(now):
                    aside = f"{n}.yours-{time.strftime('%Y-%m-%d-%H%M')}"
                    (d / aside).write_text(now)
                    notes.append(f"You had changed {n}. The wizard wrote its own again and kept yours as {d / aside}. Put your changes in {OWN} next to it: "
                                 "the wizard never touches that file, and it always counts.")
                (d / n).write_text(text)
            made["files"] = {n: _sum(text) for n, text in files}
            for n in m.get("files") or []:
                (d / n).write_bytes(m.file(n).read_bytes())
            for old in d.glob("compose*.yml"):
                if old.name not in {n for n, _ in files} | {OWN}:
                    old.unlink()
        yours = {k: v for k, v in read_env(d / ".env").items() if made["keys"] and k not in made["keys"] and k not in env}
        made["keys"] = sorted(env)
        lines = ["# Written by the homelab wizard. Only you can read this file: it can hold passwords and keys."]
        lines += [env_line(k, v) for k, v in env.items()]
        if yours:
            lines += ["# Your own lines"] + [env_line(k, v) for k, v in yours.items()]
        C.write_private(d / ".env", "\n".join(lines) + "\n")
        C.write_private(d / ".made", json.dumps(made))
        for f in m.folders:                          # program code that belongs to the app
            if (f / "src").is_dir():
                shutil.copytree(f / "src", d / "src", dirs_exist_ok=True, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        for p in self.fill(m.get("make") or [], mid):
            make_dir(p)
        for k in m.get("dirs") or []:
            make_dir(self.dir(k))
        return notes


def _filled(path: str) -> bool:
    try:
        return path.startswith("/") and any(Path(path).iterdir())
    except PermissionError:
        return True                                # closed to us, so there is something
    except OSError:
        return False


def make_dir(path: str):
    """Makes a folder that belongs to this user, also on a drive whose top level belongs to the administrator."""
    p = Path(path)
    if p.is_dir():
        return
    try:
        p.mkdir(parents=True, exist_ok=True)
        return
    except PermissionError:
        pass
    there = lambda x: root(["test", "-e", str(x)])[0] == 0          # asked as administrator: a closed folder looks missing to us     # noqa: E731
    if there(p):
        return                                     # it has files of somebody else: their owner stays
    first = p
    while not there(first.parent):
        first = first.parent
    root(["mkdir", "-p", str(p)])
    root(["chown", "-R", f"{os.getuid()}:{os.getgid()}", str(first)])
