"""Quick checks without Docker and without changing anything outside a temporary folder:  python3 -m unittest discover tests"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

TMP = tempfile.mkdtemp()
os.environ["HOMELAB_DIR"] = TMP + "/homelab"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.dont_write_bytecode = True

from engine import common as C                     # noqa: E402
from engine.modules import Catalog                 # noqa: E402
from engine.plan import Plan, env_line, read_env, start_answers   # noqa: E402
from engine import system as S                     # noqa: E402

C.ensure_dirs()
import engine.runner as R                          # noqa: E402
R.sudo_ok = lambda *a, **k: False                  # a test never does anything as administrator
NASTY = "p$a ss'w\"o#r\\d ${HOME} `x` =1"


def answers(cat, ids, **over):
    a = {"tz": "Europe/Paris", "owner": {"name": "sam", "email": "sam@example.org"}, "reach": {"lan": True},
         "folders": {"_main": TMP + "/files", "appdata": TMP + "/apps"}, "apps": {i: {"mode": "install", "gpu": "cpu"} for i in ids}}
    return C.deep_merge(a, over)


class Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cat = Catalog(packs=False)

    def test_never_the_real_folder(self):
        """A test that forgets to choose a folder gets a throwaway one; the wizard itself uses the real one."""
        env = {k: v for k, v in os.environ.items() if k != "HOMELAB_DIR"}
        say = "from engine import common as C; print(C.WORK == C.Path(C.me().pw_dir) / 'homelab')"
        for first, real in (("import unittest; ", "False"), ("", "True")):
            r = subprocess.run([sys.executable, "-B", "-c", first + say], env=env, cwd=Path(__file__).resolve().parents[1], capture_output=True, text=True, timeout=30)
            self.assertEqual(r.stdout.strip(), real, r.stderr)

    def test_catalog(self):
        self.assertEqual(self.cat.problems(), [])

    def test_env_roundtrip(self):
        f = Path(TMP) / "x.env"
        for v in (NASTY, "plain", "", "with space", "it's", 'say "hi"', "a\\b", "x$y"):
            f.write_text(env_line("K", v) + "\n")
            self.assertEqual(read_env(f)["K"], v)

    def test_nasty_password_reaches_docker(self):
        d = Path(TMP) / "nasty"
        d.mkdir(exist_ok=True)
        for v in (NASTY, "it's $5", 'x"y', "plain#1 $"):
            (d / ".env").write_text(env_line("K", v) + "\n")
            (d / "compose.yml").write_text('services: {a: {image: x, environment: {K: "${K}"}, env_file: [.env]}}\n')
            out = json.loads(subprocess.run(["docker", "compose", "config", "--format", "json"], cwd=d, capture_output=True, text=True).stdout)
            self.assertEqual(out["services"]["a"]["environment"]["K"].replace("$$", "$"), v)

    def test_every_app_makes_valid_compose(self):
        for gpu in ("cpu", "nvidia", "dri"):
            ids = [i for i in self.cat.modules]
            a = answers(self.cat, ids)
            for i in ids:
                a["apps"][i]["gpu"] = gpu
            p = Plan(self.cat, a, {"owner.password": NASTY})
            for i in p.ids:
                if self.cat.modules[i].host:
                    continue
                with self.subTest(app=i, gpu=gpu):
                    p.write(i)
                    d = C.STACKS / i
                    r = subprocess.run(["docker", "compose", "config", "-q"], cwd=d, capture_output=True, text=True)
                    self.assertEqual(r.returncode, 0, r.stderr)
                    self.assertNotIn("variable is not set", r.stderr)
                    self.assertEqual((d / ".env").stat().st_mode & 0o777, 0o600)

    def test_second_run_keeps_passwords(self):
        p = Plan(self.cat, answers(self.cat, ["immich"]), {"owner.password": "a-long-password"})
        p.write("immich")
        one = read_env(C.STACKS / "immich/.env")["DB_PASSWORD"]
        p = Plan(self.cat, answers(self.cat, ["immich"]), {})
        p.write("immich")
        self.assertEqual(one, read_env(C.STACKS / "immich/.env")["DB_PASSWORD"])
        self.assertGreaterEqual(len(one), 30)

    def test_second_run_knows_its_own_things(self):
        p = Plan(self.cat, answers(self.cat, ["jellyfin", "watch"]), {"owner.password": "a-long-password"})
        port = p.port("watch")
        hard = lambda taken, conts: [x for x in p.warnings(64000, taken, conts) if x[0] == "!"]       # noqa: E731
        env = C.STACKS / "watch/.env"
        if env.exists():
            env.unlink()
        soft = p.warnings(64000, {port, port + 1}, [])                          # somebody else's: ours gets the next free one, and says so
        self.assertTrue([x for x in soft if f"gets {port + 2}" in x], soft)
        self.assertEqual((p.port("watch"), p.moved, p.blocked), (port + 2, {"watch": {"PORT": port + 2}}, set()))
        q = Plan(self.cat, answers(self.cat, ["mosquitto"]), {"owner.password": "a-long-password"})
        self.assertEqual([x for x in q.warnings(64000, {1883}, []) if x[0] == "!"], [])
        q.apps["mosquitto"]["settings"] = {"DEVICES": "true"}
        self.assertEqual(len([x for x in q.warnings(64000, {1883}, []) if "1883" in x and x[0] == "!"]), 1)
        p.apps["watch"].pop("ports")
        p.write("watch")
        mine = {"name": "jellyfin", "ours": True, "ports": f"0.0.0.0:{p.port('jellyfin')}->8096/tcp"}
        self.assertEqual(hard({port, p.port("jellyfin")}, [mine]), [])          # from the run before
        self.assertEqual(len(hard({p.port("jellyfin")}, [mine | {"ours": False}])), 1)
        self.assertEqual(p.blocked, {"jellyfin"})

    def test_newer_wizard_asks_nothing(self):
        """An update of the wizard: the choices that were installed, no password needed, and none thrown away."""
        import contextlib
        import io
        from unittest import mock
        from engine import tui
        a = answers(self.cat, ["paperless", "mealie"])
        shutil.rmtree(C.STACKS, ignore_errors=True)
        self.addCleanup(shutil.rmtree, C.STACKS, True)
        self.addCleanup(C.INSTALLED.unlink, True)
        self.addCleanup(C.LEAVE_OFF.clear)
        p = Plan(self.cat, a, {"owner.password": "twelve letters long"})
        for i in p.install:
            p.write(i)
            (C.STACKS / i / ".on").touch()
        had = {i: read_env(C.STACKS / i / ".env") for i in p.install}
        self.assertIn("twelve letters long", had["paperless"].values())
        with mock.patch.object(C, "UPDATING", True), mock.patch.object(tui.S, "containers", return_value=[]):
            self.assertIn("Start the wizard once", tui._as_installed(self.cat)[1][0])
            C.write_private(C.INSTALLED, json.dumps({"ids": p.install, "answers": a}))
            C.write_private(C.ANSWERS, json.dumps({**a, "apps": {"jellyfin": {"mode": "install"}}}))         # ticked, but never installed
            s, bad = tui._as_installed(self.cat)
            self.assertEqual((bad, s.plan().install), ([], p.install))
            for i in p.install:
                s.plan().write(i)
            self.assertEqual({i: read_env(C.STACKS / i / ".env") for i in p.install}, had)
            (C.STACKS / "mealie/.on").unlink()                                              # thrown away by hand
            tui._as_installed(self.cat)
            self.assertEqual(C.LEAVE_OFF, {"mealie"})
            C.write_private(C.INSTALLED, json.dumps({"ids": ["paperless"], "answers": a}))    # the new version brings one that wants a login
            with contextlib.redirect_stdout(io.StringIO()) as o:
                self.assertEqual(tui.can_update(self.cat), 2)
            self.assertIn("needs your password", json.loads(o.getvalue())["errors"][0])
        C.ANSWERS.unlink(missing_ok=True)

    def test_unticked_app_is_switched_off(self):
        d = C.STACKS / "vaultwarden"
        d.mkdir(parents=True, exist_ok=True)
        (d / ".on").touch()
        p = Plan(self.cat, answers(self.cat, ["jellyfin"]), {"owner.password": "a-long-password"})
        self.assertEqual(p.leaving(), ["vaultwarden"])
        self.assertTrue(any("Vaultwarden" in w and "switched off" in w for w in p.warnings(64000, set(), [])))
        from engine.install import Job
        ids = [s["id"] for s in Job(self.cat, answers(self.cat, ["jellyfin"]), {"owner.password": "a-long-password"}).steps]
        self.assertLess(ids.index("off.vaultwarden"), ids.index("app.jellyfin"))
        C.write_private(C.STATE_DIR / "manifest.json", json.dumps({"apps": [{"id": "vaultwarden"}, {"id": "jellyfin"}]}))
        import engine.install as I
        old, I.docker = I.docker, lambda *a, **k: (0, "")
        try:
            Job(self.cat, answers(self.cat, ["jellyfin"]), {"owner.password": "a-long-password"})._off("vaultwarden")
        finally:
            I.docker = old
        self.assertEqual([a["id"] for a in C.read_json(C.STATE_DIR / "manifest.json", {})["apps"]], ["jellyfin"])
        (C.STATE_DIR / "manifest.json").unlink()
        self.assertFalse((d / ".on").exists())
        self.assertEqual(p.leaving(), [])

    def test_sorter_with_several_videos(self):
        """MakeMKV calls them title_t00 and so on. Nothing that could be a movie or an episode may end up between the junk. (With a very simple
        stand-in for guessit; the real one is tested on the pretend computer.)"""
        import importlib.util
        import re
        import types
        top = Path(tempfile.mkdtemp())
        fake = types.ModuleType("guessit")

        def guessit(name, opt=None):
            n = re.sub(r"\.\w{2,4}$", "", name)
            m = re.match(r"(.*?)[ .]*\((\d{4})\)", n)
            e = re.match(r"(.*?) S(\d+)E(\d+)", n)
            return {"title": e[1], "season": int(e[2]), "episode": int(e[3]), "type": "episode"} if e else {"title": m[1], "year": int(m[2]), "type": "movie"} if m else {"title": n, "type": "movie"}
        fake.guessit = guessit
        env = {**{k + "_DIR": str(top / k.lower()) for k in ("DROP", "MOVIES", "SHOWS", "ANIME", "AUDIOBOOKS", "DATA")}, "MIN_VIDEO_MB": "0", "ANILIST_URL": "http://127.0.0.1:9"}
        old, had = dict(os.environ), sys.modules.get("guessit")
        os.environ.update(env)
        sys.modules["guessit"] = fake
        try:
            spec = importlib.util.spec_from_file_location("sorter_under_test", Path(__file__).resolve().parents[1] / "modules/sorter/src/sorter.py")
            s = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(s)
        finally:
            os.environ.clear()
            os.environ.update(old)
            sys.modules.pop("guessit") if had is None else sys.modules.update(guessit=had)

        def disc(name, **files):
            d = top / "drop" / name
            d.mkdir(parents=True)
            for n, size in files.items():
                (d / f"{n}.mkv").write_bytes(b"\x1a\x45\xdf\xa3" + b"0" * size)
            return d
        d = disc("Metropolis (1927)", title_t00=90000, title_t01=900, title_t02=700)
        s.do(d, s.plan(d))
        got = sorted(str(p.relative_to(top / "movies")) for p in (top / "movies").rglob("*.mkv"))
        self.assertEqual(got, ["Metropolis (1927)/Metropolis (1927).mkv", "Metropolis (1927)/extras/title_t01.mkv", "Metropolis (1927)/extras/title_t02.mkv"])
        self.assertFalse((top / "drop/Leftovers").exists())
        d = disc("Some Show Disc 1", title_t00=9000, title_t01=8800, title_t02=9100)
        with self.assertRaisesRegex(s.Unsure, "could all be the main one"):
            s.plan(d)
        self.assertEqual(len(list(d.iterdir())), 3)
        d = disc("Nosferatu (1922)", CD1=9000, CD2=9000)
        self.assertEqual([b.name for _, b in s.plan(d)["moves"]], ["Nosferatu (1922)-cd1.mkv", "Nosferatu (1922)-cd2.mkv"])
        # Jellyfin hears which folders are new, not: look at everything again
        told = []
        s.JF_URL, s.JF_KEY = "http://x", "k"
        places, inside = ["/media/Movies", "/media/Shows"], [3]
        s.jf = lambda how, path, body=None: told.append((path, body)) or ({"TotalRecordCount": inside[0]} if path.startswith("/Items") else [{"Locations": places, "ItemId": "a"}] if how == "GET" else None)
        s.refresh_jellyfin({top / "movies/Metropolis (1927)"})
        self.assertEqual(told[-1], ("/Library/Media/Updated", {"Updates": [{"Path": "/media/Movies/Metropolis (1927)", "UpdateType": "Created"}]}))
        inside[0] = 0                                     # the first movie ever
        s.refresh_jellyfin({top / "movies/Metropolis (1927)"})
        self.assertEqual(told[-1][0], "/Library/Refresh")
        inside[0] = 3
        places.clear()                                    # a Jellyfin with other folders
        s.refresh_jellyfin({top / "movies/Metropolis (1927)"})
        self.assertEqual(told[-1][0], "/Library/Refresh")
        # two shows with one name
        for y in (2001, 2005):
            (top / f"shows/The Office ({y})").mkdir(parents=True)
        self.assertEqual(s.find_show(top / "shows", "The Office", 2005, True).name, "The Office (2005)")
        (top / "shows/The Office (2005)").rmdir()
        self.assertIsNone(s.find_show(top / "shows", "The Office", 2005, True))
        self.assertEqual(s.find_show(top / "shows", "The Office", 2005).name, "The Office (2001)")       # the year was only looked up: he has just one

    def test_why_an_app_stops(self):
        from engine.install import why
        log = """[init-migrations] Apply database migrations...
