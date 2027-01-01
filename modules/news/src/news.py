"""The morning news: reads the headlines of the stations you picked, and the AI on this computer sums them up. Nothing about you leaves the house:
the stations only see that somebody reads their public list of headlines, like any news app.

Runs inside the server watch. What it reads is in news.json and is changed on the dashboard:
  topic = {id, title, on, lang ("" = the usual one), kind (only for add-ons), feeds [{url, name}], words [...], skip [...]}
Words: a part of a word counts ("tax" finds "taxes"), three letters or less only as a whole word, "in quotes" = exactly that word, * = anything.
No words = everything of those stations.
"""
from __future__ import annotations

import html
import ipaddress
import json
import re
import socket
import threading
import time
import traceback
import urllib.error
import urllib.parse
import urllib.request
import uuid
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path

import models
import voice

try:
    import news_more as more                       # an add-on's own stations, topics and wording
except ModuleNotFoundError:
    more = None

W = None
HERE = Path(__file__).resolve().parent
FILE, REPORTS, SOUND, SAMPLE = HERE / "news.json", HERE / "news", HERE / "news/voice.ogg", HERE / "news/sample.ogg"
LOCK, BUSY = threading.RLock(), threading.Lock()
MAX_TOPICS, MAX_FEEDS, MAX_WORDS, MAX_BYTES = 8, 12, 80, 5_000_000
PER_TOPIC, MAX_AGE = 12, 30                        # headlines the AI gets per topic, and how old they may be, in hours
UA = {"User-Agent": "Mozilla/5.0 (morning news; personal use)"}
LANGS = ["English", "Danish", "Dutch", "Finnish", "French", "German", "Italian", "Norwegian", "Polish", "Portuguese", "Spanish", "Swedish"]
NOW: dict = {}                                     # while a report is being made: what it's doing
FOUND: dict = {}                                   # the station that was looked up last

# all checked on 25 Dec 2026
STATIONS = [["BBC World", "https://feeds.bbci.co.uk/news/world/rss.xml"], ["BBC Business", "https://feeds.bbci.co.uk/news/business/rss.xml"], ["BBC Technology", "https://feeds.bbci.co.uk/news/technology/rss.xml"],
            ["BBC Science", "https://feeds.bbci.co.uk/news/science_and_environment/rss.xml"], ["BBC Health", "https://feeds.bbci.co.uk/news/health/rss.xml"],
            ["BBC Entertainment", "https://feeds.bbci.co.uk/news/entertainment_and_arts/rss.xml"], ["BBC Sport", "https://feeds.bbci.co.uk/sport/rss.xml"],
            ["The Guardian", "https://www.theguardian.com/world/rss"], ["Guardian Business", "https://www.theguardian.com/business/rss"], ["Guardian Science", "https://www.theguardian.com/science/rss"],
            ["Guardian Sport", "https://www.theguardian.com/sport/rss"], ["Guardian Lifestyle", "https://www.theguardian.com/lifeandstyle/rss"], ["NPR", "https://feeds.npr.org/1001/rss.xml"],
            ["NPR Business", "https://feeds.npr.org/1006/rss.xml"], ["NPR Health", "https://feeds.npr.org/1128/rss.xml"], ["Al Jazeera", "https://www.aljazeera.com/xml/rss/all.xml"], ["DW", "https://rss.dw.com/rdf/rss-en-all"],
            ["France 24", "https://www.france24.com/en/rss"], ["Euronews", "https://www.euronews.com/rss"], ["CBC World", "https://www.cbc.ca/webfeed/rss/rss-world"], ["ABC Australia", "https://www.abc.net.au/news/feed/51120/rss.xml"],
            ["Ars Technica", "https://feeds.arstechnica.com/arstechnica/index"], ["The Verge", "https://www.theverge.com/rss/index.xml"], ["TechCrunch", "https://techcrunch.com/feed/"], ["Wired", "https://www.wired.com/feed/rss"],
            ["Hacker News", "https://news.ycombinator.com/rss"], ["Hackaday", "https://hackaday.com/feed/"], ["NASA", "https://www.nasa.gov/feed/"], ["Phys.org", "https://phys.org/rss-feed/"],
            ["ScienceDaily", "https://www.sciencedaily.com/rss/top/science.xml"], ["Quanta", "https://api.quantamagazine.org/feed/"], ["PC Gamer", "https://www.pcgamer.com/rss/"], ["Eurogamer", "https://www.eurogamer.net/feed"],
            ["GamingOnLinux", "https://www.gamingonlinux.com/article_rss.php"], ["ESPN", "https://www.espn.com/espn/rss/news"], ["Motor1", "https://www.motor1.com/rss/news/all/"], ["Electrek", "https://electrek.co/feed/"],
            ["Tagesschau (German)", "https://www.tagesschau.de/index~rss2.xml"], ["Der Spiegel (German)", "https://www.spiegel.de/schlagzeilen/index.rss"], ["Le Monde (French)", "https://www.lemonde.fr/rss/une.xml"],
            ["El País (Spanish)", "https://feeds.elpais.com/mrss-s/pages/ep/site/elpais.com/portada"], ["NOS (Dutch)", "https://feeds.nos.nl/nosnieuwsalgemeen"], ["SVT (Swedish)", "https://www.svt.se/rss.xml"],
            ["DR (Danish)", "https://www.dr.dk/nyheder/service/feeds/senestenyt"], ["Yle (Finnish)", "https://feeds.yle.fi/uutiset/v1/majorHeadlines/YLE_UUTISET.rss"], ["ANSA (Italian)", "https://www.ansa.it/sito/ansait_rss.xml"],
            ["Público (Portuguese)", "https://feeds.feedburner.com/PublicoRSS"]]


