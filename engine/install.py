"""Doing it: one step after the other, with live progress. Safe to run again after a stop, a restart or a failure."""
from __future__ import annotations

import json
import re
import threading
import time
import traceback
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from . import common as C
from . import comeback, handoff, host
from . import system as S
from .modules import Catalog
from .plan import Plan
from .runner import Failed, docker


def why(log: str) -> str:
    """The lines that tell what's wrong. The last lines of a log often only say that it stops. Lines about passwords never go on the screen."""
    lines = [re.sub(r"\x1b\[[0-9;]*m|^\[?\d{4}-\d\d-\d\d[T ][\d:.,]+Z?\]?\s*", "", x).strip() for x in log.splitlines()]
    lines = [x for x in lines if len(x) > 15 and not re.search(r"passw|secret|token|api.?key", x, re.I)]
    told = [x for x in lines if re.search(r"error|cannot|can't|could not|failed|fatal|hint|denied|refused|no space|invalid|unsupported", x, re.I) and not re.search(r"s6-|rc\.init", x)]
    return " / ".join(x[:220] for x in list(dict.fromkeys(told or lines))[-3:]) or "nothing"


class Paused(Exception):
    pass


class Skipped(Exception):
    pass


class App:
    """What an app's hooks.py gets to work with."""

    def __init__(self, job: "Job", mid: str):
        self.job, self.plan, self.id = job, job.plan, mid
        self.module = job.plan.cat.modules[mid]
        self.stack = C.STACKS / mid
        self.env = job.plan.env(mid)
        self.url = job.plan.local_url(mid)
        self.appdata = Path(job.plan.appdata)
        o = job.plan.a.get("owner") or {}
        self.owner = {"name": o.get("name", ""), "password": job.plan.secrets.get("owner.password", ""),
                      "email": job.plan.fill("{owner_email}")}
        self.say = job.say
        self.log = C.log

    def has(self, mid: str) -> bool:
        return mid in self.plan.ids

    def note(self, text: str):
        """Something the person should read on the last page."""
        self.job.notes.setdefault(self.id, [])
        if text not in self.job.notes[self.id]:
            self.job.notes[self.id].append(text)

    def save(self, key: str, value: str):
        """Keeps a key the app made (shown to nobody, only in the app's .env)."""
        C.remember_secret(value)
        env = self.plan_env()
        env[key] = value
        from .plan import env_line
        made = C.read_json(self.stack / ".made", {})
        if key not in made.get("keys", [key]):         # one of ours, not a line somebody added
            C.write_private(self.stack / ".made", json.dumps({**made, "keys": sorted([*made["keys"], key])}))
        C.write_private(self.stack / ".env", "\n".join(["# Written by the homelab wizard. Only you can read this file: it can hold "
                                                         "passwords and keys."] + [env_line(k, v) for k, v in env.items()]) + "\n")

    def plan_env(self) -> dict:
        from .plan import read_env
        return read_env(self.stack / ".env")

    def http(self, method: str, url: str, body=None, headers: dict | None = None, form: dict | None = None, timeout: float = 30,
             raw: bool = False):
        """-> (status, answer). Answers are JSON when they look like it. Status 0 = no connection."""
        if url.startswith("/"):
            url = self.url + url
        h = dict(headers or {})
        data = None
        if form is not None:
            data = urllib.parse.urlencode(form).encode()
        elif body is not None:
            data = json.dumps(body).encode()
            h.setdefault("Content-Type", "application/json")
        req = urllib.request.Request(url, data=data, method=method, headers=h)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                code, text, self.last_headers = r.status, r.read(), dict(r.headers)
        except urllib.error.HTTPError as e:
            code, text, self.last_headers = e.code, e.read(), dict(e.headers)
        except (OSError, ValueError) as e:
            return 0, str(e)
        if raw:
            return code, text
        try:
            return code, json.loads(text) if text else None
        except ValueError:
            return code, text.decode(errors="replace")

    def wait_http(self, path: str, seconds: int = 180, ok=lambda code, ans: 200 <= code < 500):
        """Waits until a page answers. On a slow drive the first start of an app can take long; one that keeps stopping is noticed sooner."""
        last = [0, ""]

        def good():
            last[:] = self.http("GET", path, timeout=10)
            return ok(*last)
        if self.wait_until(good, seconds):
            return last[1]
        raise Failed(f"{self.module.title} started, but its page doesn't answer. Last answer: {last[0]} {str(last[1])[:150]}")

    def wait_until(self, good, seconds: int = 180, service: str = "") -> bool:
        """Waits until good() is true. Past the time it goes on as long as the app keeps writing in its log: building its first database can take
        ten minutes on a slow drive. Half an hour is the most, unless `seconds` is more."""
        svc = [service] if service else []
        start = moved = time.time()
        log, stopped = "", 0
        while (now := time.time()) - start < seconds or (now - moved < 60 and now - start < 1800):
            if good():
                return True
            if now - start > 60 and not self.module.host:
                code, said = self.compose("ps", "-a", "--format", "{{.State}}", *svc)
                states = said.split() if code == 0 else []
                stopped = stopped + 1 if "restarting" in states or "exited" in states or "dead" in states else 0
                if stopped >= 10:
                    raise Failed(f"{self.module.title} keeps stopping. What it said: " + why(self.compose("logs", "--no-log-prefix", "--tail", "60", *svc)[1]))
                if (new := self.compose("logs", "--timestamps", "--tail", "2", *svc)[1]) != log:
                    log, moved = new, time.time()
            if now - start > 120:
                self.job.detail("still getting ready, the first start can take a while")
            time.sleep(2 if now - start < 120 else 6)
        return False

    def docker(self, *a, **kw):
        return docker(*a, **kw)

    def compose(self, *a, **kw):
        return docker("compose", "--project-directory", str(self.stack), *a, cwd=self.stack, **kw)

    def restart(self, service: str = ""):
        code, out = self.compose("up", "-d", "--force-recreate", *([service] if service else []), timeout=300)
        if code:
            raise Failed(out.strip()[-400:])


