#!/usr/bin/env python3
"""Run on a TEST computer after an installation: does everything really work, not just run?

    python3 tests/after.py ANSWERS.json [apps] [drop] [backup] [watch] [camera] [virus] [scan] [wishes] [ai] [update] [control]
"""
import base64
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

if subprocess.run(["systemd-detect-virt", "--vm", "-q"]).returncode:
    sys.exit("Only in a virtual machine: this is a test, it changes the apps it finds.")
A = json.loads(Path(sys.argv[1]).read_text())
PW, NAME, MAIL = A["secrets"]["owner.password"], A["answers"]["owner"]["name"], A["answers"]["owner"].get("email", "")
M = json.loads((Path.home() / "homelab/wizard/manifest.json").read_text())
APPS = {a["id"]: a for a in M["apps"]}
DIRS = {k: Path(v["path"]) for k, v in M["folders"].items()}
bad = 0


def say(ok, text):
    global bad
    bad += not ok
    print(("✓ " if ok else "✗ ") + text, flush=True)
    return ok


def http(method, url, body=None, headers=None, form=None):
    h = dict(headers or {})
    data = urllib.parse.urlencode(form).encode() if form else json.dumps(body).encode() if body is not None else None
    if body is not None and not form:
        h.setdefault("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(urllib.request.Request(url, data=data, method=method, headers=h), timeout=30) as r:
            c, t, H = r.status, r.read(), r.headers
    except urllib.error.HTTPError as e:
        c, t, H = e.code, e.read(), e.headers
    except OSError as e:
        return 0, str(e), {}
    try:
        return c, json.loads(t), H
    except ValueError:
        return c, t.decode(errors="replace"), H


def sh(*a):
    p = subprocess.run(a, capture_output=True, text=True, errors="replace")
    return p.returncode, p.stdout + p.stderr


JF = {"Authorization": 'MediaBrowser Client="t", Device="t", DeviceId="t", Version="1"'}


def jellyfin():
    c, x, _ = http("POST", APPS["jellyfin"]["local"] + "/Users/AuthenticateByName", {"Username": NAME, "Pw": PW}, JF)
    return c, {"Authorization": JF["Authorization"] + f', Token="{x["AccessToken"]}"'} if c == 200 else {}


def ha(u, pw):
    me = {"client_id": u + "/", "redirect_uri": u + "/", "handler": ["homeassistant", None]}
    f = http("POST", u + "/auth/login_flow", me)[1]
    return isinstance(f, dict) and http("POST", f"{u}/auth/login_flow/{f.get('flow_id')}", {"client_id": u + "/", "username": NAME, "password": pw})[1].get("type") == "create_entry"


def logins(u):
    """app -> a login that has to work, and the same one with a wrong password that must not"""
    def tries(pw):
        yield "jellyfin", lambda: http("POST", u("jellyfin") + "/Users/AuthenticateByName", {"Username": NAME, "Pw": pw}, JF)[0] == 200
        yield "navidrome", lambda: http("POST", u("navidrome") + "/auth/login", {"username": NAME, "password": pw})[0] == 200
        yield "portainer", lambda: http("POST", u("portainer") + "/api/auth", {"Username": NAME, "Password": pw})[0] == 200
        yield "actual", lambda: "token" in str(http("POST", u("actual") + "/account/login", {"loginMethod": "password", "password": pw})[1])
        yield "mealie", lambda: http("POST", u("mealie") + "/api/auth/token", form={"username": MAIL, "password": pw})[0] == 200
        yield "immich", lambda: http("POST", u("immich") + "/api/auth/login", {"email": MAIL, "password": pw})[0] == 201
        yield "paperless", lambda: http("POST", u("paperless") + "/api/token/", {"username": NAME, "password": pw})[0] == 200
        yield "kavita", lambda: http("POST", u("kavita") + "/api/account/login", {"username": NAME, "password": pw})[0] == 200
        yield "ai", lambda: http("POST", u("ai") + "/api/v1/auths/signin", {"email": MAIL, "password": pw})[0] == 200
        yield "gamevault", lambda: http("GET", u("gamevault") + "/api/auth/basic/login", headers={"Authorization": "Basic " + base64.b64encode(f"{NAME}:{pw}".encode()).decode()})[0] == 200
        yield "homeassistant", lambda: ha(u("homeassistant"), pw)
        yield "watch", lambda: http("POST", u("watch") + "/api/login", {"password": pw}, {"X-Home": "1"})[1].get("ok") is True
        yield "frigate", lambda: http("POST", u("frigate").replace("http:", "https:") + "/api/login", {"user": NAME, "password": pw})[0] == 200
    return tries


def apps():
    code, out = sh("sudo", "docker", "ps", "-a", "--format", "{{.Names}}|{{.State}}|{{.Status}}")
    st = {x.split("|")[0]: x.split("|")[1:] for x in out.splitlines()}
    for i, a in APPS.items():
        for c in a["containers"]:
            s = st.get(c, ["missing", ""])
            say(s[0] == "running" and "unhealthy" not in s[1], f"{i}: {c} {s[1] or s[0]}")
    tries = logins(lambda i: APPS[i]["local"])
    for (i, good), (_, wrong) in zip(tries(PW), tries("wrong-password-1")):
        if i in APPS and i != "frigate":
            say(good(), f"{i}: login works")
            say(not wrong(), f"{i}: a wrong password is refused")
    if "search" in APPS:
        c, x, _ = http("GET", APPS["search"]["local"] + "/search?q=wikipedia")
        say(c == 200 and "wikipedia.org" in str(x), "search: finds something")
    if "jellyfin" in APPS:
        _, h = jellyfin()
        say(len(http("GET", APPS["jellyfin"]["local"] + "/Library/VirtualFolders", headers=h)[1]) >= 5, "jellyfin: libraries are there")
    leaks = [str(p) for p in (Path.home() / "homelab").rglob("*") if p.is_file() and p.suffix in (".log", ".md", ".json") and PW in p.read_text(errors="replace")]
    say(not leaks, "the password is in no log, description or answers file " + " ".join(leaks))
    open_env = [str(p) for p in (Path.home() / "homelab").rglob(".env") if p.stat().st_mode & 0o077]
    say(not open_env, "only you can read the key files " + " ".join(open_env))


def video(p: Path, mb=45):
    p.parent.mkdir(parents=True, exist_ok=True)
    with open(p, "wb") as f:
        f.write(b"\x1a\x45\xdf\xa3\x01\x00\x00\x00\x00\x00\x00\x23\x42\x86\x81\x01\x42\xf7\x81\x01\x42\xf2\x81\x04\x42\xf3\x81\x08\x42\x82\x88matroska")
        f.write(p.name.encode())
        f.truncate(mb * 2 ** 20)


def drop():
    d = DIRS["drop"]
    video(d / "Night of the Living Dead 1968.mkv")
    video(d / "Nosferatu (1922)/title_t00.mkv")
    (d / "Nosferatu (1922)/title_t00.en.srt").write_text("1\n00:00:01,000 --> 00:00:02,000\nHi\n")
    video(d / "The.Lone.Ranger.S01E02.mkv")
    video(d / "Cowboy Bebop S01E01.mkv")
    video(d / "title_t00.mkv")
    (d / "holiday.exe").write_text("not a movie")
    video(DIRS["movies"] / "Metropolis (1927)/Metropolis (1927).mkv")          # one that's already there
    video(d / "Metropolis (1927).mkv", 46)
    end = time.time() + 420
    want = {"movie": (DIRS["movies"], r"Night of the Living Dead \(1968\)/.*\.mkv"), "movie in a folder": (DIRS["movies"], r"Nosferatu.*\(1922\)/.*\.mkv"),
            "its subtitles": (DIRS["movies"], r"Nosferatu.*\(1922\)/.*\.srt"), "show": (DIRS["shows"], r"The Lone Ranger.*/Season 0?1/.*S01E02.*\.mkv"), "anime": (DIRS["anime"], r"Cowboy Bebop.*/Season 0?1/.*S01E01.*\.mkv")}
    got = {}
    while time.time() < end and len(got) < len(want):
        for k, (top, rx) in want.items():
            hit = next((str(p) for p in top.rglob("*") if p.is_file() and re.fullmatch(rx, str(p.relative_to(top)))), None)
            if hit:
                got[k] = hit
        time.sleep(5)
    for k in want:
        say(k in got, f"drop folder, {k}: {got.get(k, 'NOT sorted')}")
    time.sleep(35)
    say((d / "title_t00.mkv").exists(), "a file without a real name stays where it is")
    note = next(iter(d.glob("What needs you*")), None)
    say(bool(note) and "title_t00" in note.read_text(), "and the note says so: " + (note.read_text().strip().replace("\n", " / ")[-230:] if note else "no note"))
    say((DIRS["movies"] / "Metropolis (1927)/Metropolis (1927).mkv").stat().st_size == 45 * 2 ** 20, "a movie that was already there isn't overwritten")
    if "jellyfin" in APPS:
        _, h = jellyfin()
        for _ in range(24):
            n = [x["Name"] for x in http("GET", APPS["jellyfin"]["local"] + "/Items?Recursive=true&IncludeItemTypes=Movie,Series", headers=h)[1].get("Items", [])]
            if len(n) >= 4:
                break
            time.sleep(5)
        say(len(n) >= 4, f"Jellyfin shows them by itself: {n}")


def backup():
    sh("sudo", "systemctl", "start", "homelab-backup.service")
    _, out = sh("sudo", "cat", "/var/lib/homelab/backup.json")
    say('"ok": true' in out, "backup: " + out.strip()[:200])
    f = sorted((DIRS["backups"] / "settings").glob("homelab-*.tar.zst"))
    say(bool(f) and f[-1].stat().st_mode & 0o077 == 0, "only you can read the backup file")
    t = Path("/tmp/back")
    sh("sudo", "rm", "-rf", str(t))
    t.mkdir()
    code, out = sh("sudo", "tar", "--zstd", "-xf", str(f[-1]), "-C", str(t))
    say(code == 0, "the backup file unpacks " + out[-150:])
    _, names = sh("sudo", "find", str(t), "-type", "f")
    dbs = [n for n in names.splitlines() if n.endswith((".db", ".sqlite", ".sqlite3")) and "SQLite" in sh("sudo", "head", "-c", "15", n)[1]]
    broken = [n for n in dbs if sh("sudo", "python3", "-c", "import sqlite3,sys;print(sqlite3.connect(sys.argv[1]).execute('pragma quick_check').fetchone()[0])", n)[1].strip() != "ok"]
    say(bool(dbs) and not broken, f"{len(dbs)} databases in it, all whole {broken}")
    for i, a in APPS.items():
        for p in a["backup"].get("paths", []):
            if sh("sudo", "find", p, "-type", "f", "-size", "+0")[1].strip():
                say(p in names, f"backup has {i}: {p}")
        for pg in a["backup"].get("postgres", []):
            _, n = sh("sudo", "bash", "-c", f"zcat '{t}/databases/{pg['container']}.sql.gz' | grep -c '^CREATE TABLE'")
            say(n.strip().isdigit() and int(n) > 5, f"backup has the database of {i}, {n.strip()} tables")


def watch():
    u = APPS["watch"]["local"]
    say(http("GET", u + "/api/all")[0] == 401, "dashboard: closed without a login")
    say(http("GET", u + "/api/all", headers={"Tailscale-User-Login": "someone@example.org"})[0] == 401, "dashboard: a made-up Tailscale name doesn't get in")
    c, x, h = http("POST", u + "/api/login", {"password": PW}, {"X-Home": "1"})
    ck = {"Cookie": (h.get("Set-Cookie") or "").split(";")[0], "X-Home": "1"}
    c, d, _ = http("GET", u + "/api/all", headers=ck)
    say(c == 200 and len(d["apps"]) >= 3, f"dashboard: shows {len(d.get('apps', []))} apps, {len(d.get('drives', []))} drives; states {sorted({a['state'] for a in d['apps']})}; alerts {[a['text'] for a in d['alerts']]}")
    L = http("GET", u + "/api/live", headers=ck)[1]
    say({"cpu", "ram", "temps", "progress"} <= set(L), f"dashboard: live numbers, processor {L.get('cpu')}%")
    pages = {i: http("GET", u + "/api/help?a=" + i, headers=ck)[1].get("text", "") for i in [*APPS, "server"] if i not in ("watch", "backup")}
    say(all(len(x) > 200 and "{dir" not in x for x in pages.values()), f"dashboard: {len(pages)} help pages")
    n = http("GET", u + "/api/notes?a=navidrome", headers=ck)[1].get("text", "") if "navidrome" in APPS else "## "
    say("## " in n, f"dashboard: what's new, {len(n)} letters")
    c, x, _ = http("POST", u + "/api/act", {"action": "docker", "target": "stop"}, ck)
    say(x.get("ok") is False, "dashboard: no way to stop Docker")
    t = next(i for i in ("navidrome", "actual", "paperless", "jellyfin") if i in APPS)
    say(http("POST", u + "/api/act", {"action": "restart", "target": t}, {"X-Home": "1"})[0] == 401, "restart button: closed without a login")
    c, x, _ = http("POST", u + "/api/act", {"action": "restart", "target": t}, ck)
    say(x.get("ok") is True, f"restart button: {x}")
    c, x, _ = http("GET", u + "/api/logs?c=" + APPS[t]["containers"][0], headers=ck)
    say(c == 200 and len(x["text"]) > 50, "log button")
    c, x, _ = http("POST", u + "/api/act", {"action": "backup", "target": ""}, ck)
    say(x.get("ok") is True, f"backup button: {x}")


def env(i):
    return dict(x.split("=", 1) for x in (Path.home() / f"homelab/stacks/{i}/.env").read_text().splitlines() if "=" in x and x[0] != "#")


def camera():
    """With tests/camera.sh running and answered as a Tapo camera called 'Front door'."""
    u = f"http://127.0.0.1:{env('frigate')['API_PORT']}"
    st = {}
    for _ in range(20):
        st = http("GET", u + "/api/stats")[1]
        c = st.get("cameras", {}).get("front_door", {}) if isinstance(st, dict) else {}
        if c.get("camera_fps", 0) > 3:
            break
        time.sleep(5)
    say(c.get("camera_fps", 0) > 3, f"camera: {c.get('camera_fps')} pictures a second, {c.get('detection_fps')} looked at")
    d = st.get("detectors", {})
    say(bool(d) and all(0 < x["inference_speed"] < 500 for x in d.values()), f"camera: recognising takes {[(k, x['inference_speed']) for k, x in d.items()]} ms")
    ev = []
    for _ in range(24):
        ev = [e for e in http("GET", u + "/api/events?limit=50")[1] if e.get("camera") == "front_door"]
        if any(e.get("has_clip") and e.get("end_time") for e in ev):
            break
        time.sleep(5)
    say(any(e["label"] == "cat" for e in ev), f"camera: it sees {sorted({e['label'] for e in ev})}, {len(ev)} times")
    e = next((e for e in ev if e.get("has_clip") and e.get("end_time")), None)
    r = subprocess.run(["curl", "-s", "-m", "60", "-o", "/tmp/clip.mp4", "-w", "%{http_code}", u + f"/api/events/{e['id']}/clip.mp4"], capture_output=True, text=True).stdout if e else "no clip"
    size = Path("/tmp/clip.mp4").stat().st_size if r == "200" else 0
    say(size > 20_000, f"camera: the recording plays back, {size // 1000} kB ({r})")
    n = sh("sudo", "find", str(DIRS["cameras"]), "-name", "*.mp4")[1].count(".mp4")
    say(n > 0, f"camera: {n} recordings in {DIRS['cameras']}")
    say(http("GET", APPS["frigate"]["local"].replace("http:", "https:") + "/api/events")[0] in (0, 401), "camera: closed without a login")


def virus():
    """The test file every virus scanner knows; written backwards here, or this script would be a find too."""
    d = next(DIRS[k] for k in ("movies", "music", "documents", "photos") if k in DIRS)
    f = d / "test-virus.txt"
    f.write_text("*H+H$!ELIF-TSET-SURIVITNA-DRADNATS-RACIE$}7)CC7)^P(45XZP\\4[PA@%P!O5X"[::-1])
    _, out = sh("bash", "-c", "cd ~/homelab/watch && python3 -c \"import watch; watch.virus_scan(); print(watch.STATE['virus'])\"")
    f.unlink()
    say("test-virus.txt" in out and "'ok': True" in out, "virus scan finds the test file: " + out.strip()[-300:])


def bots():
    """A server that was set up without a bot: one is added on the dashboard, with the pretend Telegram. Then every command, the switches, and what's left after a restart."""
    P, u, tok = "http://127.0.0.1:9900", APPS["watch"]["local"], "3333333:" + "pretend-token-for-the-test-computer"
    ck = {"Cookie": (http("POST", u + "/api/login", {"password": PW}, {"X-Home": "1"})[2].get("Set-Cookie") or "").split(";")[0], "X-Home": "1"}
    act = lambda action, target, data=None, h=ck: http("POST", u + "/api/act", {"action": action, "target": target, "data": data}, h)       # noqa: E731
    look = lambda: http("GET", u + "/api/all", headers=ck)[1]                 # noqa: E731
    heard = lambda: [x for x in http("GET", f"{P}/heard?who=424242")[1] if x["how"] != "answerCallbackQuery"]        # noqa: E731

    def do(what, wait=25, **q):
        n, end = len(heard()), time.time() + wait
        http("GET", f"{P}/{what}?" + urllib.parse.urlencode({"who": 424242, "name": "Owner", "bot": "3333333", **q}))
        while time.time() < end and len(heard()) == n:
            time.sleep(.3)
        return heard()[n:]
    say(act("bot-add", tok, {"job": "server"}, {"X-Home": "1"})[0] == 401, "adding a bot needs the password")
    if "3333333" not in [b["id"] for b in look()["bots"]["bots"]]:
        say(look()["bots"]["bots"] == [], "no bot yet")
        say(act("bot-add", tok, {"job": "server"})[1]["ok"], "the token is accepted")
        r = do("say", 40, text="/start " + look()["bots"]["new"]["link"].split("start=")[1])
        say(r and "connected" in r[0]["text"], "Start is pressed, and it's connected: " + (r[0]["text"] if r else "nothing"))
    b = look()["bots"]
    say(tok not in json.dumps(b), "the page never gets the token")
    say(oct((Path.home() / "homelab/watch/bots.json").stat().st_mode)[-3:] == "600", "its file is closed for others")
    for c, _ in b["commands"]:
        r = do("say", text="/" + c)
        say(bool(r) and "switched off" not in r[0]["text"] and "isn't installed" not in r[0]["text"], f"/{c}: {(r[0]['text'] if r else 'NOTHING').replace(chr(10), ' / ')[:230]}")
        if c == "cams" and r and r[0]["buttons"]:
            r = do("tap", 40, data=r[0]["buttons"][0]["callback_data"])
            say(bool(r) and r[0]["how"] == "sendPhoto", f"a picture from the camera: {r[0]['how'] + ' ' + r[0]['text'] if r else 'nothing'}")
    all_on = b["bots"][0]["can"]
    act("bot-set", "3333333", {"can": [x for x in all_on if x != "temps"]})
    r = do("say", text="/temps")
    say(bool(r) and "switched off" in r[0]["text"], "a switch turned off")
    sh("sudo", "systemctl", "restart", "homelab-watch")
    time.sleep(12)
    say(look()["bots"]["bots"][0]["can"] == [x for x in all_on if x != "temps"], "still off after a restart of the program")
    act("bot-set", "3333333", {"can": all_on})
    r = do("say", 40, text="/status")
    say(bool(r) and "emory" in r[0]["text"], "and the bot still answers")
    say("bots.json" in sh("sudo", "cat", "/etc/homelab/backup.json")[1] if "backup" in APPS else True, "the nightly backup takes the bots along")


def wishes():
    """The wishlist from the phone's side, with the pretend Telegram of tests/phone.py. The owner is number 424242; 777777 is a friend and 88 a stranger."""
    P, d = "http://127.0.0.1:9900", DIRS["drop"]
    names = {424242: "Owner", 777777: "Kim", 88: "Stranger"}
    heard = lambda who: http("GET", f"{P}/heard?who={who}")[1]                # noqa: E731
    number = lambda key: (A.get("secrets", {}).get(key) or "").split(":")[0]  # noqa: E731
    mine = json.loads((Path.home() / "homelab/watch/bots.json").read_text())
    server = number("watch.WATCH_TOKEN") or next(iter(mine.get("bots", {})), "")
    own = json.loads((Path.home() / "homelab/watch/wishes-settings.json").read_text()).get("token")
    bot = own.split(":")[0] if own else server
    print("one bot for both" if bot == server else "two bots")

    def do(what, who, wait=20, bot=bot, **q):
        """-> what the bot said to `who` after it"""
        n = len(heard(who))
        http("GET", f"{P}/{what}?" + urllib.parse.urlencode({"who": who, "name": names[who], "bot": bot, **q}))
        end = time.time() + wait
        while time.time() < end and not [x for x in heard(who)[n:] if x["how"] != "answerCallbackQuery"]:
            time.sleep(.5)
        time.sleep(1)
        return heard(who)[n:]

    def button(said, word):
        return next((b["callback_data"] for x in said for b in x["buttons"] if word in b["text"]), "")
    text = lambda said: " / ".join(x["text"].replace("\n", " ") for x in said if x["text"])     # noqa: E731
    before = len(heard(424242))
    r = do("say", 777777, text="hello")
    say("asked the owner" in text(r), "a friend writes for the first time: " + text(r))
    ask = heard(424242)[before:]
    say("Kim" in text(ask) and button(ask, "Allow"), "the owner is asked: " + text(ask))
    say(not do("say", 777777, 6, text="Nosferatu 1922"), "until then the friend gets nothing")
    do("tap", 777777, 5, data="w:yes:777777")
    say(not do("say", 777777, 6, text="Nosferatu 1922"), "the friend can't press Allow themselves")
    r = do("tap", 424242, 10, data=button(ask, "Allow"))
    say("You're in" in text(heard(777777)), "allowed, and the friend hears it")
    for t in ("/docker", "/status", "/links", "/warnings", "/people"):
        r = do("say", 777777, 15, text=t)
        say("Send me the name" in text(r) and "Jellyfin" not in text(r), f"the friend sends {t}: {text(r)[:90]}")
    if bot != server:
        say(not do("say", 777777, 8, bot=server, text="/status"), "the server bot says nothing to the friend")
        r = do("say", 424242, 15, text="/status")
        say("Send me the name" in text(r) and "memory" not in text(r).lower(), "the wishlist bot knows nothing about the server, not even for the owner: " + text(r)[:90])
    r = do("say", 424242, 15, bot=server, text="/docker")
    say("jellyfin" in text(r).lower(), "the owner sends /docker: " + text(r)[:90])
    r = do("say", 777777, 60, text="Nosferatu 1922")
    say("Which one" in text(r), "a name gives a choice: " + str([b["text"] for x in r for b in x["buttons"]]))
    pick = button(r, "(1922)")
    r = do("tap", 777777, 60, data=pick)
    say(any(x["photo"] for x in r) and button(r, "Add"), "with the poster: " + text(r)[:120])
    n = len(heard(424242))
    add = button(r, "Add")
    r = do("tap", 777777, data=add)
    say("on the wishlist" in text(r), "added: " + text(r))
    say("Nosferatu" in text(heard(424242)[n:]), "the owner hears it: " + text(heard(424242)[n:]))
    say("on your list already" in text(do("tap", 777777, 5, data=add)), "twice doesn't put it on twice")
    r = do("say", 424242, text="/wishes")
    say("Nosferatu" in text(r) and "Kim" in text(r), "/wishes of the owner: " + text(r))
    n = len(heard(777777))
    video(d / "Nosferatu (1922).mkv")
    end = time.time() + 900
    while time.time() < end and "in Jellyfin now" not in text(heard(777777)[n:]):
        time.sleep(5)
    say("in Jellyfin now" in text(heard(777777)[n:]), f"the movie goes in the drop folder, and after {int(time.time() - end + 900)} seconds the friend hears: {text(heard(777777)[n:])}")
    say("empty" in text(do("say", 777777, text="/wishes")), "and it's off the list")
    r = do("say", 777777, 60, text="Nosferatu 1922")
    say("already" in text(do("tap", 777777, 60, data=button(r, "(1922)"))), "asked again, it says it's there already")
    # music, and the owner's answers
    r = do("say", 777777, 60, text="Clair de lune Debussy")
    n = len(heard(777777))
    do("tap", 777777, 60, data=button(r, "music"))
    end = time.time() + 150
    while time.time() < end and not button(heard(777777)[n:], "Debussy"):
        time.sleep(1)
    r = do("tap", 777777, 60, data=button(heard(777777)[n:], "Debussy"))
    n = len(heard(424242))
    do("tap", 777777, data=button(r, "Add"))
    ask = heard(424242)[n:]
    say(button(ask, "Couldn't find"), "a song wish, and the owner's buttons: " + str([b["text"] for x in ask for b in x["buttons"]]))
    for word, hears in (("looking for", "is looking for"), ("Couldn't find", "couldn't find"), ("on the server", "is on the server now")):
        n = len(heard(777777))
        do("tap", 424242, 5, data=button(ask, word))
        say(hears in text(heard(777777)[n:]), f"the owner taps '{word}', the friend hears: {text(heard(777777)[n:])[:120]}")
    say("Clair" in text(do("say", 777777, text="/ready")), "/ready shows it")
    r = do("say", 424242, bot=server, text="/restart")
    say(button(r, "Docker") and button(r, "computer"), "/restart gives a choice: " + str([b["text"] for x in r for b in x["buttons"]]))
    r = do("tap", 424242, bot=server, data=button(r, "Jellyfin"))
    say("Restart" in text(r) and button(r, "Yes"), "it asks first: " + text(r))
    yes = button(r, "Yes")
    n = len(heard(777777))
    do("tap", 777777, 5, bot=server, data=yes)
    say(not [x for x in heard(777777)[n:] if x["text"]], "somebody else gets nothing out of that button")
    say("is restarted" in text(do("tap", 424242, 120, bot=server, data=yes)), "the owner's Yes restarts Jellyfin")
    # the People page
    u = APPS["watch"]["local"]
    ck = {"Cookie": (http("POST", u + "/api/login", {"password": PW}, {"X-Home": "1"})[2].get("Set-Cookie") or "").split(";")[0], "X-Home": "1"}
    person = lambda **d: http("POST", u + "/api/act", {"action": "person", "target": "777777", "data": d}, ck)[1]      # noqa: E731
    say([p["name"] for p in http("GET", u + "/api/all", headers=ck)[1]["people"]["people"]] == ["Kim"], "the People page shows Kim")
    person(can=["all"])
    say("not add" in text(do("say", 777777, text="Metropolis")), "wishing switched off on the page: Kim can only look")
    person(on=False)
    say(not do("say", 777777, 6, text="/wishes"), "locked out on the page: silence")
    person(on=True)
    do("tap", 424242, 5, data="w:no:777777")
    say(not do("say", 777777, 6, text="Metropolis"), "taken off, the friend gets nothing any more")


def scan():
    """The drop folder with a virus scanner: a virus stays out, something too big is never called safe."""
    d, u = DIRS["drop"], APPS["watch"]["local"]
    bad_file = "*H+H$!ELIF-TSET-SURIVITNA-DRADNATS-RACIE$}7)CC7)^P(45XZP\\4[PA@%P!O5X"[::-1]
    ck = {"Cookie": (http("POST", u + "/api/login", {"password": PW}, {"X-Home": "1"})[2].get("Set-Cookie") or "").split(";")[0], "X-Home": "1"}
    (d / "Night of the Living Dead (1968)").mkdir(parents=True, exist_ok=True)
    video(d / "Night of the Living Dead (1968)/movie.mkv")
    (d / "Night of the Living Dead (1968)/player.exe").write_text(bad_file)
    video(d / "The General (1926).mkv")
    video(d / "Metropolis (1927).mkv", 2100)                                 # an empty hole, it takes no room
    general, big = DIRS["movies"] / "The General (1926)", DIRS["movies"] / "Metropolis (1927)"
    end = time.time() + 900
    while time.time() < end and not (general.exists() and big.exists()):
        time.sleep(5)
    time.sleep(60)
    say(general.exists(), "a clean movie is sorted")
    say(big.exists(), "one of more than 2 GB is sorted too")
    say((d / "Night of the Living Dead (1968)/player.exe").exists() and not list(DIRS["movies"].glob("Night of*")), "the one with a virus in it stays out of the library")
    note = next(iter(d.glob("What needs you*")), None)
    say(bool(note) and "virus scanner found" in note.read_text(), "the note says why: " + (note.read_text().strip().replace("\n", " / ")[-260:] if note else "no note"))
    x = http("GET", u + "/api/all", headers=ck)[1]
    print("  dashboard:", json.dumps(x.get("drops"), ensure_ascii=False)[:900])


def update():
    """The dashboard's update button: from a really old Mosquitto to the newest, and back again when the new one is broken."""
    u, stack = APPS["watch"]["local"], Path.home() / "homelab/stacks/mosquitto"
    h = http("POST", u + "/api/login", {"password": PW}, {"X-Home": "1"})[2]
    ck = {"Cookie": (h.get("Set-Cookie") or "").split(";")[0], "X-Home": "1"}
    D = lambda *a: sh("sudo", "docker", *a)                                   # noqa: E731
    up = lambda: D("compose", "-f", str(stack / "compose.yml"), "up", "-d", "--force-recreate")      # noqa: E731
    image = lambda: D("inspect", "-f", "{{.Image}}", "mosquitto")[1].strip()   # noqa: E731
    look = lambda: http("GET", u + "/api/all", headers=ck)[1]["updates"]       # noqa: E731

    def press(action, target, until, wait):
        c, x, _ = http("POST", u + "/api/act", {"action": action, "target": target}, ck)
        end, seen = time.time() + wait, set()
        while time.time() < end:
            time.sleep(1)
            x = look()
            seen.add((x.get("progress") or {}).get("stage", ""))
            if until(x):
                break
        return x, sorted(filter(None, seen))

    new = D("image", "inspect", "-f", "{{.Id}}", "eclipse-mosquitto:2")[1].strip()
    D("pull", "-q", "eclipse-mosquitto:2.0.18")
    D("tag", "eclipse-mosquitto:2.0.18", "eclipse-mosquitto:2")
    up()
    old = image()
    if not say(old != new, "update: the old version runs"):
        return
    x, _ = press("check", "", lambda x: x["checked"] and not x["checking"] and any(i["id"] == "mosquitto" for i in x["items"]), 600)
    it = next((i for i in x["items"] if i["id"] == "mosquitto"), {})
    say(bool(it) and image() == old, f"update: found, and nothing installed by itself: {it.get('old')} → {it.get('new')}")
    t0 = time.time()
    x, seen = press("update", "mosquitto", lambda x: x["history"] and x["history"][0]["at"] > t0, 400)
    say(image() == new != old, f"update: {x['history'][0]['text'] if x['history'] else 'nothing happened'} Steps shown: {seen}")
    # a broken new version, from a shop of our own
    f, keep = stack / "compose.yml", (stack / "compose.yml").read_text()
    mine = "127.0.0.1:5055/mosquitto:2"
    D("run", "-d", "--name", "testshop", "-p", "127.0.0.1:5055:5000", "registry:2")
    time.sleep(4)
    try:
        D("tag", new, mine); D("push", "-q", mine)                              # noqa: E702
        f.write_text(keep.replace("eclipse-mosquitto:2", mine))
        up()
        sh("bash", "-c", f"printf 'FROM {mine}\\nENTRYPOINT [\"false\"]\\n' | sudo docker build -q -t {mine} - && sudo docker push -q {mine} && sudo docker tag {new} {mine}")
        t0 = time.time()
        x, seen = press("update", "mosquitto", lambda x: x["history"] and x["history"][0]["at"] > t0, 700)
        st = D("inspect", "-f", "{{.State.Status}}", "mosquitto")[1].strip()
        say(x["history"][0]["result"] == "back" and image() == new and st == "running", f"update: a broken one goes back: {x['history'][0]['text']} Steps shown: {seen}")
    finally:
        f.write_text(keep)
        up()
        D("rm", "-f", "testshop")
        D("rmi", mine)


def ai():
    u = APPS["ai"]["local"]
    t = http("POST", u + "/api/v1/auths/signin", {"email": MAIL, "password": PW})[1].get("token")
    h = {"Authorization": f"Bearer {t}"}
    models = [m["id"] for m in http("GET", u + "/api/models", headers=h)[1].get("data", [])]
    say(env("ai").get("MODEL") in models, f"AI: models {models}")
    p = subprocess.run(["curl", "-s", "-m", "600", u + "/api/chat/completions", "-H", f"Authorization: Bearer {t}", "-H", "Content-Type: application/json", "-d",
                        json.dumps({"model": env("ai").get("MODEL"), "stream": False, "messages": [{"role": "user", "content": "What is the capital of France? One word."}]})], capture_output=True, text=True).stdout
    say("paris" in p.lower(), "AI answers: " + p[-200:])
    say(http("GET", u + "/api/models")[0] in (401, 403), "AI: closed without a login")


def control():
    """Everything the wizard put there, changed from the dashboard: the wizard's own page inside it, an app added, apps off and on, AI models, the morning news, the computer's own programs.
    Downloads one tiny AI model (0.5 GB) when there's none yet."""
    u = APPS["watch"]["local"]
    r = http("POST", u + "/api/login", {"password": PW}, {"X-Home": "1"})
    ck = {"Cookie": (r[2].get("Set-Cookie") or "").split(";")[0], "X-Home": "1"}
    act = lambda action, target="", data=None: http("POST", u + "/api/act", {"action": action, "target": target, "data": data}, ck)[1]       # noqa: E731
    look = lambda: http("GET", u + "/api/all", headers=ck)[1]                 # noqa: E731
    up = lambda c: sh("docker", "inspect", "-f", "{{.State.Running}} {{.State.StartedAt}}", c)[1].strip()       # noqa: E731
    rights = lambda: sh("sudo", "ls", "/etc/sudoers.d")[1]                    # noqa: E731

    def until(f, wait, step=2):
        end = time.time() + wait
        while time.time() < end:
            if x := f():
                return x
            time.sleep(step)
        return f()
    d = look()
    v = {x["id"]: x["version"] for x in d["updates"]["all"]}
    say(all(re.match(r"\d+\.\d", v[i]) and v[i] != "24.04" for i in ("jellyfin", "paperless", "ai") if i in v), "every app shows its version: " + ", ".join(f"{x['title']} {x['version'] or '?'}" for x in d["updates"]["all"]))
    p = until(lambda: (look()["programs"] or {}).get("looked") and look()["programs"], 90)
    say(bool(p) and {"docker", "system"} <= {x["id"] for x in p["items"]}, "the computer itself: " + ", ".join(f"{x['title']} {x['have']}" + (f", {x['count']} waiting" if x["count"] else "") for x in (p or {"items": []})["items"]))

    # the wizard inside the dashboard
    say(http("GET", u + "/setup/api/info")[0] == 401, "the wizard stays closed without the password")
    say("homelab-setup" not in rights(), "no extra rights lying around")
    r = act("setup")
    say(r.get("ok"), f"the wizard opens: {r}")
    w = {**ck, "X-Wizard": "1"}
    i = http("GET", u + "/setup/api/info", headers=w)[1]
    say(i.get("dash") is True and "homelab-setup" in rights(), "it's the real one, with rights for as long as it's open")
    a, before = i["answers"], {c: up(c) for x in APPS.values() for c in x["containers"]}
    new = os.environ.get("ADD", "mosquitto")
    a["apps"][new] = {"mode": "install", "gpu": "cpu"}
    http("POST", u + "/setup/api/save", {"answers": a, "secrets": {"owner.password": PW}}, w)
    r = http("POST", u + "/setup/api/install", {}, w)[1]
    say(isinstance(r, dict) and r.get("ok"), f"adding an app: {str(r)[:300]}")
    j = until(lambda: (x := http("GET", u + "/setup/api/progress", headers=w)[1]) and isinstance(x, dict) and x.get("state") not in ("running", None) and x, 900, 3)
    say(bool(j) and j["state"] in ("done", "ready"), f"the wizard is done: {j and j.get('state')}")
    say(until(lambda: any(x["id"] == new and x["state"] == "ok" for x in look()["apps"]), 120), "the new app is on the dashboard and runs")
    after = {c: up(c) for c in before}
    say(after == before, f"the other apps ran on: {[c for c in before if after[c] != before[c]]}")
    sh("sudo", "systemctl", "stop", "homelab-setup")
    say("homelab-setup" not in rights() and http("GET", u + "/setup/api/info", headers=w)[0] == 404, "closed: the page and its rights are gone")

    # off stays off, also after a restart of Docker, and the backup still takes its things
    APPS.update({x["id"]: x for x in json.loads((Path.home() / "homelab/wizard/manifest.json").read_text())["apps"]})
    off = next((x for x in APPS if APPS[x]["backup"].get("postgres")), new)
    say(act("off", off).get("ok"), f"{off} switched off")
    sh("sudo", "systemctl", "restart", "docker")
    time.sleep(45)
    until(lambda: all(x["state"] in ("ok", "off") for x in look()["apps"]), 300, 5)
    states = {x["id"]: x["state"] for x in look()["apps"]}
    say(states[off] == "off" and set(states.values()) <= {"ok", "off"}, f"after a restart of Docker it's still off, and the rest runs: {states}")
    if APPS[off]["backup"].get("postgres") and "backup" in APPS:
        backup()
        say(not up(APPS[off]["backup"]["postgres"][0]["container"]).startswith("true"), "its database went back to sleep after the backup")
    say(act("on", off).get("ok") and until(lambda: {x["id"]: x["state"] for x in look()["apps"]}[off] == "ok", 300, 5), f"{off} back on")

    # an AI model, and the news with it
    m = look()["models"]
    say(m["up"], f"AI models: {[x['name'] for x in m['have']]}, best fit: {m['auto'] or 'none'}. {m['why']}")
    r = act("model-look", "deepseek-v3.1:671b")
    k = look()["models"]["looked"]
    say(k["fit"] == "no" and act("model-get", "deepseek-v3.1:671b").get("ok") is False, f"a model that's far too big: {k['says']}")
    if not m["have"]:
        say(act("model-get", "qwen3:0.6b").get("ok"), "a tiny one is coming in")
        say(until(lambda: look()["models"]["have"], 900, 3), "it's there")
    say(act("news-now").get("ok"), "making the news")
    until(lambda: not look()["news"]["now"], 1500, 5)
    n = look()["news"]["last"] or {}
    say(n.get("took") and not n.get("bad"), f"the news: {n}")
    text = http("GET", u + "/api/news", headers=ck)[1]["text"]
    say(text.count("](https://") >= 3, "with links to the articles:\n" + text[:1500])

    # the computer's own programs
    s = next(x for x in look()["programs"]["items"] if x["id"] == "system")
    if s["count"]:
        say(act("program", "system").get("ok"), f"updating the system, {s['count']} parts")
        r = until(lambda: (x := (look().get("programs") or {})) and not x["busy"] and (x.get("result") or {}).get("id") == "system" and x["result"], 1500, 10)
        say(bool(r) and r["ok"], f"the system: {r and r['text']}")


for part in sys.argv[2:] or ["apps", "watch", "backup", "drop"]:
    print(f"── {part}")
    try:
        globals()[part]()
    except Exception as e:
        say(False, f"{part} stopped: {type(e).__name__}: {e}")
print(f"\n{bad} problems" if bad else "\nEverything works.")
sys.exit(1 if bad else 0)
