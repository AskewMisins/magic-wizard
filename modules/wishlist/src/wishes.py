"""The wishlist: type a name to the Telegram bot, tap the right movie, show, song or album, and it's on the list. It gets nothing by itself.

Runs inside the server watch, with a bot of its own or together with the watch's. People the owner allowed come here and nowhere else: this file never
runs commands on the server and never shows anything about it. Movies and posters come from Jellyfin's own online lookup, music from MusicBrainz.
"""
from __future__ import annotations

import json
import re
import secrets
import threading
import time
import traceback
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from html import escape as esc
from pathlib import Path

HERE = Path(__file__).resolve().parent
FILE, SETTINGS = HERE / "wishes.json", HERE / "wishes-settings.json"
LOCK = threading.RLock()
W = None
S: dict = {}
KIND = {"m": ("Movie", "🎬"), "s": ("Series", "📺"), "t": ("Song", "🎵"), "a": ("Album", "💿")}
FILMS, MUSIC = ("m", "s"), ("t", "a")
MAILING = threading.Lock()
MOST = {"wishes": 40, "new_people": 10}                   # open wishes per person, strangers per day: nobody can flood the owner


def start(watch):
    global W, S
    W = watch
    S = {"people": {}, "wishes": [], "picks": {}, "mail": [], **W.load(FILE, {})}
    threading.Thread(target=keep_looking, daemon=True).start()


def cfg() -> dict:
    return W.load(SETTINGS, {})


def token() -> str:
    """The second bot from the wizard, when there is one. Which bot the wishlist really lives in can be changed on the dashboard: see bots.py."""
    return cfg().get("token", "")


def own() -> bool:
    """Does the wishlist have a bot for itself? Otherwise that bot also answers the owner about the server."""
    return not (W.bots.every().get(W.bots.wish()) or {"can": []})["can"]


def tg(method: str, **kw):
    return W.tg(method, bot=W.base(W.bots.token(W.bots.wish())), **kw)


COMMANDS = [{"command": "wishes", "description": "The wishlist"}, {"command": "ready", "description": "What arrived lately"}]
PEOPLE = {"command": "people", "description": "Who may use the wishlist"}


def save():
    with LOCK:
        tmp = FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(S, indent=1, ensure_ascii=False))
        tmp.chmod(0o600)
        tmp.replace(FILE)


# ── Jellyfin ──
def jf(method: str, path: str, body=None):
    c = cfg()
    req = urllib.request.Request(c["jellyfin"] + path, data=json.dumps(body).encode() if body is not None else None, method=method,
                                 headers={"Authorization": f'MediaBrowser Token="{c["key"]}"', "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=40) as r:
        raw = r.read()
    return json.loads(raw) if raw else None


def norm(s: str) -> str:
    s = unicodedata.normalize("NFKD", re.sub("['’‘`´]", "", s or "")).encode("ascii", "ignore").decode().lower().replace("&", " and ")
    return " ".join(re.sub(r"[^a-z0-9]+", " ", s).split()) or (s or "").strip().lower()


def search(text: str) -> list[dict]:
    m = re.fullmatch(r"(.+?)[ (]+((?:19|20)\d\d)\)?", text)
    name, year = (m[1].strip(), int(m[2])) if m else (text, None)
    out = []
    for k in FILMS:
        kind = KIND[k][0]
        for r in (jf("POST", f"/Items/RemoteSearch/{kind}", {"SearchInfo": {"Name": name, **({"Year": year} if year else {})}}) or [])[:5]:
            if r.get("Name"):
                out.append({"kind": k, "title": r["Name"][:150], "year": r.get("ProductionYear"), "tmdb": str((r.get("ProviderIds") or {}).get("Tmdb") or ""),
                            "picture": r.get("ImageUrl") or "", "about": (r.get("Overview") or "")[:500]})
    want = norm(name)
    out.sort(key=lambda r: (norm(r["title"]) != want, bool(year) and r["year"] != year))
    return out[:8]


# ── music: MusicBrainz, a free and open list ──
def mb(what: str, query: str) -> dict:
    """It's often too busy to answer, sometimes many times in a row. So it gets a minute."""
    url = f"https://musicbrainz.org/ws/2/{what}?" + urllib.parse.urlencode({"query": query, "limit": 100, "fmt": "json"})
    end = time.monotonic() + 60
    while True:
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "homelab-wizard-wishlist/1.0"}), timeout=20) as r:
                return json.loads(r.read())
        except urllib.error.HTTPError as e:
            if e.code != 503 or time.monotonic() > end:
                raise
        finally:
            time.sleep(1.2)                               # it asks for no more than one question a second