def stations() -> list:
    return more.STATIONS if more else STATIONS


def _t(tid: str, title: str, on: bool, *names: str) -> dict:
    return {"id": tid, "title": title, "on": on, "lang": "", "kind": "", "feeds": [{"name": n, "url": u} for n, u in STATIONS if n in names], "words": [], "skip": []}


READY = [_t("world", "🌍 World", True, "BBC World", "The Guardian", "NPR", "Al Jazeera"), _t("tech", "💻 Technology", True, "BBC Technology", "Ars Technica", "The Verge", "TechCrunch"),
         _t("science", "🔬 Science", True, "BBC Science", "Guardian Science", "Phys.org"), _t("business", "💰 Business", False, "BBC Business", "Guardian Business", "NPR Business"),
         _t("health", "🩺 Health", False, "BBC Health", "NPR Health"), _t("sport", "⚽ Sport", False, "BBC Sport", "Guardian Sport", "ESPN"), _t("games", "🎮 Games", False, "PC Gamer", "Eurogamer", "GamingOnLinux")]

PROMPT = """You are a neutral news summariser. Below are today's headlines (with short descriptions) about: {topic}.
Write a short briefing in {lang}: 3 to 5 bullet points, each one sentence, most important first.
Rules: only use facts from the headlines below; no opinions, no predictions, no "this shows that"; do not take sides.
{extra}First group the headlines by story. Write ONE bullet per story: when several headlines are clearly about the same event or the same people, combine the key facts into that one bullet and cite all their numbers. Only combine when it is clearly the same story. Never write bullets about what is missing or not reported.
Start each bullet with "• ". End each bullet with the number(s) of the headline(s) it is based on, in square brackets, like [3] or [2][5].
No title, no intro, no closing line.

Headlines:
{items}"""
FILLER = r"no headlines|no information|nothing (important|new)|not reported" + (f"|{more.FILLER}" if more else "")


# ── the settings ────────────────────────────────────────────────────────────
class Oops(Exception):
    """A sentence for the owner."""


def load() -> dict:
    d = W.load(FILE, {})
    d = d if isinstance(d, dict) else {}
    return {"on": True, "at": "07:00", "lang": "English", "model": "", "voice": False, "speak": "English", "who": "af_heart", "topics": json.loads(json.dumps(more.READY if more else READY)), **d}


def save(d: dict):
    tmp = FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(d, ensure_ascii=False, indent=1))
    tmp.chmod(0o600)
    tmp.replace(FILE)


def _words(x) -> list[str]:
    out = []
    for w in re.split(r"[,\n;]", x) if isinstance(x, str) else x or []:
        w = re.sub(r"\s+", " ", str(w)).strip()[:60]
        if w.strip('"* ') and w.lower() not in [o.lower() for o in out]:
            out.append(w)
    return out[:MAX_WORDS]


