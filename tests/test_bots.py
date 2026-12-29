"""The Telegram bots and people of the dashboard, with the real server watch, the real wishlist and the pretend Telegram of phone.py."""
import importlib
import json
import os
import shutil
import stat
import sys
import tempfile
import threading
import time
import unittest
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import phone  # noqa: E402

ONE, TWO, THREE = "1111111:" + "a" * 35, "2222222:" + "b" * 35, "3333333:" + "c" * 35
PARTS = ("watch", "bots", "dash", "newer", "updates", "wishes", "extra", "control", "models", "fits", "news", "news_more")


class Bots(unittest.TestCase):
    def setUp(self):
        try:
            import psutil  # noqa: F401
        except ImportError:
            self.skipTest("needs python3-psutil")
        phone.LONGEST, phone.NAP = 1, .01
        phone.QUEUE.clear()
        phone.HEARD.clear()
        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), phone.H)
        self.srv.daemon_threads = True
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.at = f"http://127.0.0.1:{self.srv.server_address[1]}"
        self.old = os.environ.get("WIZ_TELEGRAM")
        os.environ["WIZ_TELEGRAM"] = self.at
        self.had = {n: sys.modules.pop(n, None) for n in PARTS}
        self.path = list(sys.path)

    def tearDown(self):
        if hasattr(self, "w"):
            self.w.bots.every = lambda: {}                                # every listener stops
        for n, m in self.had.items():
            sys.modules.pop(n, None)
            if m:
                sys.modules[n] = m
        sys.path[:] = self.path
        os.environ.pop("WIZ_TELEGRAM") if self.old is None else os.environ.update(WIZ_TELEGRAM=self.old)
        self.srv.shutdown()
        self.srv.server_close()

    def begin(self, token=ONE, owner="1", second="", apps=()):
        d = self.d = Path(tempfile.mkdtemp())
        for f in [*(HERE.parent / "modules/watch/src").glob("*.py"), HERE.parent / "modules/wishlist/src/wishes.py"]:
            shutil.copy(f, d)
        app = lambda i: {"id": i, "title": i.title(), "url": f"http://{i}", "kind": "app", "containers": [i], "stack": str(d / i), "tagline": "", "category": "media", "local": ""}    # noqa: E731
        (d / "m.json").write_text(json.dumps({"apps": [app(i) for i in ("jellyfin", *apps)], "drives": [], "folders": {}, "appdata": str(d)}))
        (d / "settings.json").write_text(json.dumps({"token": token, "owner": owner, "manifest": str(d / "m.json"), "auto_update": False, "docker_config": str(d), "port": 0, "bind": "127.0.0.1", "wizard": {"version": "1"}}))
        (d / "wishes-settings.json").write_text(json.dumps({"jellyfin": "http://127.0.0.1:9", "address": "", "key": "k", "token": second, "all": True}))
        sys.path.insert(0, str(d))
        importlib.invalidate_caches()
        w = self.w = importlib.import_module("watch")
        self.assertEqual(Path(w.__file__).parent, d)
        w.containers = lambda: {i: {"state": "running", "status": "Up", "health": ""} for i in ("jellyfin", *apps)}
        w.temps = lambda: {"Processor": 51.0}
        w.dash.W = w.updates.W = w.newer.W = w.bots.W = w.control.W = w.models.W = w
        w.wishes.keep_looking = lambda: None
        w.wishes.start(w)
        w.bots.start(w)
        return w

    def go(self, how, who, bot=ONE, **q):
        urllib.request.urlopen(f"{self.at}/{how}?" + urllib.parse.urlencode({"who": who, "name": f"P{who}", "bot": bot.split(":")[0], **q})).close()

    def heard(self, who, bot=ONE, wait=5, has=""):
        """Waits for a message to `who` that holds `has`, and forgets what they got before it."""
        end = time.time() + wait
        while time.time() < end:
            for i, h in enumerate(list(phone.HEARD)):
                if h["who"] == who and h["bot"] == bot.split(":")[0] and has in h["text"] and h["how"] != "answerCallbackQuery":
                    phone.HEARD[:i + 1] = [x for x in phone.HEARD[:i] if x["who"] not in (who, None) or x["bot"] != h["bot"]]
                    return h
            time.sleep(.02)
        return None

    def act(self, *a):
        return self.w.dash.act(*a)

    def until(self, f, wait=5):
        end = time.time() + wait
        while time.time() < end and not f():
            time.sleep(.02)
        self.assertTrue(f())

    def bot(self, token):
        return next((b for b in self.w.bots.public()["bots"] if b["id"] == token.split(":")[0]), None)

    def test_every_command(self):
        """Each ready-made command answers, its switch turns it off, and nobody else ever gets anything."""
        w = self.begin(apps=("backup", "sorter", "clamav"))
        w.backup, w.drops, w.STATE["updates"] = lambda: {"at": 1, "ok": True, "text": "fine"}, lambda: [{"kind": "sorted", "at": 1, "text": "Nosferatu <1922>"}], {"jellyfin": {"ready": True, "old": "1", "new": "2"}}
        w.stuck = lambda: {}
        w.alert("app:x", True, "X is down.")
        self.assertTrue(self.heard(1, has="X is down"))
        word = {"status": "memory", "problems": "X is down", "docker": "jellyfin", "restart": "What should I", "temps": "51", "drives": "Drives", "backup": "01 Jan", "updates": "1 → 2", "sorted": "&lt;1922&gt;", "links": "http://jellyfin", "warnings": "X is down"}
        self.assertEqual(set(word), {c for c, _ in w.bots.public()["commands"]})                 # no cameras here, so no /cams
        for c, x in word.items():
            self.go("say", 1, text="/" + c)
            self.assertTrue(self.heard(1, has=x), c)
        for c, text in (("cams", "isn't installed"), ("help", "/status"), ("start", "Send me the name"), ("nonsense", "/status")):
            self.go("say", 1, text="/" + c)
            self.assertTrue(self.heard(1, has=text), c)
        did = []
        w.updates.install = lambda i, tell: (did.append(i), (True, "Jellyfin is updated."))[1]
        self.go("say", 1, text="/updates")
        self.go("tap", 1, data=self.heard(1, has="1 → 2")["buttons"][0]["callback_data"])
        yes = self.heard(1, has="Update <b>Jellyfin")["buttons"][0]["callback_data"]
        self.go("tap", 2, data=yes)
        self.go("tap", 1, data=yes)
        self.assertTrue(self.heard(1, has="is updated"))
        self.assertEqual(did, ["jellyfin"])
        self.assertTrue(self.act("bot-set", "1111111", {"can": ["docker", "nonsense"]})[0])
        self.assertEqual(self.bot(ONE)["can"], ["docker"])
        for c in set(word) - {"docker"}:
            self.go("say", 1, text="/" + c)
            self.assertTrue(self.heard(1, has="switched off"), c)
        self.go("tap", 1, data=yes)                                                              # an old button of something that is off now
        self.go("tap", 1, data=f"s:do:restart:jellyfin:{int(time.time())}")
        self.go("say", 1, text="/docker")
        self.assertTrue(self.heard(1, has="jellyfin"))
        self.assertEqual(did, ["jellyfin"])
        phone.HEARD.clear()
        w.alert("app:y", True, "Y is down.")                                                     # this kind of warning is off, but the dashboard still knows
        self.go("say", 5, text="/docker")
        self.assertTrue(self.heard(5, has="asked the owner"))
        self.assertFalse([h for h in phone.HEARD if "Y is down" in h["text"]])
        self.assertIn("app:y", w.STATE["alerts"])

    def test_another_bot(self):
        """Setup without any bot. One is added on the dashboard, then a second one for the wishlist, and taken away again."""
        w = self.begin(token="", owner="")
        self.assertEqual(w.bots.public()["bots"], [])
        w.tell("nobody hears this")
        for bad in ("", "123", ONE[:20], "x" + ONE):
            self.assertFalse(self.act("bot-add", bad, {"job": "server"})[0])
        self.assertFalse(self.act("bot-add", ONE, {"job": "everything"})[0])
        self.assertTrue(self.act("bot-add", ONE, {"job": "server"})[0])
        new = w.bots.public()["new"]
        self.assertNotIn(ONE, json.dumps(w.bots.public()))
        self.go("say", 66, text="/start me0000")                                                 # somebody who found the bot, without the code
        self.go("say", 1, text="/start " + new["link"].split("start=")[1])
        self.assertTrue(self.heard(1, has="connected"))
        self.assertEqual((w.OWNER, w.bots.public()["new"]["done"], self.bot(ONE)["can"]), (1, True, w.bots.USUAL))
        self.assertEqual(stat.S_IMODE((self.d / "bots.json").stat().st_mode), 0o600)
        self.go("say", 1, text="/status")
        self.assertTrue(self.heard(1, has="memory"))
        self.assertIn("already", self.act("bot-add", ONE, {"job": "server"})[1])
        # a friend uses the wishlist in the first bot
        self.go("say", 7, text="hello")
        self.until(lambda: w.wishes.people()["waiting"])
        self.assertTrue(self.act("person", "7", {"on": True})[0])
        self.assertTrue(self.heard(7, has="You're in"))
        # a second bot: somebody else's Start doesn't count, the owner's does
        self.act("bot-add", TWO, {"job": "wishlist"})
        code = w.bots.public()["new"]["link"].split("start=")[1]
        self.go("say", 66, bot=TWO, text="/start " + code)
        self.until(lambda: "Somebody else" in w.bots.public()["new"]["text"])
        self.assertIsNone(self.bot(TWO))
        self.go("say", 1, bot=TWO, text="/start " + code)
        self.assertTrue(self.heard(1, bot=TWO, has="connected"))
        self.assertTrue(self.heard(7, has="https://t.me/pretend_2222222_bot"))                    # told in the bot they know
        self.assertEqual((self.bot(TWO)["wish"], self.bot(ONE)["wish"], w.wishes.own()), (True, False, True))
        self.go("say", 7, bot=TWO, text="/wishes")
        self.assertTrue(self.heard(7, bot=TWO, has="empty"))
        phone.HEARD.clear()
        self.go("say", 7, text="/wishes")                                                        # the old one is only the server's now
        self.go("say", 1, bot=TWO, text="/docker")
        self.assertTrue(self.heard(1, bot=TWO, has="Send me the name"))
        self.assertFalse([h for h in phone.HEARD if h["who"] == 7])
        # a restart of the program keeps it all
        self.assertEqual(json.loads((self.d / "bots.json").read_text())["owner"], 1)
        self.assertTrue(self.act("bot-remove", "2222222", None)[0])
        self.assertTrue(self.heard(7, bot=TWO, has="pretend_1111111_bot"))
        self.assertEqual((self.bot(TWO), self.bot(ONE)["wish"]), (None, True))
        self.go("say", 7, text="/wishes")
        self.assertTrue(self.heard(7, has="empty"))
        self.until(lambda: "2222222" not in w.bots.LISTENING, 30)
        # stopped halfway: the code is worth nothing any more
        self.act("bot-add", THREE, {"job": "empty"})
        code = w.bots.public()["new"]["link"].split("start=")[1]
        self.act("bot-stop", "", None)
        self.go("say", 1, bot=THREE, text="/start " + code)
        time.sleep(.6)
        self.assertIsNone(self.bot(THREE))

    def test_from_the_wizard(self):
        """Two bots typed in the wizard; the dashboard's switches go on top, and a damaged file takes nothing away."""
        w = self.begin(second=TWO)
        self.assertEqual([(b["id"], b["wizard"], b["wish"]) for b in w.bots.public()["bots"]], [("1111111", True, False), ("2222222", True, True)])
        self.assertFalse(self.act("bot-remove", "1111111", None)[0])
        self.assertFalse(self.act("bot-add", ONE[:-1] + "z", {"job": "server"})[0])
        self.assertTrue(self.act("bot-set", "2222222", {"can": ["m:virus"]})[0])
        w.tell("a virus", kind="virus")
        self.assertTrue(self.heard(1, has="a virus") and self.heard(1, bot=TWO, has="a virus"))    # to every bot that has it on
        w.tell("warm", kind="heat")
        self.assertTrue(self.heard(1, has="warm"))
        self.assertFalse([h for h in phone.HEARD if h["bot"] == "2222222" and h["text"] == "warm"])
        self.assertTrue(self.act("bot-wish", "1111111", None)[0])
        self.assertTrue(self.bot(ONE)["wish"])
        (self.d / "bots.json").write_text("{ cut in ha")
        self.assertEqual([b["wish"] for b in w.bots.public()["bots"]], [False, True])
        self.assertFalse(self.act("bot-set", "1111111", {"can": []})[0])
        self.assertEqual((self.d / "bots.json").read_text(), "{ cut in ha")
        # Telegram away: it goes out later, once
        real, w.tg = w.tg, lambda *a, **k: (_ for _ in ()).throw(OSError("away"))
        w.tell("later", kind="net")
        w.tg = real
        self.assertEqual(len(w.OUTBOX), 1)
        w.flush()
        w.flush()
        self.assertTrue(self.heard(1, has="later"))
        self.assertIsNone(self.heard(1, wait=.3, has="later"))

    def test_morning(self):
        """Once a day at 8, only in the bots that have it on, and off until somebody wants it."""
        import datetime
        w = self.begin(second=TWO)
        hour = [7]
        w.datetime = type("D", (datetime.datetime,), {"now": classmethod(lambda c, tz=None: c(2026, 12, 25, hour[0], 5))})
        w.newer.busy = lambda: False
        both = lambda: [sum("Good morning" in h["text"] and h["bot"] == b for h in phone.HEARD) for b in ("1111111", "2222222")]      # noqa: E731
        w.daily()
        hour[0] = 8
        w.daily()
        self.assertEqual(both(), [0, 0])
        for n in ("1111111", "2222222"):
            self.act("bot-set", n, {"can": ["m:morning"]})
        w.STATE.pop("morning")
        w.daily()
        w.daily()
        self.assertEqual(both(), [1, 1])

    def test_camera(self):
        """A picture from Frigate goes out as a file, and only for a camera that has a proper name."""
        pics = []

        class Cam(BaseHTTPRequestHandler):
            def do_GET(s):
                body = b'{"cameras": {"front_door": {"enabled": true}, "old": {"enabled": false}}}' if s.path == "/api/config" else b"\xff\xd8picture"
                pics.append(s.path)
                s.send_response(200)
                s.send_header("Content-Length", str(len(body)))
                s.end_headers()
                s.wfile.write(body)

            def do_POST(s):
                pics.append(s.rfile.read(int(s.headers["Content-Length"])))
                s.send_response(200)
                s.send_header("Content-Length", "0")
                s.end_headers()

            def log_message(s, *a):
                pass
        cam = ThreadingHTTPServer(("127.0.0.1", 0), Cam)
        threading.Thread(target=cam.serve_forever, daemon=True).start()
        self.addCleanup(cam.server_close)
        self.addCleanup(cam.shutdown)
        w = self.begin(apps=("frigate",))
        (self.d / "frigate").mkdir()
        (self.d / "frigate/.env").write_text(f"CAMERA_LOGIN=secret\nAPI_PORT={cam.server_address[1]}\n")
        self.go("say", 1, text="/cams")
        r = self.heard(1, has="Which camera")
        self.assertEqual([(b["text"], b["callback_data"]) for b in r["buttons"]], [("front door", "s:up:cam:front_door")])
        w.base = lambda t: f"http://127.0.0.1:{cam.server_address[1]}/"
        w.snap("front_door", "1111111")
        self.assertIn(b"\xff\xd8picture", pics[-1])
        n = len(pics)
        w.tg = lambda *a, **k: None
        w.snap("../config", "1111111")
        self.assertEqual(len(pics), n)


if __name__ == "__main__":
    unittest.main()