def bare(title: str) -> str:
    """Without "(Remastered 2011)", "[Deluxe Edition]" or "feat. somebody": a disc and the online list rarely agree about those."""
    extra = r"remaster|deluxe|edition|bonus|explicit|mono\b|stereo|feat\b|ft\b|featuring"
    b = re.sub(rf"\s*[(\[][^)\]]*(?:{extra})[^)\]]*[)\]]|\s+(?:feat|ft)\.? .*$|\s+[-–]\s+[^-–]*remaster.*$", "", title or "", flags=re.I).strip()
    return norm(b or title)


def music(text: str) -> list[dict]:
    """Every word has to be in the title or the artist's name. What's on most discs comes first: that's the one people mean."""
    words = [w for w in re.sub(r'["\\]', " ", text.lower()).split() if re.search(r"\w", w)][:10]
    if not words:
        return []
    out, busy = [], []
    for kind, what, field, only, most in (("t", "recording", "recording", "status:official AND NOT video:true", 5), ("a", "release-group", "releasegroup", "(primarytype:album OR primarytype:ep)", 4)):
        try:
            d = mb(what, " AND ".join(f'({field}:"{w}" OR artist:"{w}")' for w in words) + " AND " + only)
        except (OSError, ValueError) as e:                # songs without albums is better than nothing
            busy.append(e)
            continue
        seen: dict = {}
        for r in d.get("recordings" if kind == "t" else "release-groups") or []:
            artists = [a["name"] for a in r.get("artist-credit") or [] if a.get("name")]
            if not r.get("title") or not artists:
                continue
            discs, year = r.get("releases") or [], (r.get("first-release-date") or "")[:4]
            e = seen.setdefault((bare(r["title"]), norm(artists[0])), {"kind": kind, "title": r["title"][:150], "year": None, "tmdb": "", "artists": artists[:6], "picture": "", "about": "", "n": 0, "best": -1})
            e["n"] += r.get("count", 0) if kind == "a" else len(discs)
            if year.isdigit() and (not e["year"] or int(year) < e["year"]):
                e["year"] = int(year)
            if len(discs) > e["best"]:
                e["best"], group = len(discs), r.get("id") if kind == "a" else next((x["release-group"]["id"] for x in discs if x.get("release-group", {}).get("id")), "")
                e["picture"] = f"https://coverartarchive.org/release-group/{group}/front-500" if group else ""
        for e in sorted(seen.values(), key=lambda e: -e["n"])[:most]:
            out.append({k: v for k, v in e.items() if k not in ("n", "best")})
    if busy and not out:                                  # then it isn't true that there's no such music
        raise busy[0]
    return out


def in_music(w: dict) -> bool:
    words = re.findall(r"\w+", w["title"])
    word = max([x for x in words if x.isascii()] or words or [""], key=len)
    r = jf("GET", "/Items?" + urllib.parse.urlencode({"Recursive": "true", "IncludeItemTypes": "Audio" if w["kind"] == "t" else "MusicAlbum", "searchTerm": word, "Limit": 2000,
                                                       "EnableImages": "false", "EnableUserData": "false"})) or {}
    return any(same(w, {"kind": w["kind"], "title": i.get("Name", ""), "artists": [*(i.get("Artists") or []), i.get("AlbumArtist") or "", *[a.get("Name") or "" for a in i.get("AlbumArtists") or []]]})
               for i in r.get("Items", []))


def there(w: dict, films: list[dict]) -> bool:
    return in_music(w) if w["kind"] in MUSIC else any(same(w, h) for h in films)