def topic(t: dict) -> dict:
    """What the page sent, made safe."""
    title = re.sub(r"[\s<>]+", " ", str(t.get("title") or "")).strip()[:50]
    if not title:
        raise Oops("Give the topic a name.")
    feeds = {}
    for f in t.get("feeds") or []:
        url = str(f.get("url") or "").strip()
        if not re.fullmatch(r"https?://[^\s\"<>]{1,400}", url):
            raise Oops("That web address isn't right.")
        feeds.setdefault(url, re.sub(r"[\s<>\[\]]+", " ", str(f.get("name") or host(url))).strip()[:40] or host(url))
    if not feeds:
        raise Oops("Pick at least one station.")
    if len(feeds) > MAX_FEEDS:
        raise Oops(f"At most {MAX_FEEDS} stations in one topic.")
    tid = str(t.get("id") or "")
    return {"id": tid if re.fullmatch(r"[a-z0-9]{1,16}", tid) else "t" + uuid.uuid4().hex[:7], "title": title, "on": bool(t.get("on", True)), "lang": t.get("lang") if t.get("lang") in LANGS else "",
            "kind": t.get("kind") if more and t.get("kind") in more.KINDS else "", "feeds": [{"url": u, "name": n} for u, n in feeds.items()], "words": _words(t.get("words")), "skip": _words(t.get("skip"))}


def pattern(words: list[str]) -> str | None:
    """The words as one search. Everything is taken literally, except * and quotes."""
    out = []
    for w in words:
        exact = len(w) > 2 and w[0] == w[-1] == '"'
        w = w.strip('" ')
        body = r"\w*".join(re.escape(x) for x in w.split("*"))
        out.append(rf"(?<!\w){body}(?!\w)" if "*" in w or exact else rf"(?<!\w){body}s?(?![^\W\d_])" if len(w) <= 3 else body)
    return "|".join(out) or None


# ── reading a station ───────────────────────────────────────────────────────
def host(url: str) -> str:
    return re.sub(r"^(www|feeds|rss)\.", "", urllib.parse.urlparse(url).hostname or "link")


def _public(url: str):
    """Only the open internet: never this server or the home network."""
    u = urllib.parse.urlparse(url)
    if u.scheme not in ("http", "https") or not u.hostname or u.username:
        raise ValueError("that isn't a web address")
    for a in {x[4][0] for x in socket.getaddrinfo(u.hostname, u.port or 443, type=socket.SOCK_STREAM)}:
        if not ipaddress.ip_address(a.split("%")[0]).is_global:
            raise ValueError("that address is inside the home network")