[2026-12-23 08:36:43,816] [ERROR] [checks] upgrade check failed
SystemCheckError: System check identified some issues:
ERRORS:
?: (E002) Cannot upgrade to version 3 from this version.
\tHINT: Upgrading can only be performed from v2.20.15.
wrong password for sam: error
s6-rc: warning: unable to start service init-migrations: command exited 1
/run/s6/basedir/scripts/rc.init: fatal: stopping the container."""
        said = why(log)
        self.assertIn("Cannot upgrade to version 3", said)
        self.assertIn("only be performed from v2.20.15", said)
        self.assertNotIn("s6", said)
        self.assertNotIn("sam", said)
        self.assertEqual(why("just this one line here\n"), "just this one line here")
        self.assertEqual(why(""), "nothing")
        self.assertEqual(why("Error: not found, name:tag\nError: not found, name:tag"), "Error: not found, name:tag")         # Docker says it twice

    def test_scan_before_sorting(self):
        """With a pretend scanner: a find stays out of the library, too big is sorted but never called scanned, and a scanner that's off doesn't stop everything."""
        import importlib.util
        import socketserver
        import struct
        import threading
        import types
        top, asked = Path(tempfile.mkdtemp()), []

        class Clam(socketserver.BaseRequestHandler):
            def handle(self):
                b = b""
                while not b.endswith(b"\0") or b.startswith(b"zINSTREAM") and not b.endswith(b"\0\0\0\0"):
                    b += self.request.recv(1 << 16)
                asked.append(b[:10])
                if b == b"zPING\0":
                    r = b"PONG"
                elif b.startswith(b"zSCAN "):
                    p = Path(os.fsdecode(b[6:-1]))
                    r = str(p).encode() + (b": File path check failure: Permission denied. ERROR" if "closed" in p.name else b": Eicar-Test-Signature FOUND" if b"BAD" in p.read_bytes() else b": OK")
                else:
                    n = struct.unpack(">I", b[10:14])[0]
                    r = b"stream: Eicar-Test-Signature FOUND" if b"BAD" in b[14:14 + n] else b"stream: OK"
                self.request.sendall(r + b"\0")
        fake = types.ModuleType("guessit")
        fake.guessit = lambda name, opt=None: {"title": name.rsplit(".", 1)[0].split(" (")[0], "year": 1968, "type": "movie"}
        old, had = dict(os.environ), sys.modules.get("guessit")
        os.environ.update({**{k + "_DIR": str(top / k.lower()) for k in ("DROP", "MOVIES", "SHOWS", "ANIME", "AUDIOBOOKS", "DATA")}, "MIN_VIDEO_MB": "0", "ANILIST_URL": "http://127.0.0.1:9", "WAIT_MINUTES": "0"})
        sys.modules["guessit"] = fake
        try:
            spec = importlib.util.spec_from_file_location("sorter_scanning", Path(__file__).resolve().parents[1] / "modules/sorter/src/sorter.py")
            s = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(s)
        finally:
            os.environ.clear()
            os.environ.update(old)
            sys.modules.pop("guessit") if had is None else sys.modules.update(guessit=had)
        for d in ("drop", "movies", "data"):
            (top / d).mkdir()
        s.WAIT_S, s.is_anime = -1, lambda *a: False
        head = b"\x1a\x45\xdf\xa3"
        st = {}

        def rounds(name, data=b"", n=2):
            f = top / "drop" / name
            f.parent.mkdir(exist_ok=True)
            f.write_bytes(head + data)
            for _ in range(n):
                s.once(st)
            return (json.loads(x) for x in (top / "data/events.jsonl").read_text().splitlines()[-1:]) if (top / "data/events.jsonl").exists() else iter(())
        self.assertEqual(next(rounds("One (1968).mkv"))["scan"], "no")                       # no scanner chosen: sorted, and it says so
        srv = socketserver.ThreadingTCPServer(("127.0.0.1", 0), Clam)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        s.CLAMAV = "127.0.0.1:%d" % srv.server_address[1]
        self.assertEqual(next(rounds("Two (1968).mkv"))["scan"], "checked")
        e = next(rounds("Three (1968)/Three (1968).mkv", b"BAD"))
        self.assertEqual((e["kind"], "Eicar" in e["why"], (top / "drop/Three (1968)/Three (1968).mkv").exists(), (top / "movies/Three (1968)").exists()), ("virus", True, True, False))
        self.assertIn("Don't open it", (top / "drop" / s.NOTE).read_text())
        e = next(rounds("Four closed (1968).mkv", b"BAD"))
        self.assertEqual(e["kind"], "virus")                                                  # the scanner couldn't open it itself, so it was handed over
        s.SCAN_MAX = 10
        e = next(rounds("Five (1968).mkv", b"x" * 20))
        self.assertEqual((e["scan"], e["scan_text"]), ("no", "not scanned: bigger than 2 GB"))
        s.CLAMAV = "127.0.0.1:9"
        list(rounds("Six (1968).mkv"))
        self.assertTrue((top / "drop/Six (1968).mkv").exists())
        self.assertIn("Waiting for the virus scanner", (top / "drop" / s.NOTE).read_text())
        st["seen"]["Six (1968).mkv"]["no_scanner"] -= s.SCANNER_PATIENCE
        s.once(st)
        e = json.loads((top / "data/events.jsonl").read_text().splitlines()[-1])
        self.assertEqual((e["text"][:3], e["scan"], "didn't answer" in e["scan_text"]), ("Six", "no", True))
        list(rounds("Seven (1968).mkv"))                                                      # a later one waits again, also when the scanner was off before
        self.assertTrue((top / "drop/Seven (1968).mkv").exists())
        self.assertEqual(sorted(p.name for p in (top / "movies").iterdir()), [f"{x} (1968)" for x in ("Five", "One", "Six", "Two")])

    def test_wishlist(self):
        """Strangers reach nothing until the owner says yes, and then only the wishlist. Whoever wished hears it when it's there."""
        import importlib.util
        from types import SimpleNamespace
        spec = importlib.util.spec_from_file_location("wishes_under_test", Path(__file__).resolve().parents[1] / "modules/wishlist/src/wishes.py")
        w = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(w)
        t = Path(tempfile.mkdtemp())
        w.FILE, w.SETTINGS, w.keep_looking = t / "wishes.json", t / "s.json", lambda: None
        w.SETTINGS.write_text(json.dumps({"jellyfin": "http://x", "address": "http://192.0.2.5:8096", "key": "k"}))
        sent, lib, asked = [], [], []
        libs = [{"ItemId": "m1", "Locations": ["/media/Music"]}, {"ItemId": "x", "Locations": ["/somewhere/else"]}]
        (t / "music/disc").mkdir(parents=True)
        w.start(SimpleNamespace(OWNER=1, CFG={"owner_name": "sam"}, bots=SimpleNamespace(wish=lambda: "1", main=lambda: "1", token=lambda n: n + ":x", every=lambda: {"1": {"can": ["status"], "name": "@one_bot"}}), base=lambda t: "bot-" + t,
                                manifest=lambda: {"folders": {"music": {"path": str(t / "music")}}}, load=lambda p, d: json.loads(Path(p).read_text()) if Path(p).exists() else d, tg=lambda m, **k: sent.append((m, k))))

        def jf(method, path, body=None):
            if "RemoteSearch" in path:
                kind = "Movie" if path.endswith("Movie") else "Series"
                return [{"Name": "Metropolis", "ProductionYear": 1927, "ProviderIds": {"Tmdb": "19"}, "ImageUrl": "https://x/p.jpg", "Overview": "A <city>"}] if kind == "Movie" and "etropolis" in body["SearchInfo"]["Name"] else []
            if path == "/Library/VirtualFolders":
                return libs
            if "ParentId" in path or path == "/Library/Refresh":
                asked.append((method, path))
                return {"TotalRecordCount": len(lib)}
            return {"Items": [i for i in lib if i["Type"] in path.split("IncludeItemTypes=")[1].split("&")[0]]}
        w.jf = jf
        w.mb = lambda what, query: {"recordings": [
            {"title": "Moonlight Song (Remastered 2011)", "artist-credit": [{"name": "The Tests"}], "first-release-date": "1975-11", "releases": [{"release-group": {"id": "g1"}}] * 3},
            {"title": "Moonlight Song", "artist-credit": [{"name": "Covers"}], "releases": [{}]},
            {"title": "Moonlight Song", "artist-credit": [{"name": "The Tests"}], "first-release-date": "1974", "releases": []}]} if what == "recording" and "tests" in query else {}

        def said(n):
            return sent[n][1].get("text") or sent[n][1].get("caption") or ""

        def text(who, x, kind="private"):
            sent.clear()
            return w.message({"from": {"id": who, "first_name": f"P<{who}>"}, "chat": {"type": kind}, "text": x})

        def press(who, data):
            sent.clear()
            w.button({"id": "q", "from": {"id": who}, "data": data})
            return next(k.get("text", "") for m, k in sent if m == "answerCallbackQuery")

        def buttons():
            return [b["callback_data"] for _, k in sent for row in k.get("reply_markup", {}).get("inline_keyboard", []) for b in row]
        self.assertFalse(text(1, "/status"))                                                  # the owner's other commands go on to the server watch
        self.assertTrue(text(7, "/status"))                                                   # a stranger's never do
        self.assertEqual([k["chat_id"] for _, k in sent], [7, 1])
        self.assertIn("P&lt;7&gt;", said(1))
        self.assertEqual(buttons(), ["w:yes:7", "w:no:7"])
        text(7, "Metropolis")
        self.assertEqual(sent, [])                                                             # asked once is enough
        press(7, "w:yes:7")
        self.assertFalse(w.may(7))                                                             # you can't let yourself in
        press(1, "w:yes:7")
        self.assertTrue(w.may(7))
        self.assertTrue(text(7, "/docker"))
        self.assertNotIn("container", str(sent))
        text(7, "Metropolis 1927")
        see = buttons()[0]
        press(8, see)
        self.assertEqual(len(sent), 1)                                                         # somebody else gets nothing out of that button
        press(7, see)
        self.assertEqual((sent[0][0], "A &lt;city&gt;" in said(0)), ("sendPhoto", True))
        put = buttons()[0]
        self.assertEqual(press(7, put), "Added")
        self.assertEqual([(m, k["chat_id"]) for m, k in sent if m != "answerCallbackQuery"], [("sendMessage", 7), ("sendPhoto", 1)])     # the owner gets it with the buttons to answer
        self.assertIn("w:here:", " ".join(buttons()))
        self.assertIn("already", press(7, put))
        self.assertEqual(press(1, put), "Added")                                               # two people, one wish
        self.assertEqual(len(w.S["wishes"]), 1)
        sent.clear()
        w.arrived()
        self.assertEqual(sent, [])
        scans = lambda: sum(m == "POST" for m, _ in asked)                                      # noqa: E731
        self.assertEqual(scans(), 0)                                                           # an empty library and an empty folder: nothing to scan
        (t / "music/disc/one.mp3").write_text("x")
        w.arrived()
        w.arrived()
        self.assertEqual(scans(), 1)                                                           # the first disc: once
        (t / "music/disc/two.mp3").write_text("x")
        w.arrived()
        self.assertEqual(scans(), 2)
        lib.append({"Type": "Movie", "Name": "Metropolis", "ProductionYear": 1927, "ProviderIds": {"Tmdb": "19"}})
        w.arrived()
        w.arrived()
        self.assertEqual([k["chat_id"] for _, k in sent], [7, 1])                              # each of them once
        self.assertIn("http://192.0.2.5:8096", said(0))
        press(7, see)
        self.assertIn("in Jellyfin already", said(0))
        self.assertEqual(json.loads(w.FILE.read_text())["people"]["7"]["ok"], True)
        # music, when the name isn't a movie
        text(7, "Moonlight tests")
        self.assertEqual((len(buttons()), "can't find" in said(0)), (1, True))
        self.assertTrue(buttons()[0].startswith("w:music:"))
        sent.clear()
        w.find(7, "moonlight tests", True)
        rows = [b["text"] for row in sent[0][1]["reply_markup"]["inline_keyboard"] for b in row]
        self.assertEqual(rows, ["🎵 The Tests: Moonlight Song (Remastered 2011) (1974)", "🎵 Covers: Moonlight Song"])              # one line a song, the best known first
        pick, real = buttons()[0], w.mb
        w.mb = lambda what, query: real(what, query) if what == "recording" else (_ for _ in ()).throw(OSError("busy"))
        self.assertEqual(len(w.music("moonlight tests")), 2)                                  # half an answer is better than none
        with self.assertRaises(OSError):
            w.music("something else")                                                          # but "not found" has to be true
        w.mb = real
        press(7, pick)
        self.assertIn("/release-group/g1/", sent[0][1]["photo"])
        press(7, buttons()[0])
        self.assertEqual([k["chat_id"] for m, k in sent if m != "answerCallbackQuery"], [7, 1])
        song = next(x for x in w.S["wishes"] if x["kind"] == "t")
        ask = buttons()
        self.assertEqual([x.split(":")[1] for x in ask], ["busy", "here", "lost", "off"])
        # the owner's answers: whoever wished hears it, the others don't
        w.S["people"]["9"] = {"name": "Nine", "ok": True, "at": 0}
        for x in ask[:3]:
            press(7, x)                                                                        # only the owner answers
        self.assertFalse(song.get("state"))
        self.assertIn("told P<7>", press(1, ask[0]))
        self.assertEqual([(k["chat_id"], "looking for" in str(k)) for m, k in sent if m != "answerCallbackQuery"], [(7, True)])
        self.assertEqual(press(1, ask[0]), "Already done.")
        press(1, ask[2])
        self.assertIn("couldn't find", said(0))
        text(9, "/wishes")                                                                     # everybody sees it, under its own heading
        self.assertIn("Not found yet", said(0))
        press(9, buttons()[0])
        self.assertEqual([x.split(":")[1] for x in buttons()], ["me"])
        self.assertEqual(press(9, buttons()[0]), "Added")
        self.assertIn("couldn't find it so far", press(9, "w:me:" + song["id"]))
        w.SETTINGS.write_text(json.dumps({"jellyfin": "http://x", "address": "http://192.0.2.5:8096", "key": "k", "all": False}))
        w.S["people"]["10"] = {"name": "Ten", "ok": True, "at": 0}
        text(10, "/wishes")                                                                    # or only their own
        self.assertIn("empty", said(0))
        self.assertIn("isn't on the list", press(10, "w:open:" + song["id"]))
        # the right title by somebody else isn't it
        lib.append({"Type": "Audio", "Name": "Moonlight Song", "Artists": ["Covers"]})
        sent.clear()
        w.arrived()
        self.assertEqual(sent, [])
        lib.append({"Type": "Audio", "Name": "Moonlight song", "Artists": ["The Tests", "Guest"]})
        w.arrived()
        self.assertEqual([k["chat_id"] for _, k in sent], [7, 9, 1])
        self.assertIn("told P&lt;7&gt;, Nine", said(2))
        self.assertEqual(scans(), 2)                                                           # from then on Jellyfin sees new files itself
        text(9, "/ready")
        self.assertTrue("Moonlight" in said(0) and "Metropolis" not in said(0))
        # by hand, and nothing gets lost when Telegram is away
        w.add(7, {"kind": "a", "title": "Don’t Stop", "year": None, "tmdb": "", "artists": ["The Tests"], "picture": ""})
        disc = w.S["wishes"][-1]
        self.assertTrue(w.same(disc, {"kind": "a", "title": "Don't stop [Deluxe Edition]", "artists": ["the tests"]}))
        real, w.W.tg = w.W.tg, lambda m, **k: (_ for _ in ()).throw(OSError("away"))
        w.button({"id": "q", "from": {"id": 1}, "data": "w:here:" + disc["id"]})
        self.assertEqual([x["to"] for x in w.S["mail"]], [7])
        w.W.tg = real
        sent.clear()
        w.arrived()
        self.assertEqual(([k["chat_id"] for _, k in sent], "is on the server now" in said(0), w.S["mail"]), ([7], True, []))
        w.add(7, {**disc, "title": "Another"})
        press(1, "w:off:" + w.S["wishes"][-1]["id"])
        self.assertIn("took", said(0))
        self.assertFalse([x for x in w.S["wishes"] if not x.get("done")])
        # with a bot of its own, the owner's news comes through the server bot until they opened the new one
        import io
        import urllib.error
        told = []
        w.W.tell = lambda t: told.append(t)
        one = vars(w.W.bots).copy()
        w.W.bots.wish, w.W.bots.every = lambda: "2", lambda: {"1": {"can": ["status"]}, "2": {"can": []}}
        text(7, "/start")
        self.assertEqual(sent[0][1]["bot"], "bot-2:x")
        self.assertTrue(text(1, "/status"))
        w.W.tg = lambda m, **k: (_ for _ in ()).throw(urllib.error.HTTPError("u", 403, "no", {}, io.BytesIO()))
        w.say(1, "news")
        w.say(7, "news")
        self.assertEqual((len(told), "press Start" in told[0]), (1, True))
        w.W.tg = real
        vars(w.W.bots).update(one)
        w.SETTINGS.write_text(json.dumps({"jellyfin": "http://x", "key": "k"}))
        # the People page: a switch per person, also for buttons from before it was switched
        wish = lambda k: w.add(7, {**disc, "kind": k, "title": "New " + k, "tmdb": "", "artists": ["x"]})             # noqa: E731
        self.assertEqual([x["can"] for x in w.people()["people"] if x["id"] == "7"], [["films", "music", "all"]])
        self.assertTrue(w.person("7", {"can": ["music", "root"]})[0])
        self.assertEqual((w.S["people"]["7"]["can"], wish("m")[:12], wish("t")), (["music"], "You can look", "Added"))
        self.assertEqual({7 in x["by"] for x in w.seen_by(7)}, {True})
        real, w.music, w.search = w.music, lambda x: [], lambda x: self.fail("looked for a movie")
        text(7, "anything")
        w.music = real
        w.person("7", {"can": []})
        text(7, "anything")
        self.assertIn("not add", said(0))
        self.assertEqual((w.person("7", {"name": " <b>Kim</b>\n "}), w.called(7)), ((True, "Saved."), "b Kim /b"))
        for bad in ({"name": " <> "}, {}, {"can": "all"}, {"on": "yes"}, {"ok": True}):
            self.assertFalse(w.person("7", bad)[0], bad)
        self.assertFalse(w.person("12345", {"on": True})[0])
        self.assertTrue(w.person("9", {"remove": True})[0])
        self.assertFalse(w.may(9) or [x for x in w.S["wishes"] if 9 in x["by"] or not x["by"]])
        press(1, "w:no:7")
        self.assertFalse(w.may(7) or w.can(7, "music"))
        self.assertTrue(text(1, "hello", "group"))                                             # in a group it says nothing
        self.assertEqual(sent, [])
        for x in ("w", "w:add:zz:0", "w:see:zz:99", "w:off:zz", "w:busy:zz", "w:music:zz", "w:open:", "w:yes:999", "", "x:y:z"):
            press(1, x)
        w.S["people"] = {"7": w.S["people"]["7"]}
        self.assertEqual(len([p for p in range(100, 130) if (text(p, "hi"), bool(sent))[1]]), w.MOST["new_people"] - 1)      # strangers can't flood the owner

    def test_wishlist_bots(self):
        """One bot or two, and back to one, also when the second token is still saved."""
        one, two = "1234567:" + "a" * 35, "7654321:" + "b" * 35
        for own, token, wrong in (("false", "", 0), ("true", "", 1), ("true", one, 1), ("true", two, 0), ("false", two, 0), ("false", one, 0)):
            a = answers(self.cat, ["jellyfin", "watch", "wishlist"])
            a["apps"]["watch"]["settings"] = {"WATCH_OWNER": "424242"}
            a["apps"]["wishlist"]["settings"] = {"WISH_OWN": own}
            p = Plan(self.cat, a, {"owner.password": "a-long-password", "watch.WATCH_TOKEN": one, "wishlist.WISH_TOKEN": token})
            self.assertEqual(len([e for e in p.errors() if e["app"] == "wishlist"]), wrong, (own, token))

    def test_watch_messages(self):
        """A message Telegram can't read the markup of still arrives, and /docker puts what's broken on top."""
        import importlib.util
        import io
        import types
        import urllib.error
        t = Path(tempfile.mkdtemp())
        for n in ("watch.py", "newer.py", "bots.py"):
            shutil.copy(Path(__file__).resolve().parents[1] / "modules/watch/src" / n, t)
        (t / "settings.json").write_text(json.dumps({"token": "x", "owner": 1, "manifest": str(t / "m.json"), "auto_update": False, "docker_config": str(t), "state": str(t)}))
        had = {n: sys.modules.get(n) for n in ("dash", "updates", "psutil", "newer", "bots", "control", "models")}
        sys.modules.update({n: types.ModuleType(n) for n in had})
        spec = importlib.util.spec_from_file_location("bots", t / "bots.py")
        sys.modules["bots"] = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(sys.modules["bots"])
        try:
            spec = importlib.util.spec_from_file_location("watch_under_test", t / "watch.py")
            w = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(w)
        finally:
            for n, m in had.items():
                sys.modules.pop(n) if m is None else sys.modules.update({n: m})
        sent = []

        def tg(how, **k):
            sent.append(k)
            if "parse_mode" in k:
                raise urllib.error.HTTPError("u", 400, "bad", {}, io.BytesIO())
        w.tg, w.OWNER, w.wishes, w.bots.W = tg, 1, None, w
        w.tell("<b>found</b> a &amp; b <i>cut")
        self.assertEqual((sent[-1]["text"], w.OUTBOX), ("found a & b cut", []))
        w.containers = lambda: {"a": {"state": "running", "status": "Up", "health": ""}, "b": {"state": "exited", "status": "Exited (1)", "health": ""},
                                "c": {"state": "running", "status": "Up", "health": "starting"}}
        self.assertEqual([x[0] for x in w.docker_text().splitlines()[2:]], ["🔴", "🟡", "🟢"])
        w.containers = lambda: None
        self.assertIn("isn't running", w.docker_text())
        # restarting from the phone: only the owner, only after a fresh Yes, and never a switch-off button
        import threading
        did, done = [], threading.Event()
        w.tg = lambda how, **k: sent.append({"how": how, **k})
        w.dash.act = lambda *a: (did.append(a), done.set(), (True, "ok"))[2]
        (t / "m.json").write_text(json.dumps({"apps": [{"id": "films", "title": "Films", "url": "", "kind": "app", "containers": ["a"], "stack": "/x"}], "drives": [], "folders": {}}))

        def say(x, who=1):
            sent.clear()
            w.update({"message": {"from": {"id": who}, "chat": {"type": "private"}, "text": x}}, 5, "x")

        def press(data, who=1):
            sent.clear()
            done.clear()
            w.update({"callback_query": {"id": "q", "from": {"id": who}, "data": data}}, 6, "x")
            return next((k.get("text", "") for k in sent if k["how"] == "answerCallbackQuery"), None)

        def buttons():
            return [b["callback_data"] for k in sent for r in k.get("reply_markup", {}).get("inline_keyboard", []) for b in r]
        say("/restart", 2)
        self.assertEqual(sent, [])
        say("/restart")
        menu = buttons()
        self.assertEqual(menu, ["s:ask:restart:films", "s:ask:docker:restart", "s:ask:reboot:"])
        for x in menu:
            self.assertIsNone(press(x, 2))
            press(x)
            sure = buttons()[0]
            self.assertEqual(did, [])
            self.assertIsNone(press(sure, 2))
            old = sure.rsplit(":", 1)[0]
            for bad in (old + ":100", old, old + ":99999999999"):
                self.assertIn("too old", press(bad))
            self.assertEqual(did, [])
            self.assertEqual(press(sure), "On its way.")
            self.assertTrue(done.wait(5))
            self.assertEqual(did.pop(), tuple(x.split(":")[2:4]))
            self.assertEqual(next(k["offset"] for k in sent if k["how"] == "getUpdates"), 6)       # or a restart would repeat itself
        for x in ("s:do:docker:stop:1", "s:up:reboot::1", "s:ask:restart:nope", "s:", "s:no", "x"):
            press(x) if x != "s:up:reboot::1" else None
        self.assertEqual(did, [])
        # a warning has the button that solves it, and pressing it later does no harm
        w.containers = lambda: {"a": {"state": "exited", "status": "", "health": ""}}
        sent.clear()
        w.alert("app:films", True, "Films is down.", button=("▶️ Start", "s:up:restart:films"))
        self.assertEqual(buttons(), ["s:up:restart:films"])
        press("s:up:restart:films")
        self.assertTrue(done.wait(5))
        did.clear()
        w.containers = lambda: {"a": {"state": "running", "status": "Up", "health": ""}}
        self.assertEqual(press("s:up:restart:films"), "It's running already.")
        self.assertEqual(did, [])

    def test_names_in_other_alphabets(self):
        self.assertEqual((C.slug("Front door"), C.slug("")), ("front_door", "x"))
        a, b = C.slug("Дверь 1"), C.slug("Сад 1")
        self.assertNotEqual(a, b)
        self.assertRegex(a, r"^[a-z0-9_]+$")

    def test_backup_and_back(self):
        """Makes a real backup of a pretend app and puts it back: the database, a file in a closed folder, an empty folder and a link."""
        import shutil
        import sqlite3
        if not (shutil.which("zstd") and shutil.which("rsync")):
            self.skipTest("no zstd or rsync")
        src, top = Path(__file__).resolve().parents[1] / "modules/backup/src", Path(tempfile.mkdtemp())
        app, st = top / "old apps/x", top / "status.json"
        (app / "closed").mkdir(parents=True)
        (app / "empty").mkdir()
        (app / "cache").mkdir()
        (app / "cache/big").write_text("no")
        (app / "closed/key").write_text("secret 1")
        (app / "link").symlink_to("closed/key")
        db = sqlite3.connect(app / "x.db")
        db.executescript("create table t(a); insert into t values('kept');")
        db.close()
        (app / "closed").chmod(0o700)
        (top / "state").mkdir()
        (top / "state/answers.json").write_text('{"apps": {"x": {}}}')
        cfg = {"out": str(top / "out"), "uid": os.getuid(), "gid": os.getgid(), "keep": [str(top / "state")], "copy": [], "mounts": [], "stacks": str(top / "stacks"), "state": str(top / "state"),
               "home": "/home/x", "folders": {}, "apps": [{"id": "x", "paths": [str(app)], "exclude": ["cache"]}]}
        c = top / "backup.json"
        c.write_text(json.dumps(cfg))
        env = {**os.environ, "BACKUP_CONFIG": str(c), "BACKUP_STATUS": str(st)}

        def go(prog, *a):
            return subprocess.run([sys.executable, str(src / prog), *map(str, a)], env=env, capture_output=True, text=True)
        r = go("backup.py")
        self.assertTrue(json.loads(st.read_text())["ok"], r.stdout + r.stderr)
        file = next((top / "out/settings").glob("homelab-????-??-??.tar.zst"))
        names = subprocess.run(["tar", "--zstd", "-tf", str(file)], capture_output=True, text=True).stdout.splitlines()
        self.assertIn("backup.json", names)
        self.assertFalse([n for n in names if n.startswith("./") or "cache/big" in n], names)
        # one app back: what it has now is set aside
        (app / "closed/key").write_text("spoiled")
        r = go("restore.py", "x", "--yes")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual((app / "link").read_text(), "secret 1")
        self.assertEqual((app / "closed").stat().st_mode & 0o777, 0o700)
        self.assertTrue((app / "empty").is_dir())
        self.assertEqual(sqlite3.connect(app / "x.db").execute("select a from t").fetchall(), [("kept",)])
        self.assertEqual(next(app.parent.glob("x.before-restore-*/closed/key")).read_text(), "spoiled")
        # a new computer, with other folders: only where nothing is yet
        cfg["apps"][0]["paths"] = [str(top / "new apps/x")]
        c.write_text(json.dumps(cfg))
        (top / "new apps/x/empty").mkdir(parents=True)
        self.assertEqual(go("restore.py", "x", "--stage", "bring", "--file", file).returncode, 0)
        self.assertEqual((top / "new apps/x/closed/key").read_text(), "secret 1")
        (top / "new apps/x/closed/key").write_text("newer")
        self.assertEqual(go("restore.py", "x", "--stage", "bring", "--file", file).returncode, 3)
        self.assertEqual((top / "new apps/x/closed/key").read_text(), "newer")
        # something is missing: said, and the good one of today stays
        good = file.read_bytes()
        cfg["apps"].append({"id": "y", "paths": [str(top / "gone")]})
        c.write_text(json.dumps(cfg))
        go("backup.py")
        self.assertFalse(json.loads(st.read_text())["ok"])
        self.assertEqual(file.read_bytes(), good)
        self.assertTrue(list((top / "out/settings").glob("*.not-whole.tar.zst")))

    def test_backups_worth_keeping(self):
        from datetime import date, timedelta
        import importlib.util
        os.environ["BACKUP_CONFIG"] = TMP + "/b.json"
        Path(TMP + "/b.json").write_text(json.dumps({"out": TMP}))
        spec = importlib.util.spec_from_file_location("backup_src", Path(__file__).resolve().parents[1] / "modules/backup/src/backup.py")
        b = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(b)
        have, day = [], date(2025, 1, 10)
        while day <= date(2026, 12, 22):                  # two years, one night after the other
            have.append(day)
            kept = b.worth_keeping(have, day)
            have = sorted(set().union(*kept.values()))
            day += timedelta(1)
        self.assertEqual({k: len(v) for k, v in kept.items()}, {"daily": 7, "weekly": 8, "monthly": 12})
        self.assertEqual(sorted(kept["monthly"])[0], date(2026, 1, 1))
        self.assertIn(date(2026, 12, 22), have)
        # it was off for months: what's there stays, nothing recent is needed to keep it
        old = [date(2026, 8, 3), date(2026, 8, 20), date(2026, 12, 22)]
        self.assertEqual(sorted(set().union(*b.worth_keeping(old, date(2026, 12, 22)).values())), [date(2026, 8, 3), date(2026, 12, 22)])

    def test_your_own_changes_stay(self):
        cat = Catalog(packs=False)
        a = {"apps": {"mealie": {"mode": "install"}}, "folders": {"_main": "/tmp/x", "appdata": "/tmp/x/apps"}, "owner": {"name": "sam"}}
        d = C.STACKS / "mealie"
        self.assertEqual(Plan(cat, a, {}).write("mealie"), [])
        (d / "compose.override.yml").write_text("services: {mealie: {cpus: 1}}\n")
        (d / ".env").write_text((d / ".env").read_text() + "MY_OWN=1 2\n")
        self.assertEqual(Plan(cat, a, {}).write("mealie"), [])
        e = read_env(d / ".env")
        self.assertEqual((e["MY_OWN"], e["COMPOSE_FILE"].split(":")[-1]), ("1 2", "compose.override.yml"))
        self.assertTrue((d / "compose.override.yml").exists())
        (d / "compose.yml").write_text("# mine\n")
        notes = Plan(cat, a, {}).write("mealie")
        self.assertIn("You had changed compose.yml", notes[0])
        self.assertEqual(next(d.glob("compose.yml.yours-*")).read_text(), "# mine\n")
        self.assertIn("mealie", (d / "compose.yml").read_text())
        self.assertEqual(read_env(d / ".env")["MY_OWN"], "1 2")
        __import__("shutil").rmtree(d)

    def test_another_folder_on_a_second_run(self):
        """Apps that would suddenly be empty: said before anything happens, not after."""
        cat, top = Catalog(packs=False), Path(tempfile.mkdtemp())
        a = {"apps": {"mealie": {"mode": "install"}}, "folders": {"_main": str(top), "appdata": str(top / "one")}, "owner": {"name": "sam"}}
        Plan(cat, a, {}).write("mealie")
        (C.STACKS / "mealie/.on").touch()
        (top / "one/mealie").mkdir(parents=True, exist_ok=True)
        (top / "one/mealie/mealie.db").write_text("x")
        try:
            warn = lambda: [x for x in Plan(cat, {**a, "folders": {"_main": str(top), "appdata": str(top / "two")}}, {}).warnings(16000, set(), []) if "start empty" in x]      # noqa: E731
            self.assertEqual([x[0] for x in warn()], ["!"])
            (top / "one/mealie").rename(top / "moved")
            self.assertEqual(warn(), [])
        finally:
            __import__("shutil").rmtree(C.STACKS / "mealie")

    def test_camera_password_stays_the_same(self):
        cat = Catalog(packs=False)
        a = {"apps": {"frigate": {"mode": "install", "settings": {"CAMERAS": [{"id": "1", "name": "Door", "brand": "tapo", "address": "192.0.2.5", "user": "me@x", "password": ""}]}}}, "owner": {"name": "sam"}}
        Plan(cat, a, {"frigate.CAMERAS.1.password": "p@ss %41 word#"}).write("frigate")
        one = read_env(C.STACKS / "frigate/.env")
        for _ in range(2):
            Plan(cat, a, {}).write("frigate")
        self.assertEqual(one, read_env(C.STACKS / "frigate/.env"))
        self.assertEqual(one["FRIGATE_CAM_DOOR_PASSWORD"], "p%40ss%20%2541%20word%23")
        __import__("shutil").rmtree(C.STACKS / "frigate")

    def test_own_group_name(self):
        """Somebody's own Paperless, in a folder called paperless, must never look like a leftover of ours."""
        cat = Catalog(packs=False)
        p = Plan(cat, {"apps": {"paperless": {"mode": "install"}}}, {})
        self.assertEqual(p.project("paperless"), "homelab-paperless")
        theirs = {"name": "paperless-webserver-1", "image": "x", "state": "running", "ports": "", "project": "paperless", "ours": False}
        self.assertFalse([x for x in p.warnings(16000, set(), [theirs]) if x[0] == "!"])
        self.assertTrue([x for x in p.warnings(16000, set(), [theirs | {"project": "homelab-paperless"}]) if x[0] == "!"])
        d = C.STACKS / "paperless"                    # made by an earlier version, and running: it keeps its name
        d.mkdir(parents=True, exist_ok=True)
        old = (d / ".env").read_text() if (d / ".env").exists() else None
        try:
            (d / ".env").write_text("COMPOSE_PROJECT_NAME=paperless\n")
            self.assertEqual(p.project("paperless"), "homelab-paperless")
            (d / ".on").touch()
            self.assertEqual(p.project("paperless"), "paperless")
        finally:
            (d / ".on").unlink(missing_ok=True)
            (d / ".env").unlink() if old is None else (d / ".env").write_text(old)

    def test_apps_that_were_already_there(self):
        """On a computer that already runs these apps: seen, named and left alone. Also when this person may not use Docker yet."""
        import engine.system as S
        old = S.docker_ready, S.docker, S.root, S.sudo_ok
        line = json.dumps({"Names": "jellyfin", "Image": "jellyfin/jellyfin", "State": "running", "Ports": "", "Labels": "com.docker.compose.project.working_dir=/home/sam/docker/jellyfin"})
        try:
            for how in ("", "group"):
                S.docker_ready, S.sudo_ok = lambda *a, **k: how, lambda *a, **k: True
                S.docker = lambda *a, **k: (0, line) if not how else (1, "not allowed")
                S.root = lambda cmd, **k: (0, line) if how and cmd[0] == "docker" else (1, "")
                found = S.containers()
                self.assertEqual([(c["name"], c["ours"]) for c in found], [("jellyfin", False)])
                p = Plan(self.cat, answers(self.cat, ["jellyfin", "mealie"]), {"owner.password": "a-long-password"})
                hard = [w for w in p.warnings(16000, set(), found) if w.startswith("!")]
                self.assertEqual((len(hard), p.blocked), (1, {"jellyfin"}))
        finally:
            S.docker_ready, S.docker, S.root, S.sudo_ok = old

    def test_waits_while_an_app_is_busy(self):
        import engine.install as I
        clock, lines = [0.0], [0]

        class T:
            time = staticmethod(lambda: clock[0])

            @staticmethod
            def sleep(s):
                clock[0] += s

        class A(I.App):
            def __init__(self, talks_until):
                self.module, self.job, self.talks = self_cat.modules["jellyfin"], type("J", (), {"detail": lambda s, t: None})(), talks_until

            def compose(self, *a, **kw):
                return (0, "running") if a[0] == "ps" else (0, f"line {int(clock[0]) if clock[0] < self.talks else 'last'}")
        self_cat, old = self.cat, I.time
        I.time = T
        try:
            self.assertTrue(A(9999).wait_until(lambda: clock[0] > 540, 180))           # nine minutes, but it keeps talking
            clock[0] = 0.0
            self.assertFalse(A(100).wait_until(lambda: clock[0] > 540, 180))           # silent: gives up in time
            self.assertLess(clock[0], 260)
            clock[0] = 0.0
            self.assertFalse(A(1e9).wait_until(lambda: False, 180))                    # talks for ever: half an hour, no more
            self.assertLess(clock[0], 1820)
        finally:
            I.time = old

    def test_last_page(self):
        from engine.install import Job
        import engine.install as I
        j = Job(self.cat, answers(self.cat, ["jellyfin", "immich", "backup"]), {"owner.password": "a-long-password"})
        for s in j.steps:
            s["status"] = "ok"
        h = next(x for x in self.cat.modules["backup"].hooks() if hasattr(x, "last"))
        self.cat.modules["backup"].hooks = lambda: [h]          # the same one every time, so the stand-in below is really used
        self.addCleanup(lambda: self.cat.modules["backup"].__dict__.pop("hooks"))
        j._close()
        j.state = "done"
        c = next(x for x in j.public()["cards"] if x["id"] == "backup")
        said = json.dumps(c)
        for x in ("7 days", "8 Sundays", "first one of every month", "NOT in this computer", "passwords of all your apps", "sudo systemctl start homelab-backup", "Photos"):
            self.assertIn(x, said)
        good = {"n": 0}

        h.STATUS = TMP + "/status.json"

        def fake(cmd, **kw):
            good["n"] += 1
            Path(h.STATUS).write_text(json.dumps({"at": good["n"], "ok": good["n"] == 1, "text": "the drive is full", "size": 19e6, "files": 120, "databases": 5,
                                                  "file": "/x/homelab-2026-12-22.tar.zst"}))
            return 0, ""
        old, h.run = h.run, fake
        try:
            j.press("backup").join()
            self.assertEqual((j.cards["backup"]["state"], "120 files and 5 databases, 19 MB" in j.cards["backup"]["text"]), ("ok", True))
            j.press("backup").join()
            self.assertEqual((j.cards["backup"]["state"], "the drive is full" in j.cards["backup"]["text"]), ("fail", True))
            h.run = lambda *a, **k: (1, "")                  # not allowed without a password, and nobody typed one
            j.press("backup").join()
            self.assertIn("Paste the line below", j.cards["backup"]["text"])
        finally:
            h.run = old
        j = Job(self.cat, answers(self.cat, ["jellyfin"]), {"owner.password": "a-long-password"})
        j._close()
        self.assertEqual([c["title"] for c in j.cards.values()], ["You have no backups"])

    def test_page_opens(self):
        """The first and the second time: what the page asks for has to come, not an error."""
        from engine.web import Session
        man = C.STATE_DIR / "manifest.json"
        for apps in ([], [{"id": "jellyfin"}]):
            man.write_text(json.dumps({"apps": apps}))
            self.addCleanup(man.unlink, missing_ok=True)
            s = Session(self.cat)
            i = json.loads(json.dumps(s.info()))
            self.assertEqual((i["again"], i["job"]), (bool(apps), None))
            s.save(answers(self.cat, ["jellyfin", "backup"]), {"owner.password": "a-long-password"})
            self.assertEqual(json.loads(json.dumps(s.summary()))["errors"], [])

    def test_other_way_in_the_terminal(self):
        """A way that an add-on pack brings: wrong answer, stop halfway, start again, go back and change the answer."""
        import builtins
        import contextlib
        import io
        import types
        from engine import tui
        from engine.install import Steps
        from engine.runner import Failed

        class Two(Steps):
            def __init__(self, v):
                super().__init__()
                self.v = v
                self.step("one", "First part", lambda: self.say("fine"))
                self.step("two", "Second part", self.two)

            def two(self):
                if self.v["word"] == "wrong":
                    raise Failed("That word doesn't work.")

        saved = {}

        def job(v, look):
            saved.update(v)
            return Two(dict(v))

        def resume(look):
            j = Two(dict(saved)) if saved else None
            return j if j and j.take_up() else None
        way = types.SimpleNamespace(TITLE="The other way", TEXT="As a test.", BUTTON="Go", job=job, resume=resume,
                                    fields=lambda look: [{"key": "word", "label": "Word", "type": "text", "default": "", "help": "Any word."}, {"key": "sure", "label": "Sure", "type": "bool", "default": True}],
                                    check=lambda v, look: [] if v["word"] else [{"key": "word", "text": "Fill in a word."}])
        self.cat.ways["other"] = way
        self.addCleanup(self.cat.ways.pop, "other")
        self.addCleanup(C.PROGRESS.unlink, missing_ok=True)

        def talk(*typed):
            said, lines = io.StringIO(), iter(typed)
            old = builtins.input
            builtins.input = lambda q="": (said.write(q + "\n"), next(lines))[1]
            try:
                with contextlib.redirect_stdout(said):
                    return tui.run(self.cat), said.getvalue()
            finally:
                builtins.input = old
        code, said = talk("2", "", "", "y", "wrong", "", "y")
        self.assertEqual(code, 1)
        for x in ("Fill in a word.", "✓ First part: fine", "✗ Second part: That word doesn't work."):
            self.assertIn(x, said)
        code, said = talk("n", "right", "", "y")
        self.assertIn("The other way: it stopped halfway", said)
        self.assertIn("Word [wrong]", said)
        self.assertEqual((code, "✓ Second part" in said), (0, True))

    def test_try_again_also_redoes_what_comes_after(self):
        from engine.install import Steps
        from engine.runner import Failed
        ran, works = [], []

        def app():
            ran.append("app")
            if not works:
                raise Failed("not yet")
        j = Steps()
        self.addCleanup(C.PROGRESS.unlink, missing_ok=True)
        j.step("base", "Base", lambda: ran.append("base"))
        j.step("app.x", "X", app, app="x", must=False)
        j.step("handoff", "Description", lambda: ran.append("handoff"), must=False)
        j.start()
        self.assertEqual(j.wait(), "failed")
        works.append(1)
        for s in j.steps:
            s["status"] = "wait" if s["status"] == "fail" else s["status"]
        j.start()
        self.assertEqual((j.wait(), ran), ("done", ["base", "app", "handoff", "app", "handoff"]))

    def test_no_name_used_twice(self):
        """Python quietly keeps only the last of two functions with the same name in one class."""
        import ast
        for f in Path(C.ROOT).glob("**/*.py"):
            for c in [n for n in ast.walk(ast.parse(f.read_text())) if isinstance(n, (ast.ClassDef, ast.Module))]:
                names = [x.name for x in c.body if isinstance(x, (ast.FunctionDef, ast.ClassDef))]
                self.assertEqual(sorted({n for n in names if names.count(n) > 1}), [], f"{f}: {getattr(c, 'name', 'top')}")

    def test_errors(self):
        p = Plan(self.cat, answers(self.cat, ["jellyfin"], folders={"movies": "/etc/x", "shows": "relative", "anime": "/media/nobody/none/Anime"}), {})
        keys = {e["key"] for e in p.errors()}
        self.assertTrue({"owner.password", "folder.movies", "folder.shows", "folder.anime"} <= keys, keys)
        p = Plan(self.cat, answers(self.cat, ["jellyfin"]), {"owner.password": "long-enough-password"})
        self.assertEqual(p.errors(), [])

    def test_same_folder_twice(self):
        p = Plan(self.cat, answers(self.cat, ["jellyfin"], folders={"movies": TMP + "/a", "shows": TMP + "/a"}), {"owner.password": "long-enough-password"})
        self.assertIn("folder.shows", {e["key"] for e in p.errors()})

    def test_needs_come_along(self):
        p = Plan(self.cat, answers(self.cat, ["homeassistant"]), {})
        self.assertEqual(p.ids, ["mosquitto", "homeassistant"])

    def test_a_slow_command_is_really_stopped(self):
        """With everything it started, also when it doesn't listen, and with the time it took in the answer."""
        from engine import runner
        mark = f"6{os.getpid()}"
        code, out = runner.run(["bash", "-c", f"sleep {mark} & sleep {mark}; true"], timeout=0.5)
        self.assertEqual((code, "took longer" in out), (124, True))
        code, out = runner.run(["bash", "-c", f"echo first; sleep {mark}; true"], timeout=0.5, on_line=lambda s: None)
        self.assertEqual((code, out.startswith("first")), (124, True))
        self.assertEqual(subprocess.run(["pgrep", "-fx", f"sleep {mark}"], capture_output=True, text=True).stdout, "")
        self.assertEqual(runner.run(["bash", "-c", "cat; echo no >&2; exit 3"], inp="yes "), (3, "yes no\n"))

    def test_what_runs_as_administrator_is_stopped_as_administrator(self):
        from unittest import mock
        from engine import runner
        asked, p = [], subprocess.Popen(["sleep", "60"])
        real = subprocess.run

        def sudo(cmd, **kw):
            asked.append(cmd[:4])
            return real(["kill", *cmd[3:]], **kw)
        try:
            with mock.patch.object(runner.os, "kill", side_effect=PermissionError), mock.patch.object(runner.subprocess, "run", side_effect=sudo):
                runner._stop(p.pid)
            self.assertEqual(p.wait(5), -15)
            self.assertEqual(asked, [["sudo", "-n", "kill", "-15"]])
        finally:
            p.kill()

    def test_an_error_of_docker_is_not_an_answer(self):
        from unittest import mock
        from engine import runner
        with mock.patch.object(runner, "docker", return_value=(124, "docker: took longer than 120 seconds")):
            self.assertRaises(runner.Failed, runner.docker_says, "ps")
        with mock.patch.object(runner, "docker", return_value=(0, "one\ntwo\n")):
            self.assertEqual(runner.docker_says("ps").split(), ["one", "two"])

    def test_masking(self):
        C.remember_secret("super-secret-value")
        self.assertNotIn("super-secret", C.mask("x super-secret-value y"))

    def test_gpu_without_driver(self):
        d = Path(TMP) / "pci/0000:01:00.0"
        d.mkdir(parents=True)
        (d / "class").write_text("0x030000\n")
        (d / "vendor").write_text("0x10de\n")
        os.environ["WIZ_PCI_DIR"] = str(d.parent)
        old = os.environ["PATH"]
        os.environ["PATH"] = "/nowhere"
        try:
            st = S.gpu_state()
        finally:
            os.environ["PATH"] = old
            del os.environ["WIZ_PCI_DIR"]
        self.assertEqual((st["kind"], st["ready"], st["missing"]), ("nvidia", False, ["driver", "toolkit"]))

    def test_start_answers(self):
        look = {"tz": "UTC", "containers": [], "gpu": {"kind": "nvidia"}, "drives": [
            {"mount": "/mnt/big", "system": False, "good": True}, {"mount": "/mnt/two", "system": False, "good": True}, {"mount": "/", "system": True, "good": True}]}
        a = start_answers(self.cat, look)
        self.assertEqual(a["folders"]["_main"].split("/")[1], "mnt")
        self.assertEqual(a["apps"]["jellyfin"]["gpu"], "nvidia")