class Steps:
    """A list of steps that runs in the background, reports what it's doing, and can stop and go on later."""

    def __init__(self):
        self.steps: list[dict] = []
        self.notes: dict[str, list[str]] = {}
        self.state = "ready"                   # ready, running, done, failed, paused
        self.message = ""
        self.way = ""                          # the add-on way it began with, if any; its answers are in self.v
        self.cur: dict = {}
        self.gpu = S.gpu_state()
        self.cards: dict[str, dict] = {}       # for the last page
        self._go: dict = {}
        self._todo: list = []
        self._thread: threading.Thread | None = None

    # ── what the steps use to talk ──
    def say(self, text: str):
        self.cur["text"] = C.mask(str(text))
        self.cur["detail"] = ""
        C.log(f"[{self.cur.get('id')}] {text}")

    def detail(self, line: str):
        line = re.sub(r"\x1b\[[0-9;]*m", "", line).strip()
        if line:
            self.cur["detail"] = C.mask(line)[-160:]
            if not re.match(r"[0-9a-f]{12} (Extracting|Downloading|Waiting|Verifying|Pulling fs)|Pulling fs layer", line):    # counting, tens of thousands of lines
                C.log("    " + line)

    def pulling(self):
        """Docker counts every layer apart, with a code for a name. People want to know how much has come in."""
        got, unit = {}, {"B": 1, "kB": 1e3, "MB": 1e6, "GB": 1e9}

        def line(s: str):
            self.detail(s)
            m = re.search(r"([0-9a-f]{12}) (Downloading|Download complete|Extracting|Pull complete)(?: ([\d.]+)(B|kB|MB|GB)\b)?", s)
            if m:
                k, what, n, u = m.groups()
                if what == "Downloading" and n:
                    got[k] = (max(got.get(k, (0, 0))[0], float(n) * unit[u]), 1)
                elif what != "Downloading":
                    got[k] = (got.get(k, (0, 0))[0], 0)
                size = sum(b for b, _ in got.values())
                size = f"{size / 1e9:.1f} GB" if size >= 1e9 else f"{size / 1e6:.0f} MB"
                self.cur["detail"] = f"{size} downloaded" + ("" if any(busy for _, busy in got.values()) else ", unpacking")
        return line

    def link(self, url: str, label: str):
        self.cur["link"] = {"url": url, "label": label} if url else None

    def skip(self, why: str):
        raise Skipped(why)

    def pause(self, why: str):
        raise Paused(why)

    # ── the last page ──
    def closing(self) -> list[tuple[str, dict, object]]:
        """What still deserves attention when all is done: (id, what to show, what its button does)."""
        return []

    def _close(self):
        try:
            for cid, card, go in self.closing():
                old = self.cards.get(cid, {})
                self.cards[cid] = {**card, "id": cid, "state": old.get("state", ""), "text": old.get("text", "")}
                self._go[cid] = go
        except Exception:
            C.log(traceback.format_exc())

    def press(self, cid: str):
        """The button of such a card. Runs in the background; the page keeps asking how it is."""
        card, go = self.cards[cid], self._go.get(cid)
        if not go or card["state"] == "busy":
            return None
        card.update(state="busy", text="")

        def run_it():
            try:
                card.update(state="ok", text=C.mask(go()))
            except Exception as e:
                C.log(traceback.format_exc())
                card.update(state="fail", text=C.mask(str(e)))
        t = threading.Thread(target=run_it, daemon=True)
        t.start()
        return t

    # ── the list ──
    def step(self, sid: str, title: str, fn, app: str = "", must: bool = True):
        self.steps.append({"id": sid, "title": title, "app": app, "status": "wait", "text": "", "detail": "", "link": None, "must": must})
        self._todo.append(fn)

    # ── running ──
    def start(self):
        if self._thread and self._thread.is_alive():
            return
        self.state, self.message = "running", ""
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def wait(self):
        while self._thread and self._thread.is_alive():
            self._thread.join(0.5)
        return self.state

    def _run(self):
        try:
            self._work()
        except Exception as e:                     # not a step that failed, but the wizard itself: say so instead of "Installing" for ever
            C.log(traceback.format_exc())
            full = getattr(e, "errno", 0) == 28 or S.free_bytes(str(C.STATE_DIR)) < 50e6
            self.state, self.message = "failed", ("The system drive is full. Make some room, then press Try again." if full else f"The wizard itself stopped: {C.mask(str(e))}")

    def _work(self):
        failed: set[str] = {s["app"] for s in self.steps if s["app"] and s["status"] == "fail"}
        fresh = False                              # an app was done in this round: what comes after the apps looks at all of them again
        for s, fn in zip(self.steps, self._todo):
            if s["status"] in ("ok", "skip") and (s["app"] or not fresh):
                continue
            fresh |= bool(s["app"])
            failed.discard(s["app"])
            self.cur = s
            s.update(status="run", text="", detail="", link=None, started=time.time())
            self._save()
            missing = self.missing(s["app"], failed) if s["app"] else []
            try:
                if missing:
                    raise Failed(f"Waits for {' and '.join(missing)}, which didn't start.")
                C.log(f"== {s['title']}")
                fn()
                s["status"] = "ok"
            except Skipped as e:
                s.update(status="skip", text=str(e))
            except Paused as e:
                s.update(status="pause", text=str(e))
                self.state, self.message = "paused", str(e)
                self._save()
                return
            except Exception as e:
                text = str(e) if isinstance(e, Failed) else f"Something unexpected went wrong: {e}"
                C.log(traceback.format_exc() if not isinstance(e, Failed) else f"FAILED: {text}")
                s.update(status="fail", text=C.mask(text))
                if s["app"]:
                    failed.add(s["app"])
                if s["must"]:
                    self.state, self.message = "failed", f"{s['title']} didn't work, and the rest needs it."
                    self._save()
                    return
            s.update(detail="", link=None, ended=time.time())
            self._save()
        bad = [s["title"] for s in self.steps if s["status"] == "fail"]
        self._close()
        self.state = "failed" if bad else "done"
        self.message = f"Everything else is running, but these didn't work: {', '.join(bad)}." if bad else ""
        if not any(s["status"] == "fail" and s["app"] for s in self.steps):
            C.SECRETS.unlink(missing_ok=True)      # nothing left that needs the typed passwords
        if not bad:
            self.finished()
        self._save()

    def finished(self):
        """Everything worked."""

    def take_up(self) -> bool:
        """Goes on with what an earlier run (before a restart) already finished. Returns False if there was nothing."""
        old = C.read_json(C.PROGRESS, {})
        done = {s["id"]: s for s in old.get("steps") or []}
        if not done or old.get("state") == "done" or not set(done) & {s["id"] for s in self.steps}:
            return False
        for s in self.steps:
            if done.get(s["id"], {}).get("status") in ("ok", "skip"):
                s.update({k: done[s["id"]].get(k) for k in ("status", "text")})
        self.notes = old.get("notes") or {}
        self.state, self.message = "paused", "It stopped halfway. Press the button to go on where it was."
        return True

    def _save(self):
        try:
            C.write_private(C.PROGRESS, json.dumps(self.public(), indent=1))
        except OSError as e:                       # a full drive: the steps themselves say what's wrong
            C.log(f"couldn't save how far it is: {e}")

    def public(self) -> dict:
        return {"state": self.state, "message": self.message, "way": self.way, "steps": self.steps, "notes": self.notes,
                "links": self.links() if self.state in ("done", "failed") else [], "cards": list(self.cards.values()) if self.state in ("done", "failed") else []}

    def missing(self, app: str, failed: set[str]) -> list[str]:
        """What this app needs that didn't work."""
        return []

    def links(self) -> list[dict]:
        return []


