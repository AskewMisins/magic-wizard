"""Controlling everything from the dashboard: AI models, the morning news, apps off and on, the wizard's page inside it. With a pretend Ollama and pretend
news stations; nothing is downloaded."""
import http.client
import importlib
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
SRC = ROOT / "modules/watch/src"
PARTS = ("watch", "bots", "dash", "newer", "updates", "wishes", "extra", "control", "models", "fits", "news", "news_more", "voice", "voice_list")


class Ollama(BaseHTTPRequestHandler):
    """Says what the real one says, with made-up models."""
    have: dict = {}
    fail = 0
    stuck = False                                  # a power cut left a damaged half download
    asked: list = []

    def log_message(self, *a):
        pass

    def out(self, body, code=200):
        d = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Length", str(len(d)))
        self.end_headers()
        self.wfile.write(d)

    def do_GET(self):
        self.out({"models": [{"name": n, "size": int(gb * 1e9), "digest": "d" * 64, "details": {"parameter_size": "4B"}, "capabilities": c} for n, (gb, c) in self.have.items()]} if self.path == "/api/tags" else {"version": "0.40.9"} if self.path == "/api/version" else {"models": []})

    def do_POST(self):
        b = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        type(self).asked.append((self.path, b))
        if self.path == "/api/pull":
            if type(self).stuck:
                return self.out(b'{"status":"pulling manifest"}\n{"error":"EOF"}\n')
            if type(self).fail:
                type(self).fail -= 1
                return self.out(b'{"status":"pulling manifest"}\n{"status":"pulling aa","digest":"aa","total":100,"completed":40}\n')      # and then it's gone
            type(self).have[b["model"] if ":" in b["model"] else b["model"] + ":latest"] = (2.5, [])
            return self.out(b'{"status":"pulling manifest"}\n{"status":"pulling aa","digest":"aa","total":100,"completed":100}\n{"status":"verifying sha256 digest"}\n{"status":"success"}\n')
        self.out({"response": "• First thing [1][2].\n- Second <b>thing</b>, really [3]\nThat was it.\n• No headlines about sport.\n"})

    def do_DELETE(self):
        type(self).have.pop(json.loads(self.rfile.read(int(self.headers["Content-Length"])))["model"], None)
        self.out(b"")