def library() -> list[dict]:
    r = jf("GET", "/Items?Recursive=true&IncludeItemTypes=Movie,Series&Fields=ProviderIds&EnableImages=false&EnableUserData=false") or {}
    return [{"kind": "s" if i.get("Type") == "Series" else "m", "title": i.get("Name", ""), "year": i.get("ProductionYear"), "tmdb": str((i.get("ProviderIds") or {}).get("Tmdb") or "")} for i in r.get("Items", [])]


def same(a: dict, b: dict) -> bool:
    if a["kind"] != b["kind"]:
        return False
    if a["kind"] in MUSIC:
        return bare(a["title"]) == bare(b["title"]) and bool({norm(x) for x in a["artists"] if x} & {norm(x) for x in b["artists"] if x})
    if a["tmdb"] and b["tmdb"]:
        return a["tmdb"] == b["tmdb"]
    return norm(a["title"]) == norm(b["title"]) and (not a["year"] or not b["year"] or abs(a["year"] - b["year"]) <= 1)


def keep_looking():
    while True:
        time.sleep(120)
        try:
            arrived()
        except (OSError, ValueError, KeyError):
            pass                                          # Jellyfin is off or starting; next time
        except Exception:
            traceback.print_exc()


FOLDERS = {"/media/Movies": "movies", "/media/Shows": "shows", "/media/Anime": "anime", "/media/Music": "music"}      # as Jellyfin sees them, and what they are here
ASKED: dict[str, int] = {}


def wake():
    """Jellyfin doesn't watch a library that is still empty, so the very first disc in it would only show after the next full scan, hours later."""
    mine = W.manifest().get("folders", {})
    for lib in jf("GET", "/Library/VirtualFolders") or []:
        for x in lib.get("Locations") or []:
            here = mine.get(FOLDERS.get(x, ""), {}).get("path")
            if not here or (jf("GET", f"/Items?ParentId={lib.get('ItemId')}&Recursive=true&Limit=1") or {}).get("TotalRecordCount"):
                continue
            n = sum(p.is_file() for p in Path(here).rglob("*"))
            if n and ASKED.get(x) != n:                   # again only when there are more files, not every two minutes
                ASKED[x] = n
                return jf("POST", "/Library/Refresh")


def arrived():
    """Tells everybody whose wish is in Jellyfin now, and the owner."""
    with LOCK:
        todo = [w for w in S["wishes"] if not w.get("done")]
    if todo:
        wake()
    films = library() if any(w["kind"] in FILMS for w in todo) else []
    for w in todo:
        if there(w, films):
            handled(w, f"🍿 <b>{name(w)}</b> is in Jellyfin now. Enjoy!{link()}", "is in Jellyfin now")
    deliver()


def link() -> str:
    a = cfg().get("address", "")
    return "" if not a or "localhost" in a else "\n" + esc(a)


def handled(w: dict, text: str, what: str, by: int = 0) -> bool:
    """It's there: off the list, and everybody who wanted it hears it. `by` pressed the button, so they know."""
    with LOCK:
        if w.get("done") or w not in S["wishes"]:
            return False
        w["done"] = time.time()
        w.pop("state", None)
        old = sorted((x for x in S["wishes"] if x.get("done")), key=lambda x: -x["done"])[40:]
        S["wishes"] = [x for x in S["wishes"] if x not in old]
        for who in w["by"]:
            if who != by:
                post(who, text, w.get("picture", ""))
        if W.OWNER not in w["by"] and W.OWNER != by:
            post(W.OWNER, f"✅ <b>{name(w)}</b> {what}. I've told {esc(wanted(w))}.")
    save()
    return True


def post(who: int, text: str, picture: str = ""):
    """Goes out with deliver(), and waits when Telegram can't be reached."""
    with LOCK:
        S["mail"].append({"to": who, "text": text, "picture": picture})


def deliver():
    with MAILING:
        for x in list(S["mail"]):
            if may(x["to"]) and not say(x["to"], x["text"], picture=x["picture"]):
                continue
            with LOCK:
                S["mail"].remove(x)
            save()


# ── people ──
def owner(who: int) -> bool:
    return who == W.OWNER