class DockerAgain(unittest.TestCase):
    """The small program that starts Docker when a drive is late or its build memory got damaged. With a pretend Docker."""

    def go(self, failed: bool, log: str, uptime: str = "2000"):
        from engine import host
        t = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, t, True)
        (t / "data/buildkit").mkdir(parents=True)
        (t / "data/buildkit/cache.db").write_text("damaged")
        (t / "uptime").write_text(f"{uptime}.5 1")
        apps = {"on": "unless-stopped 2099-01-01T00:00:00Z homelab", "off": "unless-stopped 2001-01-01T00:00:00Z homelab", "rides": "unless-stopped 2099-01-01T00:00:00Z container:on", "once": "no 2099-01-01T00:00:00Z homelab"}
        for n, x in {"systemctl": f'echo "$@" >> {t}/log; case "$1" in is-failed) exit {0 if failed else 1};; is-active) exit 1;; esac', "journalctl": f"echo '{log}'", "logger": "true", "udevadm": "true", "mountpoint": "true",
                     "docker": 'case "$1" in ps) printf "rides\\non\\noff\\nonce\\n";; inspect) case "$4" in ' + " ".join(f"{k}) echo '{v}';;" for k, v in apps.items()) + f' esac;; start) echo "start $2" >> {t}/log;; esac'}.items():
            (t / n).write_text("#!/bin/bash\n" + x + "\n")
            (t / n).chmod(0o755)
        text = host.DRIVES_BACK.replace("MOUNTS", "'/some drive'").replace("DATA", str(t / "data")).replace("/run/", f"{t}/").replace("/proc/uptime", f"{t}/uptime")
        subprocess.run(["bash", "-c", text], env={**os.environ, "PATH": f"{t}:{os.environ['PATH']}"}, check=True, timeout=20)
        return (t / "log").read_text().splitlines(), list((t / "data/buildkit").glob("damaged-*/cache.db"))

    def test_damaged(self):
        did, aside = self.go(True, "panic: go.etcd.io/bbolt page")
        self.assertEqual(len(aside), 1)
        self.assertIn("reset-failed docker", did)
        self.assertEqual([x for x in did if x.startswith("start ") and "docker" not in x], ["start on", "start rides"])      # not the one that was switched off, and in this order

    def test_leaves_the_rest_alone(self):
        for failed, log in ((True, "some other error"), (False, "go.etcd.io/bbolt")):
            did, aside = self.go(failed, log)
            self.assertEqual(([x for x in did if x.startswith("start")], aside), ([], []))
        self.assertIn("start docker", self.go(False, "", uptime="100")[0])