class _Redirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        _public(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


_open = urllib.request.build_opener(_Redirects)


def fetch(url: str, timeout: int = 20) -> tuple[str, str]:
    _public(url)
    with _open.open(urllib.request.Request(url, headers=UA), timeout=timeout) as r:
        raw = r.read(MAX_BYTES)
        m = re.search(rb'encoding=["\']([\w-]+)', raw[:200])
        try:
            return raw.decode(r.headers.get_content_charset() or (m[1].decode() if m else "utf-8"), "replace"), r.geturl()
        except LookupError:
            return raw.decode("utf-8", "replace"), r.geturl()


def strip(s: str) -> str:
    s = re.sub(r"<!\[CDATA\[(.*?)\]\]>", r"\1", s or "", flags=re.S)
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", s))).strip()


def items(xml: str) -> list[tuple]:
    """(when, title, description, link)"""
    out = []
    for b in re.findall(r"<item[\s>].*?</item>|<entry[\s>].*?</entry>", xml, flags=re.S):
        get = lambda tag: (re.search(rf"<{tag}(?:\s[^>]*)?>(.*?)</{tag}>", b, flags=re.S) or [None, ""])[1]       # noqa: E731, B023
        title, when = strip(get("title")), (get("pubDate") or get("published") or get("updated") or get("dc:date")).strip()
        try:
            dt = parsedate_to_datetime(when) if "," in when else datetime.fromisoformat(when.replace("Z", "+00:00"))
        except (ValueError, TypeError):
            dt = None
        link = strip(get("link")) or html.unescape((re.search(r'<link[^>]*href="([^"]+)"', b) or [None, ""])[1])
        if title:
            out.append((dt if dt and dt.tzinfo else None, title, strip(get("description") or get("summary"))[:240], link if re.match(r"https?://", link) else ""))
    return out


def find(address: str) -> tuple[bool, str]:
    """You paste the address of a news site; this finds the list of headlines behind it."""
    url = address.strip()[:400]
    url = url if re.match(r"https?://", url, re.I) else "https://" + url
    end, tried = time.time() + 40, set()
    text, final, why = "", url, "This site doesn't offer a list of headlines I can read. Try another one."
    FOUND.clear()
    try:
        text, final = fetch(url, 15)
    except ValueError as e:
        return False, f"I can't use that: {e}."
    except socket.gaierror:
        return False, "That website doesn't exist. Check the spelling."
    except OSError as e:
        why = f"The site doesn't let me in ({str(e)[:60]})."
    todo = [final] if items(text) else []
    for tag in re.findall(r"<link\b[^>]*>", text, flags=re.I):
        if re.search(r"application/(rss|atom)\+xml", tag, re.I) and (m := re.search(r"href=[\"']?([^\"'\s>]+)", tag, re.I)):
            todo.append(urllib.parse.urljoin(final, html.unescape(m[1])))
    todo.sort(key=lambda u: "comment" in u.lower())
    here, base = final.split("?")[0].rstrip("/"), urllib.parse.urljoin(final, "/")
    for u in [*todo, here + "/rss", here + "/feed/", *[base + p for p in ("rss", "feed/", "rss.xml", "feed.xml", "atom.xml", "index.xml")]]:
        if u in tried or time.time() > end:
            continue
        tried.add(u)
        try:
            t, _ = fetch(u, 8)
        except (OSError, ValueError):
            continue
        if got := items(t):
            head = re.split(r"<item[\s>]|<entry[\s>]", t)[0]
            name = next((n for n, x in stations() if x == u), "") or strip((re.search(r"<title[^>]*>(.*?)</title>", head, re.S) or [None, ""])[1])[:40] or host(u)
            FOUND.update(url=u, name=name, headlines=[x[1] for x in got[:4]])
            return True, "Saved."
    return False, why


# ── making the report ───────────────────────────────────────────────────────
def gather(t: dict) -> list[tuple]:
    old, seen, out = datetime.now(timezone.utc) - timedelta(hours=MAX_AGE), set(), []
    want, skip = pattern(t["words"]), pattern(t["skip"])
    lists = []
    for f in t["feeds"]:
        try:
            lists.append(items(fetch(f["url"])[0]))
        except (OSError, ValueError) as e:
            print("news: no answer from", f["name"], type(e).__name__, flush=True)
    for got in lists:
        for dt, title, desc, link in got:
            text = f"{title} {desc}"
            if (dt and dt < old) or title.lower()[:60] in seen or (want and not re.search(want, text, re.I)) or (skip and re.search(skip, text, re.I)):
                continue
            seen.add(title.lower()[:60])
            out.append((dt or old, title, desc, link))
    if len(lists) > 1 and not want:                    # a station that writes a hundred a day mustn't push the others away
        rows, seen = [sorted((x for x in out if x[1] in {y[1] for y in got}), key=lambda x: x[0], reverse=True) for got in lists], []
        for n in range(PER_TOPIC):
            seen += [r[n] for r in rows if len(r) > n and r[n] not in seen]
        return seen[:PER_TOPIC]
    return sorted(out, key=lambda x: x[0], reverse=True)[:PER_TOPIC]


def ask_ai(model: str, prompt: str, most: int) -> str:
    """Text in, text out. The AI has no tools and no rights."""
    thinks = next((x["thinks"] for x in models.have() or [] if x["name"] == model), False)
    body = {"model": model, "stream": False, "keep_alive": "2m", "prompt": prompt, "options": {"temperature": .2, "num_predict": 2000 + most if thinks else most}}
    if thinks and not model.startswith("gpt-oss"):
        body["think"] = False                          # a summary doesn't get better from it, only slower
    with models.ask("/api/generate", body, wait=1800) as r:
        text = json.loads(r.read())["response"]
    return re.sub(r"<think>.*?</think>", "", text, flags=re.S)


def summarise(t: dict, got: list, model: str, lang: str) -> str:
    name = re.sub(r"^\W+", "", t["title"])
    lines = "\n".join(f"[{i}] {title}" + (f" — {d}" if d else "") for i, (_, title, d, _l) in enumerate(got, 1))
    own = more.prompt(t["kind"], name, lang, lines) if more else ""
    text = ask_ai(model, own or PROMPT.format(topic=name, lang=lang, extra="", items=lines), 500)
    out = []
    for x in text.splitlines():
        if not re.match(r"\s*(?:[•*-]|\d+[.)]|\[\d+\])\s*\S", x):
            continue
        x = re.sub(r"^(?:\s*(?:[•*–-]|\d+[.)](?=\s)))+\s*", "", x).strip()
        x = re.sub(r"^((?:\[\d+\][\s,]*)+)(.+)$", lambda m: f"{m[2].strip()} {m[1].strip()}", x)        # a tiny model puts the number in front
        if len(re.findall(r"[^\W\d_]", re.sub(r"\[\d+\]", "", x))) >= 8 and "• " + x not in out:         # and sometimes makes empty lines
            out.append("• " + x)
    return "\n".join([x for x in out[:8] if not re.search(FILLER, x, re.I)])


def linked(text: str, got: list, form: str) -> str:
    """The AI's [3] becomes a link to the article, with the name of the station. form: how a link is written."""
    def one(m):
        names = {}
        for n in map(int, re.findall(r"\d+", m[0])):
            if 0 < n <= len(got) and got[n - 1][3]:
                url = (more.better(got[n - 1], lambda u: items(fetch(u)[0])) if more else "") or got[n - 1][3]
                names.setdefault((more.name(url) if more else "") or host(url), url)
        return " (" + ", ".join(form.format(name=n, url=html.escape(u, quote=True) if "<" in form else u) for n, u in names.items()) + ")" if names else ""
    return re.sub(r"[\s,;–—-]*(?:\[\d+(?:\s*,\s*\d+)*\][\s,]*)+(?=[.\s]|$)", one, html.escape(text, quote=False) if "<" in form else text)


def make() -> dict:
    """One report: {at, parts (for Telegram), text (for the page), model, took, bad, say (for the voice)}"""
    d, t0 = load(), time.time()
    model = d["model"] if d["model"] in [x["name"] for x in models.have(True) or []] else models.best()
    r = {"at": t0, "day": f"{datetime.now():%F}", "model": model, "parts": [], "text": "", "bad": "", "say": []}
    if not model:
        return {**r, "bad": "There's no AI model to make the news with. Download one under AI models." if models.have() is not None else "The local AI isn't running, so there's no news."}
    title = f"{datetime.now():%A %d %B}"
    plain: list = []
    parts, page, used = [f"📰 <b>The news</b>, {title}"], [f"# The news, {title}"], []
    for t in [x for x in d["topics"] if x["on"]]:
        NOW.update(text=f"Reading {t['title']}")
        got = gather(t)
        name = html.escape(t["title"], quote=False)
        if not got:
            parts.append(f"\n<b>{name}</b>\n• Nothing new.")
            page += [f"## {t['title']}", "Nothing new."]
            continue
        used += [f["name"] for f in t["feeds"] if f["name"] not in used]
        NOW.update(text=f"Summing up {t['title']}")
        try:
            text = summarise(t, got, model, t["lang"] or d["lang"])
        except (OSError, ValueError, KeyError) as e:
            print("news:", type(e).__name__, e, flush=True)
            text = ""
        if not text:                                   # then at least the headlines
            text = "\n".join(f"• {x[1]} [{i}]" for i, x in enumerate(got[:5], 1))
            plain.append(t["title"])
        r["say"].append({"title": t["title"], "lang": "" if t["title"] in plain else t["lang"] or d["lang"], "text": text})
        parts.append(f"\n<b>{name}</b>\n" + linked(text, got, '<a href="{url}">{name}</a>'))
        page += [f"## {t['title']}", linked(text, got, "[{name}]({url})").replace("• ", "- ")]
    took = round(time.time() - t0)
    foot = f"Summed up on your own server by {model} in {took} seconds. An AI can be wrong: the links go to the articles."
    if plain:
        foot += f" It made nothing of {', '.join(plain)}, so those are just the headlines." + (" A bigger model does better." if len(plain) > 1 else "")
    r.update(parts=[*parts, f"\n<i>{html.escape(foot)}</i>"], text="\n".join([*page, "", foot]), took=took)
    REPORTS.mkdir(exist_ok=True)
    REPORTS.chmod(0o700)
    (REPORTS / f"{r['day']}.md").write_text(r["text"])
    for old in sorted(REPORTS.glob("*.md"))[:-60]:
        old.unlink()
    return r


def chunks(parts: list[str]) -> list[str]:
    """In as few messages as fit, never cutting a link in half."""
    out = [""]
    for p in "\n".join(parts).split("\n"):
        if len(out[-1]) + len(p) > 3900:
            out.append("")
        out[-1] += ("\n" if out[-1] else "") + p[:3900]
    return [x for x in out if x.strip()]


def send(r: dict, bot: str = ""):
    for x in chunks(r["parts"] or ["📰 " + W.esc(r["bad"])]):
        W.tell(x, kind="news", bot=bot)


def send_voice(r: dict, bot: str = ""):
    """After the text, and never in its way: when this goes wrong the news has arrived already."""
    def go():
        for n in [bot] if bot else W.bots.which("news"):
            for wait in (0, 20, 90):
                time.sleep(wait)
                try:
                    W.upload("sendVoice", n, "voice", "news.ogg", "audio/ogg", SOUND.read_bytes(), duration=r["voice"]["secs"])
                    break
                except urllib.error.HTTPError as e:
                    if e.code not in (429, 500, 502, 503, 504):
                        r["voice"]["note"] = "Telegram didn't take the voice message. In Telegram, look at Settings, Privacy and security, Voice messages."
                        W.save()
                        break
                except (OSError, ValueError) as e:
                    print("voice: not sent yet,", type(e).__name__, flush=True)
    if W.OWNER and (r.get("voice") or {}).get("secs") and SOUND.is_file():
        threading.Thread(target=go, daemon=True).start()


def read_out(r: dict, say: list, bot: str = ""):
    """The text is ready, and may be sent while this is still busy. Whoever comes last sends the voice."""
    d = load()
    if not d["voice"] or r["bad"]:
        return
    NOW.update(text="Making the voice message")
    try:
        v = voice.make(say, d, SOUND, lambda prompt: ask_ai(r["model"], prompt, 900))
    except Exception:
        traceback.print_exc()
        v = {"secs": 0, "bad": "The voice didn't work this time, so this one is text only."}
    with LOCK:
        r["voice"] = v
        late = r["sent"]
        W.save()
    if late:
        send_voice(r, bot)


def run(send_it: bool = False, bot: str = "", day: str = "") -> bool:
    """In the background. The last report stays on the dashboard. day: the morning it's for; it's sent when it's time."""
    if not BUSY.acquire(blocking=False):
        return False
    NOW.update(text="Starting", since=time.time())

    def go():
        try:
            r = make()
            say = r.pop("say", [])
            r = W.STATE["news"] = {**r, "sent": bool(send_it), "for": day}
            W.save()
            if send_it:
                send(r, bot)
            read_out(r, say, bot)
        except Exception:
            traceback.print_exc()
            W.STATE["news"] = {"at": time.time(), "day": f"{datetime.now():%F}", "parts": [], "text": "", "bad": "Something went wrong while making the news. Details are in: journalctl -u homelab-watch", "sent": True}
        finally:
            NOW.clear()
            BUSY.release()
    threading.Thread(target=go, daemon=True).start()
    return True


def tick():
    """Every minute: it's made half an hour early, and sent on time. The computer was off? Up to three hours later still counts."""
    d = load()
    if not d["on"] or "ai" in W.STATE.get("off", {}) or not any(t["on"] for t in d["topics"]):
        return
    voice.tick(d)
    n = datetime.now()
    hh, mm = map(int, d["at"].split(":"))
    due = n.replace(hour=hh, minute=mm, second=0, microsecond=0)
    if n > due + timedelta(hours=3):                 # just before midnight it can be about tomorrow's
        due += timedelta(days=1)
    day, r = f"{due:%F}", W.STATE.get("news") or {}
    if r.get("for") == day:                          # also while the voice is still being made: the text doesn't wait for it
        if n >= due and not r.get("sent"):
            with LOCK:
                r["sent"] = True
                W.save()
            send(r)
            send_voice(r)
    elif not NOW and n >= due - timedelta(minutes=30):
        t = W.STATE.get("news_try") or {}
        tries = t.get("n", 0) if t.get("day") == day else 0
        if tries < 2:                                # once more when this program was restarted in the middle of it
            W.STATE["news_try"] = {"day": day, "n": tries + 1}
            run(day=day)


def answer(n: str):
    """/news in Telegram: the last report, or a new one when there's none of today."""
    r = W.STATE.get("news") or {}
    if r.get("day") == f"{datetime.now():%F}" and r.get("parts"):
        send(r, n)
        return send_voice(r, n)
    if run(True, n):
        return W.tell("📰 One moment, I'm reading the news. That takes a few minutes.", bot=n)
    W.tell("📰 It's being made right now.", bot=n)


# ── the dashboard ───────────────────────────────────────────────────────────
def public() -> dict:
    d, r = load(), W.STATE.get("news") or {}
    return {**d, "langs": LANGS, "stations": stations(), "now": NOW.get("text", ""), "found": dict(FOUND) or None, "ready": [t for t in (more.READY if more else READY) if t["id"] not in [x["id"] for x in d["topics"]]],
            "last": {k: r.get(k) for k in ("at", "bad", "model", "took", "voice")} if r else None, "voice": voice.public(d), "models": [x["name"] for x in models.have() or []], "best": models.best()}


def act(action: str, target: str, data) -> tuple[bool, str] | None:
    if not action.startswith("news-"):
        return None
    data = data if isinstance(data, dict) else {}
    try:
        if action == "news-now":
            if not [t for t in load()["topics"] if t["on"]]:
                raise Oops("Switch a topic on first.")
            return (True, "I'm reading the news. It takes a few minutes, and shows up here.") if run(bool(data.get("send"))) else (False, "It's being made right now.")
        if action == "news-find":
            return find(target)
        if action == "news-voice-remove":
            with LOCK:
                save({**load(), "voice": False})
            voice.remove()
            with LOCK:
                for f in (SOUND, SAMPLE):
                    f.unlink(missing_ok=True)
                (W.STATE.get("news") or {}).pop("voice", None)
                W.save()
            return True, "Removed."
        if action == "news-voice-try":
            if not voice.ready(load()):
                raise Oops("The voice isn't here yet.")
            return (True, "Listen.") if voice.sample(load(), SAMPLE) else (False, "The voice doesn't work right now. Details are in: journalctl -u homelab-watch")
        with LOCK:
            d = load()
            if action == "news-set":
                at, lang, model = data.get("at", d["at"]), data.get("lang", d["lang"]), data.get("model", d["model"])
                if not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", str(at)):
                    raise Oops("The time looks like 07:00.")
                d.update(at=at, lang=lang if lang in LANGS else d["lang"], model=str(model)[:200], on=bool(data.get("on", d["on"])))
            elif action == "news-voice":
                speak, who = data.get("speak", d["speak"]), data.get("who", d["who"])
                if speak not in voice.offered() or who not in voice.ENGLISH:
                    raise Oops("There's no voice for that.")
                d.update(voice=bool(data.get("on", d["voice"])), speak=speak, who=who)
                save(d)
                return voice.get(d) if d["voice"] else (True, "Saved.")
            elif action == "news-topic":
                new = topic({**next((t for t in d["topics"] if t["id"] == target), {"id": target}), **data})
                if new["id"] in [t["id"] for t in d["topics"]]:
                    d["topics"] = [new if t["id"] == new["id"] else t for t in d["topics"]]
                elif len(d["topics"]) >= MAX_TOPICS:
                    raise Oops(f"At most {MAX_TOPICS} topics.")
                else:
                    d["topics"].append(new)
            elif action == "news-remove":
                d["topics"] = [t for t in d["topics"] if t["id"] != target]
            else:
                raise Oops("I don't know that one.")
            save(d)
            FOUND.clear()
        return True, "Saved."
    except Oops as e:
        return False, str(e)


def start(watch):
    global W
    W = voice.W = watch