def may(who: int) -> bool:
    return owner(who) or S["people"].get(str(who), {}).get("ok") is True


# What the owner can switch per person on the dashboard. Without a choice there: everything, and "all" as chosen in the wizard.
RIGHTS = [["films", "🎬 Wish for movies and shows"], ["music", "🎵 Wish for songs and albums"], ["all", "👀 See everybody's wishes"]]


def can(who: int, what: str) -> bool:
    if owner(who):
        return True
    c = S["people"].get(str(who), {}).get("can")
    return may(who) and (what in c if isinstance(c, list) else what != "all" or bool(cfg().get("all", True)))


def wants(who: int, kind: str) -> bool:
    return can(who, "music" if kind in MUSIC else "films")


def called(who: int) -> str:
    return W.CFG.get("owner_name") or "You" if owner(who) else S["people"].get(str(who), {}).get("name", "Somebody")


def boss() -> str:
    return W.CFG.get("owner_name") or "The owner"


def wanted(w: dict) -> str:
    return ", ".join(called(b) for b in w["by"])


def name(w: dict) -> str:
    return esc((", ".join(w["artists"][:2]) + ": " if w.get("artists") else "") + w["title"]) + (f" ({w['year']})" if w.get("year") else "")


def say(who: int, text: str, buttons=None, picture: str = "") -> bool:
    kb = {"reply_markup": {"inline_keyboard": buttons}} if buttons else {}
    try:
        if picture.startswith("https://"):
            try:
                tg("sendPhoto", chat_id=who, photo=picture, caption=text[:1000], parse_mode="HTML", **kb)
                return True
            except urllib.error.HTTPError as e:
                if e.code != 400:                         # 400: Telegram couldn't fetch the picture; then without it
                    raise
        tg("sendMessage", chat_id=who, text=text[:4000], parse_mode="HTML", link_preview_options={"is_disabled": True}, **kb)
        return True
    except urllib.error.HTTPError as e:
        if e.code == 403 and owner(who) and W.bots.main() != W.bots.wish():        # a bot can't write first: until the owner opened it, the server bot brings the news
            W.tell(text + "\n\n<i>From your wishlist bot. Open that bot and press Start, then it can tell you itself.</i>")
        return e.code in (400, 403)                       # blocked the bot: trying again doesn't help
    except (OSError, ValueError, KeyError):
        return False


def stranger(m: dict):
    who, p = m["from"]["id"], S["people"].get(str(m["from"]["id"]))
    if p:                                                 # asked already, or refused: stay silent
        return
    if sum(time.time() - x["at"] < 86400 for x in S["people"].values()) >= MOST["new_people"]:
        return
    n = " ".join(x for x in (m["from"].get("first_name"), m["from"].get("last_name")) if x)[:60] or "Somebody"
    S["people"][str(who)] = {"name": n, "ok": None, "at": time.time()}
    save()
    say(who, "👋 Hi! I've asked the owner of this server whether you may use the wishlist. You get a message when they say yes.")
    say(W.OWNER, f"🙋 <b>{esc(n)}</b> would like to use your wishlist. They can only use the wishlist, nothing else. Do you know them?", [[{"text": "✅ Allow", "callback_data": f"w:yes:{who}"}, {"text": "No", "callback_data": f"w:no:{who}"}]])


# ── messages ──
def message(m: dict) -> bool:
    """-> was it for the wishlist? The owner's other commands go to the server watch, when they share a bot."""
    who, text = m["from"]["id"], (m.get("text") or "").strip()
    if (m.get("chat") or {}).get("type") != "private":
        return True
    if not may(who):
        stranger(m)
        return True
    t = text.lower()
    if t.startswith("/wishes"):
        show(who)
    elif t.startswith("/ready"):
        ready(who)
    elif t.startswith("/people") and owner(who):
        ps = sorted(S["people"].items(), key=lambda x: not x[1].get("ok"))[:50]
        say(who, "Who may use the wishlist? Tap to allow somebody, or to take somebody off." if ps else "Nobody but you uses the wishlist yet. Give somebody the name of this bot.",
            [[{"text": f"❌ Take off {p['name']}" if p.get("ok") else f"✅ Allow {p['name']}", "callback_data": f"w:{'no' if p.get('ok') else 'yes'}:{i}"}] for i, p in ps])
    elif text and not text.startswith("/"):
        if can(who, "films") or can(who, "music"):
            find(who, text[:120], not can(who, "films"))
        else:
            say(who, "You can look at the list with /wishes, but not add to it.")
    elif owner(who) and not own() and not t.startswith("/start"):
        return False
    else:
        say(who, "👋 Send me the name of a movie, show, song or album, and I'll look it up. /wishes shows the list, /ready what arrived lately." +
            ((" /people shows who may use it." if own() else " /help shows what else I can do.") if owner(who) else ""))
    return True