class Control(unittest.TestCase):
    def setUp(self):
        try:
            import psutil  # noqa: F401
        except ImportError:
            self.skipTest("needs python3-psutil")
        self.had, self.path = {n: sys.modules.pop(n, None) for n in PARTS}, list(sys.path)
        Ollama.have, Ollama.fail, Ollama.stuck, Ollama.asked = {"qwen3:4b-instruct": (2.5, [])}, 0, False, []
        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), Ollama)
        self.srv.daemon_threads = True
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        os.environ["WATCH_OLLAMA"] = f"http://127.0.0.1:{self.srv.server_address[1]}"
        d = self.d = Path(tempfile.mkdtemp())
        for f in [*SRC.glob("*.py"), *(ROOT / "modules/news/src").glob("*.py")]:
            shutil.copy(f, d)
        app = lambda i, **k: {"id": i, "title": i.title(), "url": "", "kind": "docker", "containers": [i], "stack": str(d), "tagline": "", "category": "tools", "local": "", "health": "", "updates": "auto", "gpu": "cpu", **k}      # noqa: E731
        (d / "m.json").write_text(json.dumps({"apps": [app("ai", gpu="nvidia", ram_mb=3500), app("jellyfin", ram_mb=1500, gpu="nvidia", gpu_mb=700), app("immich", updates="ask", updates_why="your photos", ram_mb=3000), app("news", containers=[], kind="service")],
                                              "drives": [], "folders": {}, "appdata": str(d), "programs": True, "catalog": [{"id": "mealie", "title": "Mealie", "settings": []}, {"id": "ai", "title": "AI", "settings": ["AI model"]}]}))
        (d / "settings.json").write_text(json.dumps({"token": "", "owner": "", "manifest": str(d / "m.json"), "auto_update": True, "docker_config": str(d), "port": 0, "bind": "127.0.0.1"}))
        sys.path.insert(0, str(d))
        importlib.invalidate_caches()
        w = self.w = importlib.import_module("watch")
        w.dash.W = w.updates.W = w.newer.W = w.bots.W = w.control.W = w.models.W = w
        w.news.start(w)
        self.ran, self.told = [], []
        self.card = "8192, 600\n"
        w.tell = lambda t, *a, **k: self.told.append(t)
        w.run = lambda cmd, *a, **k: (self.ran.append(cmd), (0, self.card if cmd[0] == "nvidia-smi" else "active" if "is-active" in cmd else ""))[1]
        w.containers = lambda: {i: {"state": "running", "status": "Up", "health": ""} for i in ("ai", "jellyfin", "immich")}
        w.control.PROGRAMS, w.control.SAID = d / "programs.json", d / "said.json"

    def tearDown(self):
        if hasattr(self, "srv"):
            self.srv.shutdown()
            self.srv.server_close()
        os.environ.pop("WATCH_OLLAMA", None)
        for n, m in self.had.items():
            sys.modules.pop(n, None)
            if m:
                sys.modules[n] = m
        sys.path[:] = self.path

    def until(self, f, wait=8):
        end = time.time() + wait
        while time.time() < end and not f():
            time.sleep(.02)
        self.assertTrue(f())

    def act(self, *a):
        return self.w.dash.act(*a)

    # ── which model fits ──
    def test_what_fits(self):
        f = self.w.models.fits
        for ram, apps, card, on_card, want in ((15900, 7000, 8192, 3200, "qwen3:4b-instruct"), (15900, 7000, 8192, 0, "qwen3:8b"), (3900, 300, 0, 0, ""), (7900, 3000, 0, 0, "qwen3:0.6b"), (64000, 6000, 0, 0, "qwen3:4b-instruct"),
                                               (32000, 8000, 24576, 1000, "qwen3:30b-instruct"), (512000, 8000, 819200, 0, "gpt-oss:120b")):
            self.assertEqual(f.recommend(f.room(ram, apps, card, on_card)), want, (ram, card))
        r = f.room(15900, 7000, 8192, 3200)
        self.assertEqual([x["fit"] for x in f.table(r)][-3:], ["no"] * 3)                       # shown, with what's wrong, never recommended
        self.assertEqual({x["fit"] for x in f.table(f.room(2_000_000, 0, 1_000_000, 0))}, {"good"})
        r = f.room(3915, 1500, 0, 0)                                                            # a computer with 4 GB: Small does start there, tried on one
        self.assertEqual([x["fit"] for x in f.table(r)][:4], ["heavy", "heavy", "no", "no"])
        self.assertEqual(f.recommend(r), "")
        self.assertEqual(f.recommend(f.room(16000, 0, 0, 0, unknown=True)), "qwen3:4b-instruct")
        self.assertTrue(all(f.need(x[3]) > x[3] for x in f.LIST) and set(f.PICK) <= {x[0] for x in f.LIST})
        for bad in ("../x", "a b", "192.168.1.50/x/y", "http://192.168.1.50/x", "x;rm", ""):          # never asks anybody about these
            with mock.patch("urllib.request.urlopen", side_effect=AssertionError):
                self.assertEqual(f.look_up(bad)[0], 0, bad)
        self.assertEqual(f.clean("https://ollama.com/library/qwen3:8b"), "qwen3:8b")
        self.assertEqual(f.clean("ollama run qwen3:8b"), "qwen3:8b")

    def test_models(self):
        """See, look up, download with a hiccup, stop, remove."""
        p = self.w.dash.moving()["models"]
        self.assertEqual(([x["name"] for x in p["have"]], p["auto"]), (["qwen3:4b-instruct"], "qwen3:8b"))         # only 0.7 GB of the card is for others
        self.assertTrue(self.act("model-look", "qwen3:235b")[0])
        self.assertEqual(self.w.models.LOOKED["fit"], "no")
        self.w.models.free = lambda: 9.0
        self.assertIn("only 9 GB free", self.act("model-get", "qwen3:8b")[1])
        self.w.models.free = lambda: 900.0
        Ollama.fail = 1
        self.assertTrue(self.act("model-get", "qwen3:8b")[0])
        self.until(lambda: "ready to use" in " ".join(self.told))
        self.until(lambda: not self.w.models.GET)
        self.assertEqual(sum(x[0] == "/api/pull" for x in Ollama.asked), 2)                                       # it went on by itself
        self.assertNotIn("getting", self.w.STATE)
        self.assertFalse(self.act("model-remove", "nothing")[0])
        self.assertTrue(self.act("model-remove", "qwen3:4b-instruct")[0])
        self.assertEqual([x["name"] for x in self.w.models.have()], ["qwen3:8b"])
        self.srv.shutdown()
        self.srv.server_close()
        self.w.models._have["at"] = 0
        self.assertFalse(self.w.models.public()["up"])
        self.assertIn("isn't running", self.act("model-get", "qwen3:8b")[1])

    def test_damaged_download(self):
        """The power went during a download: that half one goes, and nothing else."""
        f, d = self.w.models.fits, self.d / "blobs"
        d.mkdir()
        sha = lambda c: "sha256-" + c * 64                                                                # noqa: E731
        good, empty, cut, zeros = (sha(c) for c in "abcd")
        note = '{"N":0,"Offset":0,"Size":100,"Completed":40}\n'
        for x, notes in ((good, [note, note]), (empty, [note, ""]), (cut, [note[:20], note]), (zeros, [note, "\0" * 40])):
            (d / f"{x}-partial").write_text("half")
            for n, text in enumerate(notes):
                (d / f"{x}-partial-{n}").write_text(text)
        (d / sha("e")).write_text("a whole one")
        box = lambda: subprocess.run(["sh", "-c", f.DAMAGED.replace("/root/.ollama/models/blobs", str(d))], capture_output=True, text=True).stdout.split()      # noqa: E731
        self.assertEqual(box(), [empty, cut, zeros])
        self.assertEqual(sorted(x.name for x in d.iterdir()), sorted([sha("e"), f"{good}-partial", f"{good}-partial-0", f"{good}-partial-1"]))
        self.assertEqual(box(), [])
        # the dashboard does it by itself, and only after a try that failed
        Ollama.stuck, run = True, self.w.run
        def heal(cmd, *a, **k):
            if cmd[:3] == ["docker", "exec", "ollama"]:
                Ollama.stuck = False
                return 0, empty + "\n"
            return run(cmd, *a, **k)
        self.w.run = heal
        self.w.models.free = lambda: 900.0
        self.assertTrue(self.act("model-get", "qwen3:8b")[0])
        self.until(lambda: "ready to use" in " ".join(self.told))
        self.assertEqual(sum(x[0] == "/api/pull" for x in Ollama.asked), 2)
        self.assertNotIn("didn't download", " ".join(self.told))

    # ── the news ──
    def feed(self, *titles, old=0):
        at = lambda n: (datetime.now(timezone.utc) - timedelta(hours=n)).strftime("%a, %d %b %Y %H:%M:%S GMT")         # noqa: E731
        return "<rss>" + "".join(f"<item><title><![CDATA[{t}]]></title><description>About {t}</description><link>https://www.example.com/{n}?a=1&amp;b=2</link><pubDate>{at(old + n)}</pubDate></item>" for n, t in enumerate(titles)) + "</rss>"

    def test_news(self):
        n = self.w.news
        page = {"https://a.example/rss": self.feed("Tax goes up", "Tax goes up", "Robots <b>win</b> & more"), "https://b.example/rss": self.feed("Old news about tax", old=60)}
        n.fetch = lambda u, t=20: (page[u], u) if u in page else (_ for _ in ()).throw(OSError("gone"))
        feeds = [{"url": u, "name": u[8]} for u in (*page, "https://c.example/rss")]
        for t in n.load()["topics"]:
            self.assertTrue(self.act("news-remove", t["id"], None)[0])
        self.assertIn("Switch a topic on", self.act("news-now", "", {})[1])
        self.assertIn("at least one station", self.act("news-topic", "", {"title": "X", "feeds": []})[1])
        self.assertIn("isn't right", self.act("news-topic", "", {"title": "X", "feeds": [{"url": "file:///etc/passwd"}]})[1])
        self.assertTrue(self.act("news-topic", "", {"title": "Money <b>", "feeds": feeds, "kind": "x"})[0])
        t = n.load()["topics"][0]
        self.assertEqual((t["title"], t["kind"]), ("Money b ", "") if t["title"].endswith(" ") else ("Money b", ""))
        self.assertEqual([x[1] for x in n.gather(t)], ["Tax goes up", "Robots win & more"])                       # nothing twice, nothing old
        self.assertEqual([x[1] for x in n.gather({**t, "words": ["tax"]})], ["Tax goes up"])
        self.assertEqual([x[1] for x in n.gather({**t, "skip": ["robot"]})], ["Tax goes up"])
        self.assertTrue(self.act("news-now", "", {"send": True})[0])
        self.until(lambda: self.told)
        r = self.told[0]
        self.assertIn('• First thing (<a href="https://www.example.com/0?a=1&amp;b=2">example.com</a>', r)
        self.assertIn("&lt;b&gt;thing&lt;/b&gt;", r)
        self.assertNotIn("No headlines", r)
        self.assertNotIn("That was it", r)
        real = n.models.ask
        says = lambda text: lambda path, *a, **k: __import__("io").BytesIO(json.dumps({"response": text}).encode()) if path == "/api/generate" else real(path, *a, **k)       # noqa: E731
        with mock.patch.object(n.models, "ask", says("- - - - •\n- [2] Robots win a very big prize\n1. 2026 was a good year for tax [1]\n• • \n- - Robots win a very big prize [2]")):
            self.assertEqual(n.summarise(t, n.gather(t), "x", "English"), "• Robots win a very big prize [2]\n• 2026 was a good year for tax [1]")
        with mock.patch.object(n.models, "ask", says("- - - -")):
            x = n.make()
            self.assertIn("• Tax goes up (", x["parts"][1])                                                       # the AI made nothing of it: the headlines then
            self.assertIn("just the headlines", x["text"])
        self.assertIn("https://www.example.com/0?a=1&b=2", self.w.STATE["news"]["text"])
        self.assertTrue(self.act("news-set", "", {"at": "06:30", "lang": "Dutch"})[0])
        self.assertFalse(self.act("news-set", "", {"at": "25:00"})[0])
        self.assertEqual((n.load()["at"], n.load()["lang"]), ("06:30", "Dutch"))
        with self.assertRaises(ValueError):
            n._public("http://127.0.0.1/x")
        self.assertTrue(all(len(x) <= 4000 for x in n.chunks(["y" * 90] * 200)))
        Ollama.have = {}
        self.w.models._have["at"] = 0
        self.assertIn("no AI model", n.make()["bad"])

    def test_news_on_time(self):
        """Made half an hour early, sent once, on time; after a night off still, but not in the afternoon."""
        n, made = self.w.news, []
        clock = [datetime(2026, 3, 2, 6, 29)]
        n.save({**n.load(), "at": "07:00"})
        n.make = lambda: (made.append(clock[0]), {"at": 1, "day": f"{clock[0]:%F}", "parts": ["the news"], "text": "x", "bad": ""})[1]

        class Clock(datetime):
            @classmethod
            def now(cls, tz=None):
                return clock[0]
        with mock.patch.object(n, "datetime", Clock):
            def at(*a):
                clock[0] = datetime(2026, 3, *a)
                n.tick()
                self.until(lambda: not n.NOW)
            at(2, 6, 29)
            self.assertEqual((made, self.told), ([], []))
            at(2, 6, 30)
            at(2, 6, 59)
            self.assertEqual((len(made), self.told), (1, []))
            at(2, 7, 0)
            at(2, 7, 1)
            at(2, 9, 0)
            self.assertEqual((len(made), len(self.told)), (1, 1))
            at(3, 9, 30)                                             # the server was off at seven
            at(3, 9, 31)
            self.assertEqual((len(made), len(self.told)), (2, 2))
            at(4, 13, 0)
            self.assertEqual(len(made), 2)
            n.save({**n.load(), "on": False})
            at(5, 7, 0)
            self.assertEqual(len(made), 2)

    # ── the news as a voice message ──
    def voice_here(self, *langs):
        """As if the programs and these voices were downloaded."""
        v = self.w.news.voice
        (v.DIR / "programs").mkdir(parents=True, exist_ok=True)
        (v.DIR / "programs/.ready").write_text(v.mark())
        (v.DIR / "voices").mkdir(exist_ok=True)
        for f in [f for x in langs for f in v.files(x)]:
            with open(v.DIR / "voices" / f[0], "wb") as o:
                o.truncate(f[2])

    def test_voice_list(self):
        """Every download is fixed to one version and one fingerprint, and comes from its maker. No Danish: that voice has no clear licence."""
        v = self.w.news.voice
        self.assertEqual(set(v.offered()) | {"Danish"}, set(self.w.news.LANGS))
        self.assertEqual(v.offered()[0], "English")
        for lang in v.offered():
            for name, url, size, sha in v.files(lang):
                self.assertRegex(sha, r"^[0-9a-f]{64}$")
                self.assertRegex(url, r"^https://(huggingface\.co/rhasspy/piper-voices/resolve/[0-9a-f]{40}/|github\.com/thewh1teagle/kokoro-onnx/releases/download/)")
                self.assertGreater(size, 1000)
            self.assertTrue(all(v.WORDS[lang][:2]) and v.COMMON[lang] and v.TRANSLATE[lang])
            self.assertEqual(len(v.WORDS[lang][2].split(", ")), 1 if lang == "English" else len(v.READY))
        for line in v.PROGRAMS.strip().splitlines():
            self.assertRegex(line, r"^[a-z0-9-]+==[\w.]+( --hash=sha256:[0-9a-f]{64})+$")
        self.assertEqual([t["title"].split(" ", 1)[1] for t in self.w.news.READY], v.READY)

    def test_voice_off(self):
        """Off from the start, and then nothing is downloaded or run."""
        n = self.w.news
        with mock.patch.object(n.voice, "docker", side_effect=AssertionError), mock.patch.object(n.voice, "_fetch", side_effect=AssertionError):
            p = n.public()["voice"]
            self.assertEqual((p["on"], p["speak"], p["here"], p["ready"]), (False, "English", False, False))
            n.tick()
            self.assertTrue(self.act("news-voice", "", {"speak": "German"})[0])
            r = {"bad": "", "sent": True, "model": "x"}
            n.read_out(r, [])
            self.assertNotIn("voice", r)
        for bad in ({"speak": "Danish"}, {"speak": "Klingon"}, {"who": "../x"}):
            self.assertFalse(self.act("news-voice", "", bad)[0], bad)
        self.assertFalse(self.act("news-voice-try", "", None)[0])

    def test_voice_download(self):
        n, v = self.w.news, self.w.news.voice
        data = {u: name.encode() * 50 for name, u, *_ in v.files("English")}
        real = v.KOKORO_FILES
        v.KOKORO_FILES = [(a, u, len(data[u]), __import__("hashlib").sha256(data[u]).hexdigest()) for a, u, *_ in real]
        serve = lambda req, timeout=0: __import__("io").BytesIO(data[req.full_url])                 # noqa: E731
        boxes = []
        v.docker = lambda *a, **k: (boxes.append(a), (0, b"", ""))[1]
        with mock.patch.object(v.urllib.request, "urlopen", serve):
            ok, text = self.act("news-voice", "", {"on": True})
            self.assertTrue(ok and "MB" in text, text)
            self.until(lambda: not v.GETTING and not v.LOCK.locked())
            self.assertTrue(v.ready(n.load()))
            self.assertIn("--require-hashes", boxes[0])
            self.assertEqual(self.act("news-voice", "", {"on": True})[1], "Saved.")
            # a file that isn't what it should be never stays, and the reason is on the page
            for f in (v.DIR / "voices").iterdir():
                f.unlink()
            data = {u: b"evil" + x[4:] for u, x in data.items()}
            self.act("news-voice", "", {"on": True})
            self.until(lambda: not v.GETTING and not v.LOCK.locked())
            self.assertEqual(list((v.DIR / "voices").iterdir()), [])
            self.assertIn("threw it away", v.public(n.load())["bad"])
            before = len(boxes)
            v.tick(n.load())                                                                          # not every minute again
            self.assertFalse(v.GETTING)
            self.assertEqual(len(boxes), before)
        with mock.patch.object(v.shutil, "disk_usage", return_value=mock.Mock(free=1e9)):
            self.assertIn("too little room", self.act("news-voice", "", {"on": True})[1])
        # removing: also the last message, and the image when it came in for this
        for ours in (True, False):
            v.DIR.mkdir(exist_ok=True)
            (v.DIR / "image").write_text(v.IMAGE) if ours else (v.DIR / "image").unlink(missing_ok=True)
            n.REPORTS.mkdir(exist_ok=True)
            n.SOUND.write_bytes(b"OggS"), n.SAMPLE.write_bytes(b"OggS")
            self.w.STATE["news"] = {"at": 1, "voice": {"secs": 5, "bad": ""}}
            self.ran.clear()
            self.assertTrue(self.act("news-voice-remove", "", None)[0])
            self.assertFalse(v.DIR.exists() or n.load()["voice"] or n.SOUND.exists() or n.SAMPLE.exists() or "voice" in self.w.STATE["news"])
            self.assertEqual(["docker", "image", "rm", v.IMAGE] in self.ran, ours)

    def test_voice_image(self):
        """Who brought the image in: it's only ours when it wasn't here before."""
        v = self.w.news.voice
        v.DIR.mkdir(parents=True)
        for here, ours in (([1, 0], True), ([0, 0], False), ([1, 1], False)):
            (v.DIR / "image").unlink(missing_ok=True)
            look = iter(here)
            self.w.run = lambda cmd, *a, **k: (next(look) if "inspect" in cmd else 0, "")
            with mock.patch.object(v.subprocess, "run", return_value=mock.Mock(returncode=0, stdout=b"", stderr=b"")):
                v.docker("x")
            self.assertEqual((v.DIR / "image").is_file(), ours)

    def test_news_setup_again(self):
        """The closing text says what's really set, also after another choice on the dashboard; switching off takes the voice along."""
        sys.path.insert(0, str(ROOT))
        from engine import common as C
        spec = importlib.util.spec_from_file_location("news_hooks", ROOT / "modules/news/hooks.py")
        h = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(h)
        work, ran = self.d / "work", []
        (work / "watch").mkdir(parents=True)
        h.root_script, h.docker = lambda *a: None, lambda *a, **k: (ran.append(a), (0, ""))[1]
        app = mock.Mock(stack=ROOT / "modules/news", env={"NEWS_AT": "07:00", "NEWS_LANG": "English", "NEWS_VOICE": "true"})
        said = lambda: (app.note.reset_mock(), h.after(app), " ".join(c.args[0] for c in app.note.call_args_list))[-1]       # noqa: E731
        with mock.patch.object(C, "WORK", work):
            self.assertIn("voice message too, in English", said())
            f = work / "watch/news.json"
            f.write_text(json.dumps({**json.loads(f.read_text()), "speak": "Norwegian", "at": "08:15"}))
            text = said()
            self.assertIn("in Norwegian", text)
            self.assertIn("at 08:15", text)
            self.assertNotIn("in English", text)
            f.write_text(json.dumps({**json.loads(f.read_text()), "voice": False}))
            self.assertNotIn("voice message", said())
            (work / "watch/voice").mkdir()
            (work / "watch/voice/image").write_text("some:image")
            (work / "watch/news").mkdir()
            (work / "watch/news/voice.ogg").write_bytes(b"OggS")
            h.off(None)
            self.assertEqual(ran[-1], ("image", "rm", "some:image"))
            self.assertEqual(list((work / "watch/news").iterdir()), [])
            self.assertFalse((work / "watch/voice").exists())

    def test_voice_message(self):
        """The text goes first; the voice is one language, in a box without internet; when it fails the text has arrived."""
        w, n, v = self.w, self.w.news, self.w.news.voice
        self.voice_here("English")
        d = {**n.load(), "voice": True, "lang": "Norwegian"}
        d["topics"] = [{**d["topics"][0], "title": "🌍 World", "lang": "English"}, {**d["topics"][1], "title": "💻 Tech & AI"}, {**d["topics"][2], "title": "🔬 Science"}]
        n.save(d)
        asked, boxes, sent = [], [], []
        n.gather = lambda t: [(datetime.now(timezone.utc), "A headline", "", "https://www.example.com/1")]
        questions = []
        n.ask_ai = lambda model, prompt, most: (questions.append(prompt), "1. The new chip is faster than the old one, says the maker\n2. 이 칩은 the best" if "brikken" in prompt else "Skogen er i ferd med å vokse igjen, og det er bra for alle")[1]

        def summarise(t, got, model, lang):
            asked.append((t["title"], lang))
            return "• The storm is on its way to the coast, see https://x.example **now** [1]" if t["title"] == "🌍 World" else "• Den nye brikken er raskere enn den gamle, og det er bra for alle [1]" if t["title"] == "💻 Tech & AI" else "• Skogen er i ferd med å vokse igjen, og det er bra for alle [1]"
        n.summarise = summarise
        v.docker = lambda *a, data=None, **k: (boxes.append((a, json.loads(data)["lines"])), (0, b"OggS-sound", "x\nseconds 42\n"))[1]
        w.OWNER, w.bots.which = 1, lambda kind: ["main"] if kind == "news" else []
        w.upload = lambda method, bot, field, name, ctype, data, **k: sent.append((method, bot, data, k, len(self.told)))
        n.run(True)
        self.until(lambda: sent)
        self.assertEqual(asked, [("🌍 World", "English"), ("💻 Tech & AI", "Norwegian"), ("🔬 Science", "Norwegian")])
        self.assertEqual(questions, [n.voice.TRANSLATE["English"] + "\n\n" + x for x in ("Den nye brikken er raskere enn den gamle, og det er bra for alle.", "Skogen er i ferd med å vokse igjen, og det er bra for alle.")])
        self.assertEqual(sent, [("sendVoice", "main", b"OggS-sound", {"duration": 42}, 1)])                  # one text was there already
        box, lines = boxes[0]
        self.assertEqual([box[box.index(x) + 1] for x in ("--network", "--tmpfs")], ["none", "/tmp:size=100m,exec"])           # without exec the English voice can't start
        self.assertIn("--read-only", box)
        self.assertEqual([x[1] for x in lines], ["Here is the news.", "World.", "The storm is on its way to the coast, see now.", "Tech & AI.", "The new chip is faster than the old one, says the maker.", "That was the news."])
        self.assertEqual({x[0] for x in lines}, {"kokoro:af_heart"})
        r = n.public()["last"]["voice"]
        self.assertIn("Not read out: 🔬 Science", r["note"])                                             # the AI wrote Norwegian anyway: never in an English voice
        n.answer("main")
        self.until(lambda: len(sent) == 2)
        # it breaks: the text comes, the reason is on the dashboard
        v.docker = lambda *a, **k: (137, b"", "Killed")
        n.run(True)
        self.until(lambda: not n.NOW and not n.BUSY.locked())
        self.assertEqual((len(self.told), len(sent)), (3, 2))
        self.assertIn("text only", n.public()["last"]["voice"]["bad"])

    def test_voice_headlines(self):
        """The AI made nothing of it: then the headlines are read out, when they're in the spoken language."""
        v, said = self.w.news.voice, []
        self.voice_here("English", "German")
        v.speak = lambda lines, to: (said.append([x[1] for x in lines]), 9)[1]
        t = lambda text, lang="": {"title": "🌍 World", "lang": lang, "text": text}             # noqa: E731
        d = {**self.w.news.load(), "voice": True}
        nothing = lambda question: ""                                                                      # noqa: E731
        self.assertEqual(v.make([t("• Storm on its way to the coast [1]\n• The year in science [2]")], d, None, nothing)["secs"], 9)
        self.assertEqual(said.pop()[2:4], ["Storm on its way to the coast.", "The year in science."])
        r = v.make([t("• Der Sturm ist auf dem Weg zu der Küste [1]")], d, None, nothing)
        self.assertEqual((r["secs"], said), (0, []))
        self.assertIn("couldn't put it into English", r["bad"])
        v.make([t("• Der Sturm ist auf dem Weg zu der Küste [1]")], {**d, "speak": "German"}, None, nothing)
        self.assertEqual(said.pop()[2], "Der Sturm ist auf dem Weg zu der Küste.")

    def test_voice_is_late(self):
        """The voice is still being made when it's time: the text goes on time, the voice when it's ready."""
        w, n, v = self.w, self.w.news, self.w.news.voice
        self.voice_here("English")
        n.save({**n.load(), "voice": True})
        go, sent = threading.Event(), []
        n.make = lambda: {"at": 1, "day": "x", "model": "m", "parts": ["the news"], "text": "x", "bad": "", "say": []}
        v.make = lambda *a: (go.wait(5), n.SOUND.parent.mkdir(exist_ok=True), n.SOUND.write_bytes(b"OggS"), {"secs": 5, "bad": ""})[-1]
        n.send_voice = lambda r, bot="": sent.append(r["voice"]["secs"]) if (r.get("voice") or {}).get("secs") else None
        clock = [datetime(2026, 3, 2, 6, 30)]

        class Clock(datetime):
            @classmethod
            def now(cls, tz=None):
                return clock[0]
        with mock.patch.object(n, "datetime", Clock):
            n.tick()
            self.until(lambda: (w.STATE.get("news") or {}).get("for"))
            clock[0] = datetime(2026, 3, 2, 7, 0)
            n.tick()
            self.assertEqual((self.told, sent), (["the news"], []))
            go.set()
            self.until(lambda: sent)
            n.tick()
            self.assertEqual((len(self.told), sent), (1, [5]))

    def test_voice_language(self):
        """Every language is told apart from the others, and its own names are used."""
        v = self.w.news.voice
        for lang in v.offered():
            words = v.COMMON[lang].split()
            self.assertTrue(v.written_in([" ".join(words)], lang), lang)
            d = {"speak": lang, "who": "bf_emma"}
            said = [x[1] for x in v.script([("🌍 World", ["x"])], d)]
            self.assertEqual((said[0], said[1], said[-1]), (v.WORDS[lang][0], "World." if lang == "English" else v.WORDS[lang][2].split(", ")[0] + ".", v.WORDS[lang][1]))
        self.assertFalse(v.written_in(["Regjeringen sier at det er en god dag for alle"], "English"))
        self.assertFalse(v.written_in(["Regeringen siger, at det blev en god dag for alle efter mødet"], "Norwegian"))        # Danish
        self.assertFalse(v.written_in(["The government says it is a good day for all of us"], "Norwegian"))
        self.assertEqual(v.clean("• **Oil** up 3% – again [1][2] https://x.y/z"), "Oil up 3%, again.")

    # ── off and on, and what updates by itself ──
    def test_off_and_on(self):
        w = self.w
        a = next(x for x in w.manifest()["apps"] if x["id"] == "immich")
        self.assertTrue(self.act("off", "immich")[0])
        self.assertIn(["docker", "compose", "stop"], self.ran)
        gone = {"immich": {"state": "exited", "status": "Exited (0)", "health": ""}, "ai": {"state": "running", "status": "Up", "health": ""}, "jellyfin": {"state": "exited", "status": "Exited (1)", "health": ""}}
        w.containers = lambda: gone
        self.assertEqual([w.app_state(x, gone) for x in w.manifest()["apps"][:3]], ["ok", "down", "off"])
        self.assertNotIn("Immich", w.status_text().split("Processor")[0])
        self.assertFalse(w.updates.install("immich")[0])                                                       # can't be checked afterwards
        self.assertIn("immich", json.loads((self.d / "state.json").read_text())["off"])                        # the wizard and the backup read it there
        self.assertTrue(self.act("on", "immich")[0])
        self.assertEqual((w.STATE["off"], w.app_state(a, gone)), ({}, "down"))
        w.run = lambda *x, **k: (1, "no")
        self.assertFalse(self.act("off", "immich")[0])
        self.assertEqual(w.STATE["off"], {})

    def test_by_itself(self):
        u, W = self.w.updates, self.w
        app = {a["id"]: a for a in W.manifest()["apps"]}
        u.start(W)
        self.assertEqual([u.by_itself(app[i]) for i in ("jellyfin", "immich")], [True, False])
        self.act("auto", "immich", {"on": True})
        self.act("auto", "jellyfin", {"on": False})
        self.assertEqual([u.by_itself(app[i]) for i in ("jellyfin", "immich")], [False, True])
        self.assertFalse(self.act("auto", "nothing", {"on": True})[0])
        self.act("auto", "", {"on": False})
        self.assertFalse(u.by_itself() or u.by_itself(app["immich"]))
        W.CFG["auto_update"] = False                                                                             # the wizard was run again with another answer
        u.start(W)
        W.CFG["auto_update"] = True
        u.start(W)
        self.assertTrue(u.by_itself())
        did = []
        u.install, u.look, W.STATE["off"] = lambda i, **k: did.append(i), lambda a: False, {"ai": 1}
        u.night(True)
        self.assertEqual(did, ["immich"])

    def test_versions(self):
        """The version of the app, not of its helper or of the Linux underneath."""
        u, w = self.w.updates, self.w
        out = "/jellyfin|jellyfin/jellyfin:latest|v12.4-ls3|Jellyfin|\n/ai|ollama/ollama:latest|24.04||\n/immich|x/immich:0.18.3-gpu|||\n"
        w.run = lambda *a, **k: (0, out)
        self.assertEqual(u.versions(), {"jellyfin": "12.4", "ai": "0.40.9", "immich": "0.18.3"})
        w.run = lambda *a, **k: (0, "24.04||\n")
        self.assertEqual(u._version("x"), "")
        w.run = lambda *a, **k: (0, "3.6.3||https://github.com/x\n")
        self.assertEqual(u._version("x"), "3.6.3")

    def test_programs(self):
        c = self.w.control
        self.assertFalse(c.program("docker")[0])
        c.PROGRAMS.write_text(json.dumps({"items": [{"id": "docker", "title": "Docker", "have": "1", "new": "2", "count": 1}], "looked": 1, "result": {"id": "docker", "ok": True, "text": "Docker is updated.", "at": time.time()}}))
        self.assertTrue(self.act("program", "docker")[0])
        self.assertIn(["systemctl", "--no-ask-password", "start", "--no-block", "homelab-programs@docker.service"], self.ran)
        self.assertFalse(self.act("program", "x; reboot")[0])
        c.tell_result()
        c.tell_result()
        self.assertEqual(len(self.told), 1)
        sys.path.insert(0, str(SRC))
        import programs as p
        said = {"apt-get": "Inst docker-ce [5:29.1.0-1~ubuntu] (5:29.2.0-1~ubuntu Docker:x [amd64])\nInst libc6 [1.0] (1.1 Ubuntu:26.04/noble-security [amd64]) []\nInst brand-new (3 Ubuntu [amd64])\nConf docker-ce (5 x)\n",
                "dpkg-query": "docker-ce\t5:29.1.0-1~ubuntu\tinstalled\ntailscale\t1.90.1\tinstalled\nlibc6\t1.0\tinstalled\nnvidia-driver-580\t580.1-0ubuntu1\tconfig-files\n"}
        with mock.patch.object(p, "run", lambda *a, **k: (0, said[a[0]], "")):
            x = {i["id"]: i for i in p.look()["items"]}
        self.assertEqual((x["docker"]["have"], x["docker"]["new"], x["docker"]["count"]), ("29.1.0", "29.2.0", 1))
        self.assertEqual((x["tailscale"]["new"], x["system"]["count"], x["system"]["security"], "nvidia" in x), ("", 1, 1, False))

    # ── the wizard inside the dashboard ──
    def test_wizard_page(self):
        """Only with the password, only through the dashboard, and it closes itself when nobody looks at it any more."""
        import hashlib
        from engine import web
        from engine.modules import Catalog
        w, d = self.w, self.d
        w.dash.LOGIN = d / "login.json"
        w.dash.LOGIN.write_text(json.dumps({"salt": "00", "hash": hashlib.scrypt(b"right", salt=b"\0", n=2 ** 14, r=8, p=1, dklen=32).hex()}))
        srv = ThreadingHTTPServer(("127.0.0.1", 0), w.dash.Handler)
        srv.daemon_threads = True
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)

        def ask(path, body=None, **h):
            c = http.client.HTTPConnection(*srv.server_address, timeout=20)
            c.request("GET" if body is None else "POST", path, None if body is None else json.dumps(body), h)
            r = c.getresponse()
            return r.status, r.read(), r.headers
        self.assertEqual(ask("/setup/")[2]["Location"], "/")
        self.assertEqual(ask("/setup/api/info")[0], 401)
        self.assertEqual(ask("/setup/api/install", {}, **{"X-Wizard": "1"})[0], 401)
        me = {"Cookie": ask("/api/login", {"password": "right"}, **{"X-Home": "1"})[2]["Set-Cookie"].split(";")[0]}
        self.assertEqual(ask("/setup/", **me)[2]["Location"], "/")                                  # it isn't open yet
        with mock.patch.object(web.C, "ANSWERS", d / "answers.json"), mock.patch.object(web.C, "SECRETS", d / "secrets.json"):
            s = web.Session(Catalog(packs=False))
            s.dash = True
            wiz, code = web.make_server(s, 8790)
            t = threading.Thread(target=wiz.serve_forever, daemon=True)
            t.start()
            self.addCleanup(wiz.server_close)
            (d / "open.json").write_text(json.dumps({"port": wiz.server_address[1], "code": code, "pid": os.getpid()}))
            self.assertEqual(self.act("setup", ""), (True, "open"))
            st, body, _ = ask("/setup/", **me)
            self.assertEqual((st, b"Server setup" in body), (200, True))
            self.assertTrue(json.loads(ask("/setup/api/info", **me)[1])["dash"])
            self.assertNotIn(code.encode(), ask("/setup/api/info", **me)[1])
            self.assertEqual(ask("/setup/api/save", {"answers": s.answers}, **me)[0], 403)            # another website can't send this
            a = json.loads(json.dumps(s.answers))
            a["apps"] = {"ai": {"mode": "install", "gpu": "cpu"}}
            r = json.loads(ask("/setup/api/models", {"answers": a}, **me, **{"X-Wizard": "1"})[1])
            self.assertEqual(len(r["list"]), len(self.w.models.fits.LIST))
            w.updates.NOW.update(id="immich", title="Immich")
            self.assertIn(b"Immich is being updated", ask("/setup/api/install", {}, **me, **{"X-Wizard": "1"})[1])
            w.updates.NOW.clear()
            s.seen = was = time.time() - 100
            w.control._job["at"] = 0
            self.assertFalse(w.control.working())                                                   # the dashboard asks this all day long, and that isn't somebody looking at the page
            self.assertEqual(s.seen, was)
            ask("/setup/api/info", **me)
            self.assertGreater(s.seen, was)
            s.seen = was
            web.close_when_forgotten(s, wiz, .001)
            t.join(5)
            self.assertFalse(t.is_alive())

    def test_rights_end(self):
        """The wizard gets its rights for as long as it's open, and they are gone after it, also when it fails."""
        if not shutil.which("visudo"):
            self.skipTest("no sudo here")
        d = self.d
        (d / "sudoers.d").mkdir()
        (d / "root").mkdir()
        (d / "root/wizard.sh").write_text("")
        me = subprocess.run(["id", "-un"], capture_output=True, text=True).stdout.strip()
        (d / "wizard.json").write_text(json.dumps({"user": me, "work": str(d), "root": str(d / "root")}))
        (d / "bin").mkdir()
        (d / "bin/runuser").write_text(f"#!/bin/sh\ncat {d}/sudoers.d/homelab-setup > {d}/seen\necho 'The wizard is already open'\nexit 1\n")
        (d / "bin/runuser").chmod(0o755)
        env = {**os.environ, "PATH": f"{d}/bin:{os.environ['PATH']}:/usr/sbin", "SETUP_CONFIG": str(d / "wizard.json"), "SETUP_SUDO": str(d / "sudoers.d/homelab-setup"), "SETUP_SAID": str(d / "said.json")}
        r = subprocess.run([sys.executable, str(SRC / "setup.py")], env=env, capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 1, r.stderr)
        self.assertRegex((d / "seen").read_text(), re.escape(me) + r" ALL=\(ALL\) (NOTAFTER=\d{14}Z )?NOPASSWD: ALL")
        self.assertEqual(os.listdir(d / "sudoers.d"), [])
        self.assertIn("already open", json.loads((d / "said.json").read_text())["text"])


if __name__ == "__main__":
    unittest.main()
