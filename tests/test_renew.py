"""Updating the wizard itself, and going back: a pretend server in a temporary folder, with a pretend Docker, sudo and download site.
The program that's tested (modules/watch/src/renew.py) is the real one."""
import hashlib
import json
import os
import re
import shutil
import signal
import string
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

def mark(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()[:16].translate(str.maketrans(string.digits, "ghijklmnop"))


SRC = Path(__file__).resolve().parents[1] / "modules/watch/src/renew.py"

# Docker, as far as the updater uses it. A newer version of an app changes the shape of its data; the older one can't read that any more.
DOCKER = r'''#!/usr/bin/env python3
import json, os, re, sys
from pathlib import Path
T = Path(os.environ["RENEW_TOP"]); F = T / "docker.json"; a = [x for x in sys.argv[1:] if x not in ("-H", "unix:///var/run/docker.sock")]
if (T / "no-docker").exists(): print("no answer", file=sys.stderr); sys.exit(1)
S = json.loads(F.read_text()); C, I = S["containers"], S["images"]
def end(code=0):
    F.write_text(json.dumps(S)); sys.exit(code)
def start(n):
    c = C[n]; d = T / "apps" / n / "data"; has = d.read_text(); v = S["shape"][c["id"]]
    c["state"] = "running"; c["status"] = "Up"
    if v == "broken" or (v == "1" and has.startswith("2:")): c["status"] = "Up (unhealthy)"
    elif v == "2" and has.startswith("1:"): d.write_text("2:" + has[2:])
if a[0] == "ps":
    for n, c in C.items(): print(json.dumps({"Names": n, "State": c["state"], "Status": c["status"], "Labels": f"com.docker.compose.project.working_dir={T}/work/homelab/stacks/{c['stack']},x=y" if c["stack"] else ""}))
elif a[0] == "info": pass
elif a[0] == "inspect": c = C[a[-1]]; print(c["image"] + "|" + c["id"])
elif a[0] == "tag":
    if a[1] not in S["shape"]: end(1)
    I[a[2]] = a[1]
elif a[0] == "images": print("\n".join(n for n in I if n.startswith("homelab-keep:")))
elif a[0] == "rmi":
    if a[1] in I: del I[a[1]]; end()
    if a[1] in [c["id"] for c in C.values()]: end(1)
    for n in [n for n in I if I[n] == a[1]]: del I[n]
    S["shape"].pop(a[1], None)
elif a[0] == "compose":
    s = Path.cwd().name; image = re.search("image: (.*)", Path("compose.yml").read_text())[1]
    if a[1] == "stop":
        for c in C.values():
            if c["stack"] == s: c.update(state="exited", status="Exited (0)")
    elif a[1] == "down":
        for n in [n for n, c in C.items() if c["stack"] == s]: del C[n]
    elif a[1] == "up":
        if image not in I: print("no such image", file=sys.stderr); end(1)
        C[s] = {"stack": s, "image": image, "id": I[image]}; start(s)
end()
'''
RUNUSER = r'''#!/usr/bin/env python3
import os, sys
a = sys.argv[sys.argv.index("-i") + 1:]
while "=" in a[0]:
    k, v = a.pop(0).split("=", 1)
    if k != "PATH": os.environ[k] = v
os.execv(a[0], a)
'''
# the newer wizard: writes newer apps, and does whatever goes wrong in this test
WIZARD = r'''#!/usr/bin/env python3
import json, os, sys, time
from pathlib import Path
T = Path(os.environ["RENEW_TOP"]); W = Path(os.environ["HOMELAB_DIR"]); here = Path(__file__).resolve().parent
do = json.loads((here / "do.json").read_text())
if "--check-update" in sys.argv:
    print(json.dumps({"errors": do.get("asks", [])})); sys.exit(0)
off = sys.argv[sys.argv.index("--leave-off") + 1].split(",") if "--leave-off" in sys.argv else []
(T / "runs").open("a").write("x")
print("… Apps", flush=True)
S = json.loads((T / "docker.json").read_text()); S["images"].update(do["images"]); S["shape"].update(do["shape"]); (T / "docker.json").write_text(json.dumps(S))
if do.get("crash"): print("AttributeError: no update"); sys.exit(1)
if do.get("hangs"): time.sleep(60)
if do.get("full"): (T / "var/lib/homelab/room-for-going-back").exists() or sys.exit(9)
(T / "etc/homelab/new.json").write_text("{}"); (T / "etc/systemd/system/homelab-new.service").write_text("x"); (T / "etc/docker/daemon.json").write_text('{"new": 1}')
steps = []
for n, image in do["apps"].items():
    d = W / "stacks" / n; d.mkdir(exist_ok=True); (d / "compose.yml").write_text(f"image: {image}\n"); (d / ".on").touch(); (T / "apps" / n).mkdir(exist_ok=True)
    if not (T / "apps" / n / "data").exists(): (T / "apps" / n / "data").write_text("2:")
    if n not in off: os.system(f"cd '{d}' && docker compose up -d")
    steps.append({"id": "app." + n, "app": n, "title": n, "status": "fail" if n in do.get("fails", []) else "ok", "text": "no download", "must": False})
    if do.get("stop") and not (T / "stopped").exists():
        (T / "stopped").touch(); os.kill(int((T / "pid").read_text()), 9); os._exit(1)
(W / "SERVER.md").write_text("new"); (W / "new-file").write_text("x"); (W / "wizard/progress.json").write_text(json.dumps({"steps": steps}))
sys.exit(1 if do.get("fails") else do.get("code", 0))
'''


@unittest.skipUnless(all(map(shutil.which, ("rsync", "ssh-keygen", "tar"))), "needs rsync and ssh-keygen")
class Renew(unittest.TestCase):
    maxDiff = None

    @classmethod
    def setUpClass(cls):
        cls.keys = Path(tempfile.mkdtemp())
        for n in ("ours", "theirs"):
            subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", "x", "-f", str(cls.keys / n)], check=True)
        cls.addClassCleanup(shutil.rmtree, cls.keys, True)

    def setUp(self):
        self.T = T = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, T, True)
        W = T / "work/homelab"
        for d in ("bin", "etc/homelab", "etc/systemd/system/timers.target.wants", "etc/polkit-1/rules.d", "etc/docker", "etc/sudoers.d", "usr/local/lib/homelab", "usr/local/bin", "var/lib/homelab", "work/homelab/wizard",
                  "work/homelab/watch", "work/homelab/files/Movies", "work/program/engine", "work/program/modules/mine", "work/program/.git", "apps/notes/cache", "apps/list", "site"):
            (T / d).mkdir(parents=True)
        for n, x in {"docker": DOCKER, "runuser": RUNUSER, "visudo": "#!/bin/sh\nexit 0\n", "systemctl": f"#!/bin/sh\necho \"$@\" >> {T}/systemctl.log\n[ \"$1\" = is-active ] && cat {T}/backup-runs 2>/dev/null\nexit 0\n"}.items():
            (T / "bin" / n).write_text(x)
            (T / "bin" / n).chmod(0o755)
        for n in ("notes", "list"):
            (W / "stacks" / n).mkdir(parents=True)
            (W / "stacks" / n / "compose.yml").write_text(f"image: {n}:1\n")
            (W / "stacks" / n / ".env").write_text("KEY=old\n")
            (W / "stacks" / n / ".on").touch()
            (T / "apps" / n / "data").write_text(f"1:{n} of the owner")
        (T / "apps/notes/cache/big").write_text("made again by itself")
        (W / "files/Movies/film.mkv").write_text("a movie")
        (W / "SERVER.md").write_text("old")
        (W / "watch/state.json").write_text("{}")
        old = {"wizard.sh": "old", "engine/common.py": 'VERSION = "2.0"\n', "engine/gone.py": "not in the new one"}
        for n, x in old.items():
            (T / "work/program" / n).write_text(x)
        (T / "work/program/files.json").write_text(json.dumps({n: mark(x.encode()) for n, x in old.items()}))
        (T / "work/program/modules/mine/module.json").write_text("my own app")
        (T / "work/program/.git/config").write_text("mine")
        (T / "usr/local/lib/homelab/renew.py").write_text(SRC.read_text())
        (T / "etc/docker/daemon.json").write_text("{}")
        (T / "etc/homelab/keep.json").write_text(json.dumps({"apps": str(T / "apps"), "what": {n: {"folders": [n], "exclude": []} for n in ("notes", "list")}}))
        (T / "docker.json").write_text(json.dumps({"containers": {**{n: {"stack": n, "image": n + ":1", "id": n + "-one", "state": "running", "status": "Up"} for n in ("notes", "list")},
                                                                  "somebodys": {"stack": "", "image": "x", "id": "y", "state": "running", "status": "Up"}},
                                                   "images": {"notes:1": "notes-one", "list:1": "list-one"}, "shape": {"notes-one": "1", "list-one": "1"}}))
        site, self.asked, self.cut = T / "site", [], 0
        me = self

        class Site(BaseHTTPRequestHandler):
            def do_GET(self):
                me.asked.append((self.path, dict(self.headers)))
                f = site / self.path.rsplit("/", 1)[-1]
                if not f.exists():
                    return self.send_error(404)
                data = f.read_bytes()
                self.send_response(200)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data[:me.cut] if me.cut and not f.name.endswith(".sig") else data)

            def log_message(self, *a):
                pass
        srv = ThreadingHTTPServer(("127.0.0.1", 0), Site)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        self.cfg(web=f"http://127.0.0.1:{srv.server_address[1]}")
        self.before = self.look()

    def cfg(self, **more):
        import pwd
        T, f = self.T, self.T / "etc/homelab/wizard.json"
        c = json.loads(f.read_text()) if f.exists() else {
            "repo": "me/wizard", "key": (self.keys / "ours.pub").read_text().strip(), "version": "2.0", "root": str(T / "work/program"), "work": str(T / "work/homelab"), "apps": str(T / "apps"),
            "user": pwd.getpwuid(os.getuid()).pw_name, "uid": os.getuid(), "gid": os.getgid()}
        f.write_text(json.dumps({**c, **more}))

    def look(self) -> dict:
        """Everything that has to be the same after going back."""
        out = {}
        for top in ("work", "apps", "etc", "usr"):
            for p in (self.T / top).rglob("*"):
                n = str(p.relative_to(self.T))
                if p.is_file() and not re.search(r"\.running$|goback|homelab-back$|\.before-wizard", n):
                    out[n] = (p.read_text(), oct(p.stat().st_mode))
        s = json.loads((self.T / "docker.json").read_text())
        return {**out, "containers": {n: (c["id"], c["status"]) for n, c in s["containers"].items()}}

    def release(self, version="2.1", key="ours", inside=None, **do):
        t = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, t, True)
        d = t / "homelab-wizard"
        for x in ("engine", "modules/watch"):
            (d / x).mkdir(parents=True)
        (d / "engine/common.py").write_text(f'VERSION = "{inside or version}"\n')
        (d / "modules/watch/module.json").write_text("{}")
        (d / "wizard.sh").write_text(WIZARD)
        (d / "wizard.sh").chmod(0o755)
        (d / "do.json").write_text(json.dumps({"apps": {"notes": "notes:2", "list": "list:2"}, "images": {"notes:2": "notes-two", "list:2": "list-two"}, "shape": {"notes-two": "2", "list-two": "2"}, **do}))
        (d / "files.json").write_text(json.dumps({str(p.relative_to(d)): mark(p.read_bytes()) for p in d.rglob("*") if p.is_file()}))
        f = self.T / "site" / f"homelab-wizard-{version}.tar.gz"
        subprocess.run(["tar", "-czf", str(f), "-C", str(t), "homelab-wizard"], check=True)
        f.with_name(f.name + ".sig").unlink(missing_ok=True)
        subprocess.run(["ssh-keygen", "-q", "-Y", "sign", "-f", str(self.keys / key), "-n", "homelab-wizard", str(f)], check=True, stderr=subprocess.DEVNULL)

    def go(self, *a, kit=False, change=None) -> dict:
        prog = self.T / ("usr/local/lib/homelab-goback/renew.py" if kit else "usr/local/lib/homelab/renew.py")
        text = prog.read_text().replace("time.sleep(8)", "time.sleep(.01)").replace("seconds: int = 900, most: int = 3600", "seconds: int = 1, most: int = 1").replace("time.time() + 240", "0").replace("* 1.1 + 3e9", "* 1.1").replace("(1 << 20) * 200", "(1 << 20)").replace("10 ** 9", "10 ** 5").replace("self.free(self.c[\"apps\"]) < 300e6", "(TOP / 'apps-full').exists()").replace("over.wait(10)", "over.wait(.05)")
        for x, y in (change or {}).items():
            self.assertIn(x, text)
            text = text.replace(x, y)
        run = prog.with_name("goback-under-test.py")
        run.write_text(text)
        p = subprocess.Popen([sys.executable, "-B", str(run), *a], env={**os.environ, "PATH": f"{self.T}/bin:{os.environ['PATH']}", "RENEW_TOP": str(self.T)}, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, start_new_session=True)
        (self.T / "pid").write_text(str(p.pid))
        self.out = p.communicate(timeout=100)[0]
        self.code = p.returncode
        run.unlink(missing_ok=True)
        f = self.T / "var/lib/homelab/wizard.json"
        return json.loads(f.read_text()) if f.exists() else {}

    def same(self):
        now = self.look()
        self.assertEqual({k: (self.before.get(k), now.get(k)) for k in {*now, *self.before} if now.get(k) != self.before.get(k)}, {}, self.out)

    def untouched(self, s, *words):
        for w in words:
            self.assertIn(w, s["text"], self.out)
        self.assertEqual((s["result"], s["busy"], bool(s.get("phase"))), ("no", False, False), self.out)
        self.same()
        self.assertFalse((self.T / "var/lib/homelab/wizard-busy").exists())

    def updated(self, s):
        self.assertEqual((s["result"], s["busy"]), ("ok", False), self.out)
        self.assertEqual((self.T / "apps/notes/data").read_text(), "2:notes of the owner")
        self.assertIn("2.1", (self.T / "work/program/engine/common.py").read_text())

    # ── what should work ──
    def test_update_and_back(self):
        (self.T / "work/program/wizard.sh").write_text("changed by the owner")
        self.before = self.look()
        self.release()
        self.updated(s := self.go("2.1"))
        P = self.T / "work/program"
        self.assertEqual((P / "modules/mine/module.json").read_text(), "my own app")
        self.assertEqual((P / "yours-2.0/wizard.sh").read_text(), "changed by the owner")
        self.assertEqual((P / ".git/config").read_text(), "mine")
        self.assertFalse((P / "engine/gone.py").exists())
        self.assertFalse((self.T / "etc/sudoers.d/homelab-updating").exists())
        self.assertEqual({h for _, x in self.asked for h in x} - {"Accept-Encoding", "Host", "User-Agent", "Connection"}, set())         # nothing about this server
        self.assertEqual({x["User-Agent"] for _, x in self.asked}, {"homelab-wizard"})
        self.assertEqual(s["back"]["version"], "2.0")
        self.assertEqual(self.T.joinpath("apps/.before-wizard").stat().st_mode & 0o777, 0o700)
        (self.T / "apps/notes/data").write_text("2:notes of the owner, and more")
        (self.T / "work/homelab/files/Movies/later.mkv").write_text("added after the update")
        s = self.go("back", "--yes", kit=True)
        self.assertEqual(s["result"], "back", self.out)
        self.before["work/homelab/files/Movies/later.mkv"] = ("added after the update", oct(self.T.joinpath("work/homelab/files/Movies/later.mkv").stat().st_mode))
        self.same()
        self.assertEqual((s["back"], (self.T / "apps/.before-wizard").exists(), (self.T / "usr/local/bin/homelab-back").exists()), (None, False, False))
        self.assertEqual(json.loads((self.T / "docker.json").read_text())["images"], {"notes:1": "notes-one", "list:1": "list-one"})      # the new downloads don't stay behind
        self.assertIn("restart docker.service", (self.T / "systemctl.log").read_text())
        self.assertIn("nothing to go back to", self.go("back", "--yes")["text"])

    def test_skipping_versions_and_the_next_one(self):
        self.release("2.3", inside="2.3")
        self.assertEqual(self.go("2.3")["result"], "ok", self.out)
        self.cfg(version="2.3")
        self.before = self.look()
        self.release("2.4", inside="2.4", shape={"notes-three": "broken", "list-two": "2"}, images={"notes:3": "notes-three"}, apps={"notes": "notes:3", "list": "list:2"})
        s = self.go("2.4")
        self.assertEqual((s["result"], "with version 2.3" in s["text"]), ("back", True), self.out)
        self.same()

    def test_what_was_off_stays_off(self):
        s = json.loads((self.T / "docker.json").read_text())
        s["containers"]["list"].update(state="exited", status="Exited (0)")
        (self.T / "docker.json").write_text(json.dumps(s))
        self.before = self.look()
        self.release()
        self.updated(self.go("2.1"))
        self.assertEqual(self.look()["containers"]["list"], ("list-one", "Exited (0)"))
        self.assertEqual(self.go("back", "--yes", kit=True)["result"], "back", self.out)
        self.same()

    # ── what may not happen ──
    def test_no_update_without_a_good_reason(self):
        self.untouched(self.go("2.1"), "download didn't work")                              # nothing there
        self.release(key="theirs")
        self.untouched(self.go("2.1"), "signature")
        self.release(inside="1.9")
        self.untouched(self.go("2.1"), "another version")                                    # an older one that was really signed, under a new name
        self.release("2.0")
        self.untouched(self.go("2.0"), "already have")
        self.release()
        self.cut = 500
        self.untouched(self.go("2.1"), "download")
        self.cut = 0
        f = self.T / "site/homelab-wizard-2.1.tar.gz"
        good = f.read_bytes()
        f.write_bytes(good[:200] + b"x" + good[201:])
        self.untouched(self.go("2.1"), "signature")
        f.write_bytes(good)
        self.release(asks=["Notes needs a new password."])
        self.untouched(self.go("2.1"), "Notes needs a new password")
        self.release()
        self.untouched(self.go("2.1", change={"have < need * 1.1": "have < 1e18"}), "enough room")
        (self.T / "backup-runs").write_text("activating")
        self.assertIn("nightly backup is running", self.go("2.1")["text"])
        (self.T / "backup-runs").unlink()
        (self.T / "no-docker").touch()
        self.assertIn("Docker doesn't answer", self.go("2.1")["text"])
        (self.T / "no-docker").unlink()
        f = self.T / "etc/homelab/wizard.json"
        good = f.read_text()
        self.cfg(key="")
        self.assertIn("doesn't know where", self.go("2.1")["text"])
        f.write_text(good)
        for x in ("../../etc", "2.1;id", "-x", "2"):
            self.assertIn("isn't a version", self.go(x)["text"])
        self.same()

    def test_no_update_without_a_good_backup(self):
        self.release()
        for bad in ({'raise Stop(f"copying {src.name} didn\'t': 'raise Stop(f"xcopying {src.name} didn\'t', "        if r.returncode:\n            raise Stop(f\"xc": "        if src.name == 'list':\n            raise Stop(f\"xc"},
                    {"return r.stdout.strip() if r.returncode == 0": "return 'different' if src.name == 'notes'"},
                    {'put(self.keep / "sums.json"': 'raise OSError(28, "No space left on device"); put(self.keep / "sums.json"'}):
            self.untouched(self.go("2.1", change=bad), "the backup didn't work", "starting again as they were")
            self.assertFalse((self.T / "apps/.before-wizard").exists())

    def test_twice_at_once(self):
        self.release()
        t = threading.Thread(target=lambda: self.go("2.1", change={'self.say("Checking the new version")': 'self.say("Checking the new version"); time.sleep(2)'}))
        t.start()
        time.sleep(1)
        r = subprocess.run([sys.executable, "-B", str(self.T / "usr/local/lib/homelab/renew.py"), "2.1"], env={**os.environ, "RENEW_TOP": str(self.T)}, capture_output=True, text=True)
        t.join()
        self.assertEqual((r.returncode, "busy already" in r.stdout), (1, True))
        self.updated(json.loads((self.T / "var/lib/homelab/wizard.json").read_text()))

    # ── what goes wrong halfway ──
    def test_a_broken_new_version_goes_back(self):
        self.release(shape={"notes-two": "broken", "list-two": "broken"})
        s = self.go("2.1")
        self.assertEqual(s["result"], "back", self.out)
        self.assertIn("list, notes didn't come back", s["text"])
        self.same()
        self.release(fails=["notes"])
        self.assertIn("no download", self.go("2.1")["text"])
        self.same()
        self.release(code=9)
        self.assertEqual(self.go("2.1")["result"], "back", self.out)
        self.same()
        self.release(crash=True)                                                             # the same code as "done, with a remark"
        self.assertIn("AttributeError", self.go("2.1")["text"])
        self.same()

    def test_an_app_that_was_broken_before_doesnt_stop_it(self):
        s = json.loads((self.T / "docker.json").read_text())
        s["containers"]["list"]["status"] = "Up (unhealthy)"
        (self.T / "docker.json").write_text(json.dumps(s))
        self.release(fails=["list"])
        self.assertEqual(self.go("2.1")["result"], "ok", self.out)

    def kill_at(self, mark: str, *a, kit=False, change=None):
        """The power goes the moment the program gets there."""
        self.go(*a, kit=kit, change={**(change or {}), mark: f"os.kill(os.getpid(), {int(signal.SIGKILL)}); {mark}"})
        self.assertEqual(self.code, -9, self.out)

    def test_power_cut_during_the_backup(self):
        self.release()
        for at in ('put(BUSY, v)', 'self.stop_all()\n', 'put(self.keep / "sums.json"', 'put(self.keep / "kept.json"'):
            self.kill_at(at, "2.1")
            s = self.go("resume", kit=True)
            self.untouched(s, "stopped halfway, before anything was changed")
            self.assertFalse((self.T / "apps/.before-wizard").exists())

    def test_power_cut_during_the_update(self):
        self.release(stop=True)
        self.go("2.1")
        self.assertEqual(self.code, -9)
        time.sleep(.3)
        self.updated(self.go("resume", kit=True))                                            # it goes on where it was
        self.assertEqual((self.T / "work/program/modules/mine/module.json").read_text(), "my own app")
        self.assertEqual(self.go("back", "--yes", kit=True)["result"], "back", self.out)
        self.same()

    def test_the_drive_isnt_there_after_a_power_cut(self):
        self.release(stop=True)
        self.go("2.1")
        (self.T / "apps").rename(self.T / "apps-away")
        s = self.go("resume", kit=True, change={"            time.sleep(5)\n        else:": "            time.sleep(.01)\n            if n == 30: (TOP / 'seen').write_text(STATUS.read_text()); (TOP / 'apps-away').rename(TOP / 'apps')\n        else:"})
        self.assertEqual(json.loads((self.T / "seen").read_text())["stage"], "Waiting for Docker and the drive with your apps")
        self.updated(s)

    def test_power_cut_twice_goes_back(self):
        self.release()
        self.kill_at('self.say("Checking that everything works"', "2.1")
        self.kill_at('self.say("Checking that everything works"', "resume", kit=True)
        s = self.go("resume", kit=True)
        self.assertEqual((s["result"], "stopped halfway" in s["text"]), ("back", True), self.out)
        self.same()

    def test_power_cut_while_going_back(self):
        self.release()
        for at in ('self.say(detail=f)\n                self.same(', 'self.same(self.keep / "wizard", self.root', 'run("systemctl", "daemon-reload")\n            if docker_was', 'self.say("Starting your apps"', 'why = self.s.pop("why", "")\n        for i in'):
            self.updated(self.go("2.1"))
            self.kill_at(at, "back", "--yes", kit=True)
            s = self.go("resume", kit=True)
            self.assertEqual((s["result"], s.get("phase")), ("back", ""), at + self.out)
            self.same()

    def test_power_cut_while_cleaning_up(self):
        self.release()
        self.updated(self.go("2.1"))
        self.kill_at('(self.keep / "kept.json").unlink(', "back", "--yes", kit=True)
        self.assertFalse((self.T / "var/lib/homelab/wizard-busy").exists())                  # it knows that it's done
        s = self.go("tidy")
        self.assertEqual((s["result"], s["busy"], s["phase"]), ("back", False, ""), self.out)
        self.assertFalse((self.T / "apps/.before-wizard").exists())
        self.assertFalse((self.T / "usr/local/bin/homelab-back").exists())
        self.same()
        self.updated(self.go("2.1"))

    def test_damaged_backup(self):
        self.release()
        self.updated(self.go("2.1"))
        now = self.look()
        f = self.T / "apps/.before-wizard/apps/notes/data"
        f.write_text("1:notes of the ownex")
        s = self.go("back", "--yes", kit=True)
        self.assertEqual((s["result"], "apps/notes/data" in s["text"], bool(s["back"])), ("failed", True, True), self.out)
        self.assertEqual(self.look(), now)                                                   # nothing was put back, so nothing got worse
        f.unlink()
        self.assertIn("damaged or gone", self.go("back", "--yes", kit=True)["text"])
        f.write_text("1:notes of the owner")
        self.assertEqual(self.go("back", "--yes", kit=True)["result"], "back", self.out)
        self.same()

    def test_full_system_drive(self):
        """Nothing can be written down any more, but it still goes back."""
        self.release(shape={"notes-two": "broken", "list-two": "2"}, full=True)
        s = self.go("2.1", change={"def put(p: Path, text: str, mode: int = 0o644):\n": "def put(p: Path, text: str, mode: int = 0o644):\n    if p in (STATUS, LOG) and ROOM.exists() and (TOP / 'runs').exists(): raise OSError(28, 'No space left on device')\n"})
        self.assertEqual(s["result"], "back", self.out)
        self.same()

    def test_full_drive_with_the_apps(self):
        """An app that starts on a full drive can damage its settings, so it stays off until there's room."""
        self.release(shape={"notes-two": "broken", "list-two": "2"})
        (self.T / "apps-full").touch()
        s = self.go("2.1")
        self.assertEqual((s["result"], s["phase"], bool(s["back"])), ("failed", "back", True), self.out)
        self.assertIn("the drive with your apps is full", s["text"])
        self.assertEqual({c["state"] for c in json.loads((self.T / "docker.json").read_text())["containers"].values() if c["stack"]}, {"exited"})
        self.assertIn("stopped halfway", self.go("2.1")["text"])                              # and no new update over it
        (self.T / "apps-full").unlink()
        self.assertEqual(self.go("back", "--yes", kit=True)["result"], "back", self.out)
        self.same()

    def test_a_full_drive_stops_the_update_soon(self):
        self.release(hangs=True)
        (self.T / "apps-full").touch()
        t = time.time()
        s = self.go("2.1", change={"            self.say(\"Starting your apps\", detail=\"\")": "            self.say(\"Starting your apps\", detail=\"\")", "        ROOM.unlink(missing_ok=True)\n        self.spare.unlink(missing_ok=True)\n        shutil.rmtree(NEW": "        (TOP / 'apps-full').unlink(missing_ok=True)\n        ROOM.unlink(missing_ok=True)\n        self.spare.unlink(missing_ok=True)\n        shutil.rmtree(NEW"})
        self.assertLess(time.time() - t, 30)
        self.assertEqual(s["result"], "back", self.out)
        self.assertIn("the drive with your apps is full", s["text"])
        self.same()

    def test_a_full_system_drive_waits_for_room(self):
        """Nothing can be put back and nothing written down: it waits, says so in memory, and goes on when there's room."""
        self.release(shape={"notes-two": "broken", "list-two": "2"})
        full = "(TOP / 'sys-full').exists()"
        s = self.go("2.1", change={"            for f, skip in k[\"folders\"].items():\n                self.say(detail=f)\n                self.same(": f"            if not (TOP / 'seen').exists(): (TOP / 'sys-full').touch()\n            for f, skip in k[\"folders\"].items():\n                if {full}: raise OSError(28, 'No space left on device')\n                self.say(detail=f)\n                self.same(",
                                   "self.free(VAR) < 100e6 and": f"{full} and", "            time.sleep(20)\n            if self.free(VAR) > 200e6:": "            (TOP / 'seen').write_text(NOW.read_text()); (TOP / 'sys-full').unlink()\n            if True:",
                                   "def put(p: Path, text: str, mode: int = 0o644):\n": f"def put(p: Path, text: str, mode: int = 0o644):\n    if p == STATUS and {full}: raise OSError(28, 'No space left on device')\n"})
        seen = json.loads((self.T / "seen").read_text())
        self.assertEqual((s["result"], s["phase"]), ("back", ""), self.out)
        self.assertEqual((seen["busy"], seen["phase"], seen["stage"]), (True, "back", "Waiting for room: the system drive is full"))
        self.assertEqual((s["result"], (self.T / "run/homelab-wizard.json").exists()), ("back", False), self.out)
        self.same()

    def test_a_full_system_drive_before_it_can_say_its_going_back(self):
        self.release(shape={"notes-two": "broken", "list-two": "2"})
        s = self.go("2.1", change={'            put(BUSY, "back")\n': "            if not (TOP / 'seen').exists(): raise OSError(28, 'No space left on device')\n            put(BUSY, 'back')\n",
                                   "self.free(VAR) < 100e6 and": "True and", "            time.sleep(20)\n            if self.free(VAR) > 200e6:": "            (TOP / 'seen').touch()\n            if True:"})
        self.assertEqual(s["result"], "back", self.out)
        self.same()

    def test_a_full_drive_during_the_backup(self):
        """The half copy goes before the apps start; still full, then they stay off until a restart finds room."""
        self.release()
        broken = {'put(self.keep / "sums.json"': '(TOP / "apps-full").touch(); raise OSError(28, "No space left on device"); put(self.keep / "sums.json"'}
        gone = {"        if self.full():                                      # phase": "        (TOP / 'copy-there').write_text(str(self.keep.exists()))\n        if self.full():                                      # phase"}
        s = self.go("2.1", change={**broken, **gone})
        self.assertEqual((s["result"], s["phase"], s["busy"], (self.T / "copy-there").read_text()), ("failed", "copy", False, "False"), self.out)
        self.assertIn("there's no room left on the drive", s["text"])
        self.assertNotIn("Errno", s["text"])
        self.assertEqual({c["state"] for c in json.loads((self.T / "docker.json").read_text())["containers"].values() if c["stack"]}, {"exited"})
        self.assertIn("stopped halfway", self.go("2.1")["text"])
        (self.T / "apps-full").unlink()
        self.assertEqual(self.go("back", "--yes", kit=True)["result"], "no", self.out)
        self.same()

    def test_says_which_file_you_had_changed(self):
        self.release()
        s = self.go("2.1", change={"            self.say(\"Checking that everything works\", detail=\"\")": "            (self.stacks / 'notes/compose.yml.yours-now').write_text('x')\n            self.say(\"Checking that everything works\", detail=\"\")"})
        self.assertIn("You had changed notes/compose.yml yourself", s["text"])

    def test_the_good_copy_isnt_replaced(self):
        """Gone back, but an app doesn't run: another update may not make a copy of the broken one over the good one."""
        self.release()
        self.updated(self.go("2.1"))
        f = self.T / "docker.json"
        self.assertEqual(self.go("back", "--yes", kit=True, change={'bad = sorted({*bad, *self.until_well(k["well"])})': 'bad = ["notes"]'})["result"], "failed", self.out)
        d = json.loads(f.read_text())
        d["containers"]["notes"]["status"] = "Up (unhealthy)"
        f.write_text(json.dumps(d))
        for _ in range(2):                                                                   # also when somebody keeps pressing
            self.assertIn("Press Go back first", self.go("2.1")["text"])
        self.assertTrue((self.T / "apps/.before-wizard/kept.json").exists())
        self.assertEqual(self.go("back", "--yes", kit=True)["result"], "back", self.out)
        self.same()

    def test_the_copy_goes_after_a_month(self):
        self.release()
        self.updated(self.go("2.1"))
        self.go("tidy")
        self.assertTrue((self.T / "apps/.before-wizard/kept.json").exists())
        s = self.go("tidy", change={"LASTS = 30 * 86400": "LASTS = -1"})
        self.assertEqual((s["back"], (self.T / "apps/.before-wizard").exists()), (None, False))


if __name__ == "__main__":
    unittest.main()