def find(who: int, text: str, songs: bool = False):
    try:
        res = music(text) if songs else search(text)
    except (OSError, ValueError, KeyError):
        if songs:
            return say(who, "The music list is too busy right now. Try again in a few minutes.")
        res = None
    pick = secrets.token_hex(4)
    with LOCK:
        S["picks"][pick] = {"text": text, "found": res or []}
        for old in list(S["picks"])[:-100]:
            del S["picks"][old]
    save()
    rows = [[{"text": f"{KIND[r['kind']][1]} " + (f"{r['artists'][0][:24]}: " if r.get("artists") else "") + r["title"][:50] + (f" ({r['year']})" if r["year"] else ""), "callback_data": f"w:see:{pick}:{n}"}]
            for n, r in enumerate(res or [])]
    if songs:
        return say(who, "Which one? If it isn't here, send the title together with the artist." if res else f"I can't find music called \"{esc(text)}\". Send the title together with the artist, that works best.", rows)
    if can(who, "music"):
        rows.append([{"text": "🎵 Look for music instead", "callback_data": f"w:music:{pick}"}])
    say(who, "Which one?" if res else "I can't look up movies and shows right now. Try again in a few minutes." if res is None
        else f"I can't find a movie or show called \"{esc(text)}\". Is it spelled right? The English name often works best.", rows)


def seen_by(who: int) -> list[dict]:
    return [w for w in S["wishes"] if can(who, "all") or who in w["by"]]


def line(who: int, w: dict) -> str:
    return f"{KIND[w['kind']][1]} {name(w)}" + (f" · {esc(wanted(w))}" if can(who, "all") else "")


def show(who: int):
    todo = sorted((w for w in seen_by(who) if not w.get("done")), key=lambda w: w.get("state") == "lost")
    if not todo:
        return say(who, "The wishlist is empty. Send me the name of a movie, show, song or album.")
    lines, lost = [], False
    for n, w in enumerate(todo, 1):
        if w.get("state") == "lost" and not lost:
            lost = True
            lines.append("\n<b>Not found yet</b>")
        else:
            lines.append("")
        lines[-1] = (lines[-1] + "\n" if lines[-1] else "") + f"{n}. {line(who, w)}" + (" · 🔎 being looked for" if w.get("state") == "busy" else "")
    for i in range(0, len(todo), 25):
        say(who, ("<b>Wishlist</b>, tap one to open it\n" if not i else "") + "\n".join(lines[i:i + 25]),
            [[{"text": f"{n}. {KIND[w['kind']][1]} {w['title'][:40]}", "callback_data": f"w:open:{w['id']}"}] for n, w in enumerate(todo[i:i + 25], i + 1)])


def ready(who: int):
    done = sorted((w for w in seen_by(who) if w.get("done")), key=lambda w: -w["done"])[:15]
    say(who, "<b>Arrived lately</b>\n" + "\n".join(f"{time.strftime('%d %b', time.localtime(w['done']))} {line(who, w)}" for w in done) if done else "Nothing has arrived yet.")