class Dashboard(unittest.TestCase):
    """The real page server with a made-up computer behind it."""

    @classmethod
    def setUpClass(cls):
        try:
            import psutil  # noqa: F401
        except ImportError:
            raise unittest.SkipTest("needs python3-psutil")
        import hashlib
        import threading
        from http.server import ThreadingHTTPServer
        from types import SimpleNamespace
        src = Path(__file__).resolve().parents[1] / "modules/watch/src"
        sys.path.insert(0, str(src))
        cls.addClassCleanup(sys.path.remove, str(src))
        import dash
        import updates
        app = {"id": "navidrome", "title": "Navidrome", "tagline": "Music", "category": "media", "url": "http://x", "site": "https://x", "containers": ["navidrome"], "stack": "/nowhere",
               "folders": {"music": "/mnt/Music"}, "help": "- A tip", "updates": "auto"}
        cls.ran = []
        cls.W = SimpleNamespace(
            STATE={"alerts": {}, "log": [], "updates": {"navidrome": {"ready": True, "old": "1.0.0", "new": "1.0.1"}}}, LOCK=threading.RLock(), save=lambda: None, CFG={"auto_update": True, "manifest": "/nowhere/manifest.json"}, news=None,
            manifest=lambda: {"host": "test", "apps": [app], "drives": [{"mount": "/", "name": "System"}], "folders": {"music": {"label": "Music"}}, "appdata": "/a", "work": "/w", "user": "u"},
            containers=lambda: {"navidrome": {"state": "running", "status": "Up", "health": ""}}, app_state=lambda a, c: "ok", part_state=lambda c: "ok", drives=lambda: [], temps=lambda: {}, gpu=lambda: None,
            tailscale_up=lambda: None, backup=lambda: {}, stuck=lambda: {}, drops=lambda: [], run=lambda cmd, *a, **k: (cls.ran.append(cmd), (0, ""))[1], tell=lambda t, **k: None, esc=str, wishes=None, OWNER=0)
        updates.start(cls.W)
        import newer
        cls.W.load = lambda p, d: json.loads(Path(p).read_text()) if Path(p).exists() else d
        newer.STATUS = Path(tempfile.mkdtemp()) / "wizard.json"
        newer.start(cls.W)
        import bots
        import control
        import models
        bots.W = control.W = models.W = cls.W
        dash.W, dash.LOGIN = cls.W, Path(tempfile.mkdtemp()) / "login.json"
        dash.LOGIN.write_text(json.dumps({"salt": "00", "hash": hashlib.scrypt(b"right password", salt=b"\0", n=2 ** 14, r=8, p=1, dklen=32).hex()}))
        cls.srv = ThreadingHTTPServer(("127.0.0.1", 0), dash.Handler)
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        cls.addClassCleanup(cls.srv.server_close)
        cls.addClassCleanup(cls.srv.shutdown)

    def ask(self, path, body=None, **headers):
        import http.client
        c = http.client.HTTPConnection(*self.srv.server_address, timeout=10)
        c.request("POST" if body is not None else "GET", path, json.dumps(body) if body is not None else None, headers)
        r = c.getresponse()
        t = r.read()
        c.close()
        return r.status, json.loads(t) if t[:1] in b"{[" and t else t, r.headers.get("Set-Cookie", "")

    def test_newer_wizard(self):
        """The look at GitHub, and the two buttons."""
        import threading
        from http.server import BaseHTTPRequestHandler, HTTPServer
        import newer as N
        seen, say = [], {"tag_name": "v2.4.1", "body": "Nicer\n<script>x</script>"}

        class Hub(BaseHTTPRequestHandler):
            def do_GET(s):
                seen.append((s.path, dict(s.headers)))
                s.send_response(200 if say else 404)
                s.end_headers()
                s.wfile.write(json.dumps(say).encode())

            def log_message(s, *a):
                pass
        hub = HTTPServer(("127.0.0.1", 0), Hub)
        threading.Thread(target=hub.serve_forever, daemon=True).start()
        self.addCleanup(hub.server_close)
        self.addCleanup(hub.shutdown)
        old, told = dict(self.W.CFG), []
        self.addCleanup(lambda: (self.W.CFG.clear(), self.W.CFG.update(old), self.W.STATE.pop("wizard", None), setattr(self.W, "tell", lambda t, **k: None), N.STATUS.unlink(missing_ok=True)))
        self.W.tell = lambda t, **k: told.append(t)
        w = self.W.CFG["wizard"] = {"version": "2.0", "repo": "", "key": "k", "check": True, "api": f"http://127.0.0.1:{hub.server_address[1]}", "web": ""}
        N.daily()
        self.assertEqual((seen, told, N.public()["on"]), ([], [], False))                    # no address yet: silent
        w["repo"] = "a/b"
        w["check"] = False
        N.daily()
        self.assertEqual(seen, [])
        w["check"] = True
        N.daily()
        N.daily()
        self.assertEqual(([p for p, _ in seen], len(told), N.public()["new"]), (["/repos/a/b/releases/latest"] * 2, 1, "2.4.1"))
        self.assertEqual({k for _, h in seen for k in h} - {"Accept", "Accept-Encoding", "Host", "User-Agent", "Connection"}, set())
        self.assertFalse(N.begin("2.4.2")[0])
        self.ran.clear()
        self.assertTrue(N.begin("2.4.1")[0])
        self.assertIn(["systemctl", "--no-ask-password", "start", "--no-block", "homelab-wizard@2.4.1.service"], self.ran)
        self.assertFalse(N.back()[0])                                                        # nothing to go back to
        N.STATUS.write_text(json.dumps({"busy": False, "back": {"version": "2.0", "at": 1}, "text": "Done", "result": "ok", "at": 9e9}))
        self.assertTrue(N.back()[0])
        N.news()
        N.news()
        self.assertEqual(told[1:], ["✅ Done"])
        for tag in ("v1.9", "v2.0", "latest", "v2.5;reboot", "v2.5.1."):
            say["tag_name"] = tag
            self.assertFalse(N.look(), tag)
        say.clear()
        self.assertFalse(N.look())
        self.assertNotIn("error", self.W.STATE["wizard"])
        w["api"] = "http://127.0.0.1:9"
        self.assertFalse(N.look())
        self.assertIn("error", self.W.STATE["wizard"])

    def test_updates(self):
        """Looking changes nothing that runs. A new version that doesn't work goes away again, together with what it did to the data."""
        import updates as U
        app = {"id": "x", "title": "X", "containers": ["x"], "stack": "/s", "health": "", "local": "", "updates": "auto", "net_of": ""}
        d = {"tag": "old", "runs": "old", "up": True, "hub": "new", "data": "made by old", "kept": "", "log": [], "room": True}

        def run(cmd, *a, **k):
            c = " ".join(cmd)
            d["log"].append(c)
            if c.startswith("docker inspect -f {{.Config.Image}}"):
                return 0, f"img:latest|{d['runs']}\n"
            if c.startswith("docker image inspect -f {{.Id}}"):
                return 0, d["tag"]
            if "compose pull" in c:
                d["tag"] = d["hub"]
            elif cmd[:2] == ["docker", "tag"]:
                d["tag"] = cmd[2]
            elif "compose stop" in c:
                d["up"] = False
            elif "compose up" in c:
                d["up"] = True
                if d["runs"] != d["tag"]:
                    d["runs"] = d["tag"]
                    d["data"] += "" if d["runs"] == "old" else ", changed by " + d["runs"]      # the old one knows its own data
            elif "homelab-keep@" in c:
                self.assertFalse(d["up"] and "drop" not in c, "copied while it runs")
                verb = c.split("@")[1].split("-")[0]
                if verb == "save" and d["room"]:
                    d["kept"] = d["data"]
                elif verb == "back":
                    d["data"] = d["kept"]
                U.KEPT.write_text(json.dumps({"what": verb + "-x", "ok": d["room"], "text": "no room"}))
                return 0 if d["room"] else 1, ""
            elif c.startswith("systemctl is-active"):
                return 0, "inactive"
            return 0, ""
        W, kept, well = U.W, U.KEPT, U._well
        try:
            U.KEPT = Path(tempfile.mkdtemp()) / "keep.json"
            U._well = lambda a: d["runs"] != "bad"
            backup = {"ok": True, "at": __import__("time").time()}
            U.W = __import__("types").SimpleNamespace(STATE={"updates": {}, "log": []}, run=run, save=lambda: None, tell=lambda t, **k: None, backup=lambda: backup, CFG={"auto_update": True},
                                                      manifest=lambda: {"apps": [app, {"id": "backup", "containers": [], "stack": ""}]}, load=lambda p, x: json.loads(p.read_text()))
            self.assertTrue(U.look(app))
            self.assertEqual((d["tag"], d["runs"]), ("old", "old"))            # a restart now still starts the old one
            d["hub"] = "bad"
            ok, text = U.install("x")
            self.assertFalse(ok)
            self.assertEqual((d["tag"], d["runs"], d["data"], d["up"]), ("old", "old", "made by old", True))
            self.assertIn("docker rmi new", d["log"])                          # downloaded, never used
            d["hub"], d["room"] = "new", False
            self.assertIn("no room", U.install("x")[1])
            self.assertEqual((d["runs"], d["up"]), ("old", True))
            d["room"], backup["ok"] = True, False
            U.W.STATE["updates"]["x"].pop("failed")
            U.night(True)
            self.assertEqual(d["runs"], "old")                                 # no good backup, so nothing by itself
            backup["ok"] = True
            U.night(True)
            self.assertEqual((d["runs"], d["tag"], d["up"]), ("new", "new", True))
        finally:
            U.W, U.KEPT, U._well = W, kept, well

    def test_copy_around_an_update(self):
        """The helper that keeps an app's data: everything comes back the way it was, also what the new version threw away or added."""
        import shutil
        if not shutil.which("rsync"):
            self.skipTest("no rsync")
        top = Path(tempfile.mkdtemp())
        (top / "x/db").mkdir(parents=True)
        (top / "x/cache").mkdir()
        (top / "x/db/a").write_text("old")
        (top / "x/db/b").write_text("old")
        (top / "x/cache/big").write_text("1")
        cfg, st = top / "keep.json", top / "status.json"
        cfg.write_text(json.dumps({"apps": str(top), "what": {"x": {"folders": ["x", "nothing-here"], "exclude": ["*.tmp"]}}}))

        def go(what):
            r = subprocess.run([sys.executable, str(Path(__file__).resolve().parents[1] / "modules/watch/src/keep.py"), what],
                               env={**os.environ, "KEEP_CONFIG": str(cfg), "KEEP_STATUS": str(st)}, capture_output=True, text=True)
            return r.returncode, json.loads(st.read_text())
        self.assertEqual(go("back-x")[0], 1)                                   # nothing kept yet: hands off
        self.assertEqual((top / "x/db/a").read_text(), "old")
        self.assertEqual(go("save-x")[0], 0)
        self.assertFalse((top / ".before-update/x/x/cache").exists())
        (top / "x/db/a").write_text("new shape")
        (top / "x/db/b").unlink()
        (top / "x/db/c").write_text("new")
        self.assertEqual(go("back-x")[0], 0)
        self.assertEqual({p.name: p.read_text() for p in (top / "x/db").iterdir()}, {"a": "old", "b": "old"})
        self.assertTrue((top / "x/cache/big").exists())
        go("drop-x")
        self.assertFalse((top / ".before-update/x").exists())
        self.assertEqual(go("save-../../etc")[0], 1)

    def test_closed_without_login(self):
        for p in ("/api/all", "/api/live", "/api/help?a=server", "/api/notes?a=navidrome", "/api/logs?c=navidrome"):
            self.assertEqual(self.ask(p)[0], 401, p)
            self.assertEqual(self.ask(p, **{"Tailscale-User-Login": "someone@example.org"})[0], 401, p)
        self.assertEqual(self.ask("/api/act", {"action": "reboot"}, **{"X-Home": "1"})[0], 401)
        self.assertEqual(self.ask("/api/login", {"password": "right password"})[0], 403)          # another site can't send this for you
        self.assertEqual(self.ask("/../dash.py")[0], 404)
        self.assertEqual(self.ran, [])

    def test_with_login(self):
        self.assertFalse(self.ask("/api/login", {"password": "wrong"}, **{"X-Home": "1"})[1]["ok"])
        cookie = self.ask("/api/login", {"password": "right password"}, **{"X-Home": "1"})[2]
        self.assertIn("HttpOnly", cookie)
        me = {"X-Home": "1", "Cookie": cookie.split(";")[0]}
        d = self.ask("/api/all", **me)[1]
        self.assertEqual([x["id"] for x in d["updates"]["items"]], ["navidrome"])
        self.assertTrue(d["updates"]["items"][0]["auto"])
        self.assertIn("cpu", self.ask("/api/live", **me)[1])
        page = self.ask("/api/help?a=navidrome", **me)[1]["text"]
        self.assertIn("A tip", page)
        self.assertIn("/mnt/Music", page)
        self.assertNotIn("{", self.ask("/api/help?a=server", **me)[1]["text"].replace("{{.Names}}: {{.Status}}", ""))
        for bad in ({"action": "docker", "target": "stop"}, {"action": "poweroff"}, {"action": "restart", "target": "nope"}, {"action": "restart-part", "target": "nope; reboot"}):
            self.assertFalse(self.ask("/api/act", bad, **me)[1]["ok"], bad)
        self.assertTrue(self.ask("/api/act", {"action": "restart-part", "target": "navidrome"}, **me)[1]["ok"])


if __name__ == "__main__":
    unittest.main()