class Job(Steps):
    """The whole installation."""

    def __init__(self, cat: Catalog, answers: dict, secrets: dict):
        super().__init__()
        self.cat, self.plan, self.answers = cat, Plan(cat, answers, secrets), json.loads(json.dumps(answers))
        self._build()

    def finished(self):
        a = C.read_json(C.ANSWERS, {})
        if a.pop("from_backup", None):             # all back; the next run starts from what's here
            C.write_private(C.ANSWERS, json.dumps(a, indent=1, ensure_ascii=False))
            comeback.CFG.unlink(missing_ok=True)

    def missing(self, app, failed):
        return [self.cat.modules[n].title for n in self.cat.modules[app].get("needs") or [] if n in failed]

    def _build(self):
        p, sysopt = self.plan, self.plan.a.get("system") or {}
        docker_apps = [i for i in p.install if not self.cat.modules[i].host]
        kinds = {p.gpu(i) for i in p.install}
        need = ["ca-certificates", "curl"]
        for i in p.install:
            need += self.cat.modules[i].get("packages") or []
        self.step("base", "Basic tools", lambda: host.packages(self, sorted(set(need))) or None)
        if docker_apps:
            self.step("docker", "Docker Engine", lambda: host.docker_engine(self))
            self.step("storage", "Docker's storage", lambda: host.docker_storage(self, sysopt.get("docker_root", "")), must=False)
            mounts = [S.mount_of(p.dir(k)) for k in p.used_dirs()] + [S.mount_of(p.appdata), S.mount_of(str(C.WORK))]      # and where Docker itself keeps its things
            self.step("drives", "Wait for the drives", lambda: host.wait_for_drives(self, mounts), must=False)
        if "nvidia" in kinds:
            self.step("gpu", "Graphics card", lambda: host.nvidia(self))
        if sysopt.get("memory", True):
            self.step("memory", "Extra memory for busy moments", lambda: host.memory(self), must=False)
        if sysopt.get("watchdog", True):
            self.step("watchdog", "Restart when frozen", lambda: host.watchdog(self), must=False)
        if sysopt.get("updates", True):
            self.step("updates", "Security updates", lambda: host.updates(self), must=False)
        if p.reach.get("tailscale"):
            self.step("tailscale", "Tailscale", lambda: host.tailscale(self, ssh=bool(p.reach.get("ssh"))))
        if p.a.get("from_backup"):
            self.step("backup", "Your backup", lambda: comeback.unpack(self))
        for i in p.leaving():
            self.step(f"off.{i}", f"Switch off {self.cat.modules[i].title}", (lambda i=i: self._off(i)), must=False)
        for i in p.install:
            m = self.cat.modules[i]
            self.step(f"app.{i}", m.title, (lambda i=i: self._app(i)), app=i, must=False)
        if p.reach.get("tailscale"):
            self.step("serve", "Your private https addresses", lambda: self._serve(), must=False)
        self.step("handoff", "Description of your server", lambda: self._handoff(), must=False)

    def links(self) -> list[dict]:
        out = []
        for i in self.plan.ids:
            m = self.cat.modules[i]
            st = next((s["status"] for s in self.steps if s["app"] == i), "ok")
            u = self.plan.url(i)
            if u and st in ("ok", "skip"):
                out.append({"id": i, "title": m.title, "tagline": m.get("tagline"), "url": u, "category": m.get("category")})
        return out

    def closing(self):
        out = []
        for i, m in self.cat.modules.items():
            st = next((s["status"] for s in self.steps if s["app"] == i), "")
            for h in m.hooks():
                if hasattr(h, "last") and st in ("ok", "skip"):
                    app = App(self, i)
                    out.append((i, h.last(app), (lambda h=h, app=app: h.last_go(app)) if hasattr(h, "last_go") else None))
                elif hasattr(h, "last_without") and not st and self.plan.apps.get(i, {}).get("mode") != "self":
                    out.append((i, h.last_without(), None))
        return out

    def _old_database(self, app, pg: dict):
        """The drive with the app's database came from an earlier server, but its password went with the old system drive. From inside its own
        container the database lets its owner in without one, so it gets the new password."""
        if not (Path(app.plan.fill(pg["data"], app.id)) / "").exists() or not any(Path(app.plan.fill(pg["data"], app.id)).rglob("PG_VERSION")):
            return
        self.say("found its database from an earlier server")
        code, out = app.compose("up", "-d", pg["service"], timeout=900)
        if code:
            raise Failed(out.strip()[-400:])
        for _ in range(120):
            if docker("exec", pg["container"], "pg_isready", "-U", pg["user"])[0] == 0:
                break
            time.sleep(3)
        pw = app.env["DB_PASSWORD"]
        code, out = docker("exec", "-i", pg["container"], "psql", "-U", pg["user"], "-d", pg["db"], "-q", inp=f"ALTER ROLE \"{pg['user']}\" PASSWORD '{pw}';\n")
        if code:
            raise Failed(f"{app.module.title} has a database from an earlier server here, and I couldn't give it a new password: {out.strip()[-200:]}")
        app.note("I found its data from an earlier server and used that. Log in with the name and password from back then.")

    def _off(self, mid: str):
        """Stops an app that isn't wanted any more. Nothing it made is deleted."""
        m, stack = self.cat.modules[mid], C.STACKS / mid
        man = C.read_json(C.STATE_DIR / "manifest.json", {})      # first off the list, or the server watch reports it as broken
        if any(a["id"] == mid for a in man.get("apps", [])):
            man["apps"] = [a for a in man["apps"] if a["id"] != mid]
            C.write_private(C.STATE_DIR / "manifest.json", json.dumps(man, indent=1, ensure_ascii=False))
        if m.host:
            for h in m.hooks():
                if hasattr(h, "off"):
                    h.off(self)
        else:
            code, out = docker("compose", "--project-directory", str(stack), "down", "--remove-orphans", cwd=stack, timeout=300)
            if code:
                raise Failed(out.strip()[-400:])
        (stack / ".on").unlink(missing_ok=True)
        self.say(f"off; its files are still there, in {self.plan.appdata} and {stack}")

    # ── one app ──
    def _app(self, mid: str):
        self.plan.ts = S.tailscale() if self.plan.reach.get("tailscale") else {}
        m = self.cat.modules[mid]
        if not m.host:                       # before anything of it is written
            clash = [c for c in S.containers() if (c["name"] in self.plan.container_names(mid) or c["project"] == self.plan.project(mid)) and not c["ours"]]
            if clash:
                raise Failed(f"There is already a container called '{clash[0]['name']}' that this wizard didn't make. I left it alone.")
        if mid in C.LEAVE_OFF and not (C.STACKS / mid / ".on").exists():
            self.skip("you took it away yourself")
        self.say("writing its settings")
        first = not (C.STACKS / mid / ".env").exists()
        for text in self.plan.write(mid):
            self.notes.setdefault(mid, []).append(text)
        if mid in C.LEAVE_OFF:
            self.skip("it was off, so it stays off")
        app = App(self, mid)
        hooks = m.hooks()
        back = comeback.bring(self, mid) if self.plan.a.get("from_backup") and not (app.stack / ".on").exists() else ""
        for h in hooks:
            if hasattr(h, "before"):
                h.before(app)
        if not m.host:
            self.say("downloading (big apps take a while)")
            for n in range(3):
                # only what isn't there yet: a second run adds things, updating is the dashboard's job (with a way back)
                code, out = app.compose("pull", "--ignore-buildable", "--policy", "missing", timeout=4 * 3600, on_line=self.pulling())
                if code == 0:
                    break
                time.sleep(10 * (n + 1))             # a hiccup in the download: try again
            if code:
                raise Failed("The download failed. " + why(out))
            if "build:" in (app.stack / "compose.yml").read_text():
                self.say("building")
                code, out = app.compose("build", timeout=4 * 3600, on_line=self.detail)
                if code:
                    raise Failed("Building it failed: " + why(out))
            self.say("starting")
            (app.stack / ".on").touch()
            # an app that shares the network of another one has to be made again when that one was
            force = ["--force-recreate"] if m.get("net_of") else []
            for pg in m.get("backup", {}).get("postgres", []) if first or back == "kept" else []:
                self._old_database(app, pg)
            code, out = app.compose("up", "-d", "--remove-orphans", *force, timeout=600, on_line=self.detail)
            if code:
                raise Failed(out.strip()[-500:])
            self._healthy(app)
        if back:
            comeback.bring(self, mid, "after")
        (app.stack / ".on").touch()
        for h in hooks:
            if C.UPDATING and not first and not m.host:      # the first start was long ago, and nobody typed the password it needs
                if hasattr(h, "updated"):
                    h.updated(app)
            elif hasattr(h, "after"):
                h.after(app)
        self.say("running")

    def _healthy(self, app: App):
        h = app.module.get("health") or {}
        if h.get("path"):
            self.say("waiting until it answers")
            app.wait_http(h["path"], max(900, int(h.get("seconds", 0))), ok=lambda c, a: 200 <= c < 400 or c in h.get("codes", []))
        # A container that keeps restarting looks "up" for a moment: look twice.
        for _ in range(2):
            time.sleep(3)
            code, out = app.compose("ps", "-a", "--format", "json")
            for line in out.splitlines():
                try:
                    c = json.loads(line)
                except ValueError:
                    continue
                if c.get("State") in ("restarting", "dead") or (c.get("State") == "exited" and c.get("ExitCode")):
                    raise Failed(f"{c['Name']} stops right after starting. What it said: " + why(docker("logs", "--tail", "60", c["Name"])[1]))

    # ── the last bits ──
    def _serve(self):
        want = {}
        for i in self.plan.install:
            for n, p in enumerate(self.cat.modules[i].get("ports") or []):
                if p.get("https"):
                    want[p["https"]] = self.plan.port(i, n)
        host.serve(self, want)

    def _handoff(self):
        self.plan.ts = S.tailscale() if self.plan.reach.get("tailscale") else {}
        handoff.write(self)
        C.write_private(C.INSTALLED, json.dumps({"version": C.VERSION, "ids": self.plan.install, "answers": {k: v for k, v in self.answers.items() if k != "from_backup"}}, indent=1, ensure_ascii=False))
        self.say(f"{C.WORK}/SERVER.md")