def button(q: dict):
    who, a = q["from"]["id"], (q.get("data") or "").split(":")
    note, songs = "", None
    if a[0] == "w" and len(a) >= 3:
        if a[1] in ("yes", "no") and owner(who):
            note = allow(a[2], a[1] == "yes")
        elif a[1] in ("see", "add") and len(a) == 4 and a[3].isdigit() and may(who):
            r = S["picks"].get(a[2], {}).get("found", [])[int(a[3]):][:1]
            note = "That's too long ago. Send me the name again." if not r else see(who, r[0], a) if a[1] == "see" else add(who, r[0])
        elif a[1] == "music" and can(who, "music"):
            songs = S["picks"].get(a[2], {}).get("text")
            note = "Looking for music. This can take a minute." if songs else "That's too long ago. Send me the name again."
        elif a[1] in ("open", "me", "off", *ANSWERS) and may(who):
            w = next((w for w in seen_by(who) if w["id"] == a[2] and not w.get("done")), None)
            if not w:
                note = "It isn't on the list any more."
            elif a[1] == "open":
                card(who, w)
            elif a[1] == "me":
                note = add(who, w)
            elif a[1] == "off":
                note = off(who, w)
            elif owner(who):
                note = answer(who, w, a[1])
    try:
        tg("answerCallbackQuery", callback_query_id=q["id"], **({"text": note[:190]} if note else {}))
    except (OSError, ValueError, KeyError):
        pass
    if songs:                                             # can take a while, and others are waiting too
        threading.Thread(target=find, args=(who, songs, True), daemon=True).start()


def allow(who: str, yes: bool) -> str:
    p = S["people"].get(who)
    if not p:
        return "I don't know them any more."
    if p.get("ok") is yes:
        return "Already done."
    p["ok"] = yes
    save()
    if yes:
        say(int(who), "🎉 You're in. Send me the name of a movie, show, song or album, and tap Add to wishlist. You hear from me when it's there." +
            (" Everybody on this list sees each other's wishes." if can(int(who), "all") else ""))
    return f"{p['name']} may use the wishlist." if yes else f"{p['name']} can't use the wishlist."


# ── the People page of the dashboard ──
def family() -> list[int]:
    return [int(i) for i, p in S["people"].items() if p.get("ok") is True]


def people() -> dict:
    with LOCK:
        ps = sorted(S["people"].items(), key=lambda x: x[1]["name"].lower())
    b = W.bots.every().get(W.bots.wish(), {})
    return {"what": "the wishlist", "bot": b.get("name", ""), "rights": RIGHTS,
            "people": [{"id": i, "name": p["name"], "on": p["ok"], "can": [k for k, _ in RIGHTS if can(int(i), k)] if p["ok"] else []} for i, p in ps if p.get("ok") is not None],
            "waiting": [{"id": i, "name": p["name"], "at": p.get("at", 0)} for i, p in ps if p.get("ok") is None]}


def person(who: str, data: dict) -> tuple[bool, str]:
    """One change from that page: {on}, {name}, {can} or {remove}."""
    p = S["people"].get(who)
    if not p:
        return False, "I don't know them any more."
    if isinstance(data.get("on"), bool):
        return True, allow(who, data["on"])
    if data.get("remove") is True:
        with LOCK:
            S["people"].pop(who, None)
            for w in S["wishes"]:
                w["by"] = [b for b in w["by"] if b != int(who)]
            S["wishes"] = [w for w in S["wishes"] if w["by"]]
            S["mail"] = [x for x in S["mail"] if x["to"] != int(who)]
        save()
        return True, f"{p['name']} is removed, with their wishes. If they write to the bot again, you're asked again."
    if "name" in data:
        n = " ".join(re.sub(r"[<>\x00-\x1f]+", " ", str(data["name"])).split())[:40]
        if not n:
            return False, "Give them a name."
        p["name"] = n
    elif isinstance(data.get("can"), list) and p.get("ok"):
        p["can"] = [k for k, _ in RIGHTS if k in data["can"]]
    else:
        return False, "I don't know that one."
    save()
    return True, "Saved."


def see(who: int, r: dict, a: list[str]) -> str:
    text = f"{KIND[r['kind']][1]} <b>{name(r)}</b>\n\n{esc(r['about'])}".strip()
    try:
        if there(r, library() if r["kind"] in FILMS else []):
            say(who, text[:900] + "\n\n✅ It's in Jellyfin already.", picture=r["picture"])
            return ""
    except (OSError, ValueError, KeyError):
        pass
    say(who, text[:990], [[{"text": "➕ Add to wishlist", "callback_data": f"w:add:{a[2]}:{a[3]}"}]], r["picture"])
    return ""


def add(who: int, r: dict) -> str:
    if not wants(who, r["kind"]):
        return "You can look at the list, but not add this to it."
    with LOCK:
        w = next((w for w in S["wishes"] if not w.get("done") and same(w, r)), None)
        if w and who in w["by"]:
            return "It's on your list already." + (f" {boss()} couldn't find it so far." if w.get("state") == "lost" else "")
        if not owner(who) and sum(who in x["by"] and not x.get("done") for x in S["wishes"]) >= MOST["wishes"]:
            return f"You have {MOST['wishes']} open wishes. Take one off first, with /wishes."
        if w:
            w["by"].append(who)
        else:
            w = {"id": secrets.token_hex(4), **{k: r.get(k) for k in ("kind", "title", "year", "tmdb", "artists", "picture")}, "by": [who], "at": time.time()}
            S["wishes"].append(w)
    save()
    say(who, f"✅ <b>{name(w)}</b> is on the wishlist. " + (f"{esc(boss())} couldn't find it so far, but you hear from me when it's there." if w.get("state") == "lost" else "You hear from me when it's in Jellyfin."))
    if not owner(who):
        card(W.OWNER, w, f"💫 <b>{esc(called(who))}</b> would like this:\n")
    return "Added"


# What the owner can answer to a wish: the button, what whoever wished hears, and what the owner sees for a moment
ANSWERS = {
    "busy": ("🔎 I'm looking for it", "🔎 {boss} is looking for <b>{name}</b> for you.", "Marked."),
    "here": ("✅ It's on the server", "🍿 <b>{name}</b> is on the server now. Enjoy!{link}", "Off the list."),
    "lost": ("🤷 Couldn't find it", "🤷 {boss} couldn't find <b>{name}</b> this time. It stays on the list, under Not found yet.", "Moved to Not found yet."),
    "back": ("↩️ Back on the list", "", "It's back on the list."),
}


def card(who: int, w: dict, before: str = ""):
    state = w.get("state")
    text = before + line(who, w) + {"busy": "\n🔎 Being looked for.", "lost": "\n🤷 Not found yet."}.get(state, "")
    if owner(who):
        rows = [[{"text": ANSWERS[k][0], "callback_data": f"w:{k}:{w['id']}"}] for k in ANSWERS if k != state and (k != "back" or state)]
        rows.append([{"text": "🗑 Take it off the list", "callback_data": f"w:off:{w['id']}"}])
    elif who in w["by"]:
        rows = [[{"text": "🗑 Take my wish off", "callback_data": f"w:off:{w['id']}"}]]
    else:
        rows = [[{"text": "➕ I'd like that too", "callback_data": f"w:me:{w['id']}"}]] if wants(who, w["kind"]) else []
    say(who, text, rows, w.get("picture") or "")


def answer(who: int, w: dict, what: str) -> str:
    text = ANSWERS[what][1].format(boss=esc(boss()), name=name(w), link=link())
    others = ", ".join(called(b) for b in w["by"] if b != who)
    if what == "here":
        if not handled(w, text, "", who):
            return "It isn't on the list any more."
    else:
        with LOCK:
            if w.get("state") == what:
                return "Already done."
            w["state"] = "" if what == "back" else what
            if text:
                for b in w["by"]:
                    if b != who:
                        post(b, text)
        save()
    deliver()
    return ANSWERS[what][2] + (f" I've told {others}." if others and text else "")


def off(who: int, w: dict) -> str:
    with LOCK:
        if w not in S["wishes"] or not (owner(who) or who in w["by"]):
            return "It isn't on the list any more."
        if owner(who):
            S["wishes"].remove(w)
            for b in w["by"]:
                if b != who:
                    post(b, f"🗑 {esc(boss())} took <b>{name(w)}</b> off the wishlist.")
        else:
            w["by"].remove(who)
            if not w["by"]:
                S["wishes"].remove(w)
    save()
    deliver()
    return f"{w['title']} is off the list."
