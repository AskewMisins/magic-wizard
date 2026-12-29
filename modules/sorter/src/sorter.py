"""The drop folder: put movies and shows in, they end up in the library with a proper name.

    Movies/Title (Year)/Title (Year).mkv                 + subtitles
    Shows/Title (Year)/Season 01/Title S01E02.mkv        + subtitles      (anime series go to Anime)
    Audio Books/Author/Title/files

Names come from the file or folder name (guessit), checked with Jellyfin's online lookup when Jellyfin is there.
With ClamAV on the server everything is scanned first. A find stays in the drop folder, out of the library. What can't be scanned (over 2 GB) is sorted,
and it says so: "not scanned" is never called safe.
Files are MOVED. Nothing is ever deleted or overwritten: leftovers go to "Leftovers" inside the drop folder, and what it
can't recognise stays where it is, with the reason in "What needs you.txt".

    python sorter.py              keeps watching
    python sorter.py --dry-run    says what it would do with everything that's there, changes nothing
"""
from __future__ import annotations

import json
import logging
import os
import re
import shutil
import socket
import struct
import sys
import time
import unicodedata
import urllib.request
from pathlib import Path

from guessit import guessit

E = os.environ
DROP, MOVIES, SHOWS, ANIME = (Path(E.get(k + "_DIR", f"/{k.lower()}")) for k in ("DROP", "MOVIES", "SHOWS", "ANIME"))
BOOKS = Path(E.get("AUDIOBOOKS_DIR", "/audiobooks"))
DATA = Path(E.get("DATA_DIR", "/data"))
STATE, EVENTS = DATA / "state.json", DATA / "events.jsonl"
JF_URL, JF_KEY = E.get("JELLYFIN_URL", "").rstrip("/"), E.get("JELLYFIN_API_KEY", "")
ANILIST = E.get("ANILIST_URL", "https://graphql.anilist.co")
WAIT_S = int(E.get("WAIT_MINUTES", "3") or 3) * 60
EVERY_S = 30
CLAMAV = re.sub(r"^\w+://", "", E.get("CLAMAV", "")).rstrip("/")        # host:port; empty = no virus scanner chosen
SCAN_MAX = 2000 * 1024 * 1024                              # MaxFileSize in clamd.conf; the scanner can't take more
SCANNER_PATIENCE = 15 * 60                                # it needs a few minutes to start; after this it's sorted unscanned, and that's said
NOTE, LEFT = "What needs you.txt", "Leftovers"
FORCE = {"movies": "movie", "movie": "movie", "films": "movie", "shows": "show", "tv": "show", "tv shows": "show", "series": "show", "anime": "anime"}

VIDEO = {".mkv", ".mp4", ".avi", ".m4v", ".mov", ".wmv", ".ts", ".m2ts", ".webm", ".mpg", ".mpeg", ".vob"}
SUBS = {".srt", ".ass", ".ssa", ".sub", ".idx", ".vtt", ".sup"}
AUDIO = {".m4b", ".mp3", ".m4a", ".flac", ".ogg", ".opus", ".aac"}
PICTURE = {".jpg", ".jpeg", ".png"}
EXTRA_DIR = re.compile(r"^(samples?|screens?(hots)?|extras?|featurettes?|bonus|behind the scenes|deleted scenes|proof|covers?|artwork|trailers?)$", re.I)
SAMPLE = re.compile(r"(^|[\W_])(sample|trailer)([\W_]|$)", re.I)
# names a ripping program makes up itself: they say nothing, the folder's name does
MEANINGLESS = re.compile(r"^(title[ _-]?t?\d+|t\d{2}|[a-z]\d?_t\d{2}|vts_\d+_\d+|video|movie|disc ?\d+|dvd|\d{1,5}|untitled|new|output|track ?\d*)$", re.I)
MIN_VIDEO = int(E.get("MIN_VIDEO_MB", "40")) * 1024 * 1024
INCOMPLETE = re.compile(r"\.(part|partial|tmp|crdownload|filepart)$|^\.|~$", re.I)

logging.basicConfig(format="%(asctime)s %(levelname)s %(message)s", level=logging.INFO)
log = logging.getLogger("sorter")


# ── Names ───────────────────────────────────────────────────────────────────
def clean(s: str) -> str:
    """A name every computer accepts: no : / \\ ? * and so on, single spaces."""
    s = re.sub(r"\s*[:/\\|]+\s*", " ", s or "").replace("_", " ")
    return re.sub(r"\s+", " ", re.sub(r'[<>"?*]', "", s)).strip(" .")[:150]


def norm(s: str) -> str:
    s = unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode().lower().replace("&", "and")
    return re.sub(r"[^a-z0-9]+", "", re.sub(r"^(the|a|an) ", "", s)) or re.sub(r"\s+", "", s or "").lower()


def real_video(p: Path) -> bool:
    """Does the file really start like a video? (A damaged or half copied one often doesn't.)"""
    try:
        with open(p, "rb") as f:
            h = f.read(200)
    except OSError:
        return False
    return (h[:4] == b"\x1a\x45\xdf\xa3" or h[4:8] in (b"ftyp", b"moov", b"mdat", b"free", b"wide", b"skip", b"pnot")
            or h[:4] == b"RIFF" and h[8:11] == b"AVI" or h[:4] == bytes.fromhex("3026b275")
            or h[:4] in (bytes.fromhex("000001ba"), bytes.fromhex("000001b3"))
            or h[:1] == b"\x47" and h[188:189] == b"\x47" or h[4:5] == b"\x47" and h[196:197] == b"\x47")


# ── Looking things up ───────────────────────────────────────────────────────
def ask(url: str, body=None, headers=None, method=None, timeout=40):
    req = urllib.request.Request(url, data=json.dumps(body).encode() if body is not None else None, method=method,
                                 headers={"Content-Type": "application/json", "User-Agent": "homelab-sorter", **(headers or {})})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        raw = r.read()
    return json.loads(raw) if raw else None


def jf(method: str, path: str, body=None):
    return ask(JF_URL + path, body, {"Authorization": f'MediaBrowser Token="{JF_KEY}"'}, method)


def lookup(kind: str, title: str, year: int | None) -> tuple[str, int | None, bool]:
    """(proper title, year, sure?) from Jellyfin's online search; the name as it was when nothing fits."""
    if not (JF_URL and JF_KEY):
        return title, year, False
    try:
        res = jf("POST", f"/Items/RemoteSearch/{kind}", {"SearchInfo": {"Name": title, **({"Year": year} if year else {})}}) or []
    except Exception as e:
        log.warning("lookup of %s failed: %s", title, e)
        return title, year, False
    want, best = norm(title), None
    for r in res[:10]:
        t, y = r.get("Name") or "", r.get("ProductionYear")
        score = (0 if norm(t) == want else 1 if want and (want in norm(t) or norm(t) in want) else 9)
        score += 0 if not year or not y or abs(y - year) <= 1 else 5
        if score < 5 and (best is None or score < best[0]):
            best = (score, t, y)
    return (best[1], best[2] or year, best[0] == 0) if best else (title, year, False)


def is_anime(title: str, year: int | None) -> bool:
    """Already in the Anime folder, or AniList (the anime encyclopedia) knows a series with exactly this name."""
    if find_show(ANIME, title):
        return True
    if find_show(SHOWS, title):
        return False
    q = "query($s:String){Page(perPage:8){media(search:$s,type:ANIME){title{romaji english native}synonyms startDate{year}format countryOfOrigin}}}"
    try:
        found = ask(ANILIST, {"query": q, "variables": {"s": title}}, timeout=20)["data"]["Page"]["media"]
    except Exception as e:
        log.warning("anime check of %s failed: %s", title, e)
        return False
    for m in found:
        names = {norm(x) for x in [*(m.get("title") or {}).values(), *(m.get("synonyms") or [])] if x}
        y = (m.get("startDate") or {}).get("year")
        if norm(title) in names and m.get("format") != "MUSIC" and (not year or not y or abs(y - year) <= 1):
            return True
    return False


def find_show(base: Path, name: str, year: int | None = None, sure: bool = False) -> Path | None:
    """The folder this show already has. Shows can share a name (The Office, 2001 and 2005): a year in the file's own name (sure) has to fit;
    one that was only looked up decides between several."""
    if not base.is_dir():
        return None
    same = [d for d in sorted(base.iterdir()) if d.is_dir() and norm(re.sub(r"\s*[(\[].*$", "", d.name)) == norm(name)]
    of = lambda d: next((int(x) for x in re.findall(r"[(\[]((?:19|20)\d\d)[)\]]", d.name)), None)       # noqa: E731
    fits = [d for d in same if not year or not of(d) or abs(of(d) - year) <= 1]
    return next(iter(fits), None) if sure or len(same) > 1 else next(iter(same), None)


# ── Working out what it is ──────────────────────────────────────────────────
class Unsure(Exception):
    """It stays in the drop folder; the text says what the person can do."""


def first(x):
    return x[0] if isinstance(x, list) and x else x


def contents(item: Path) -> tuple[list[Path], list[Path], list[Path]]:
    files = [item] if item.is_file() else sorted(p for p in item.rglob("*") if p.is_file())
    vids, subs, fakes = [], [], []
    for p in files:
        rel = p.relative_to(item.parent)
        ext = p.suffix.lower()
        if any(EXTRA_DIR.match(x) for x in rel.parts[1:-1]):
            continue
        if ext in VIDEO and not SAMPLE.search(p.stem) and p.stat().st_size >= MIN_VIDEO:
            (vids if real_video(p) else fakes).append(p)
        elif ext in SUBS:
            subs.append(p)
    if not vids and fakes:
        raise Unsure("the video file in it can't be read as a video. It's probably damaged: rip or copy it again.")
    return vids, subs, files


def guess(name: str, kind: str = "") -> dict:
    return dict(guessit(name, {"type": "episode"} if kind in ("show", "anime") else {"type": "movie"} if kind == "movie" else {}))


def season_from(parts: list[str]) -> int | None:
    for part in parts:
        m = re.search(r"\b(?:season|series|staffel|saison|temporada|seizoen|sesong|s)\s*(\d{1,2})\b", part, re.I)
        if m:
            return int(m.group(1))
        s = first(guess(part).get("season"))
        if isinstance(s, int):
            return s
    return None


def subs_for(video: Path, subs: list[Path], alone: bool) -> list[tuple[Path, str]]:
    """[(subtitle, its ending)], like '.en.srt'."""
    out, used = [], {}
    for s in subs:
        if s.stem.lower().startswith(video.stem.lower()):
            tail = s.stem[len(video.stem):].strip(" ._-")
        elif s.parent.name.lower().startswith(video.stem.lower()) or alone:
            tail = s.stem if len(s.stem) < 25 else ""
        else:
            continue
        lang = re.sub(r"[^A-Za-z0-9]+", ".", tail).strip(".").lower()
        lang = {"english": "en", "eng": "en", "french": "fr", "fre": "fr", "german": "de", "ger": "de", "italian": "it", "dutch": "nl", "norwegian": "no", "nor": "no",
                "polish": "pl", "spanish": "es", "spa": "es", "swedish": "sv"}.get(lang, lang)
        used[lang + s.suffix] = n = used.get(lang + s.suffix, 0) + 1
        out.append((s, (f".{lang}" if lang else "") + (f".{n}" if n > 1 else "") + s.suffix.lower()))
    return out


def plan(item: Path, forced: str = "") -> dict:
    """{'kind', 'title', 'moves': [(from, to)], 'sure'}. Raises Unsure."""
    if item.is_dir():                      # a copied DVD or Blu-ray: keep its structure, Jellyfin plays it like that
        disc = next((p for p in item.rglob("*") if p.is_dir() and p.name.upper() in ("VIDEO_TS", "BDMV")), None)
        if disc:
            g = guess(item.name, "movie")
            t, y, sure = lookup("Movie", clean(str(g.get("title") or item.name)), first(g.get("year")))
            base = clean(t) + (f" ({y})" if y else "")
            return {"kind": "movie", "title": base, "sure": sure, "where": MOVIES / base, "moves": [(disc, MOVIES / base / disc.name.upper())]}
    vids, subs, files = contents(item)
    if not vids:
        audio = [p for p in files if p.suffix.lower() in AUDIO]
        if audio and (any(p.suffix.lower() == ".m4b" for p in audio) or re.search(r"audio ?book|unabridged|narrated", item.name, re.I)):
            return plan_audiobook(item, files)
        if any(p.suffix.lower() == ".iso" for p in files):
            raise Unsure("it's a disc image (.iso). Turn it into a video file first, for example with MakeMKV.")
        if audio:
            raise Unsure("this looks like music. Music goes straight into your music folder.")
        if any(p.suffix.lower() in VIDEO for p in files):
            raise Unsure("the video in it is very small, so it's probably a sample or a clip.")
        raise Unsure("there is no video in it.")
    useful = item.stem if item.is_file() else item.name
    g = guess(item.name if item.is_file() else item.name + ".mkv", forced)
    eps = [guess(v.name, "show" if forced in ("show", "anime") else "") for v in vids]
    episodic = forced in ("show", "anime") or not forced and (
        g.get("type") == "episode" and (g.get("season") is not None or g.get("episode") is not None)
        or any(e.get("episode") is not None and e.get("season") is not None for e in eps)
        or len(vids) > 2 and sum(e.get("episode") is not None for e in eps) > len(vids) / 2)
    return plan_show(item, vids, subs, g, eps, forced) if episodic else plan_movies(item, vids, subs, g, useful)


def plan_show(item, vids, subs, g, eps, forced) -> dict:
    moves, shows, unsure = [], {}, False
    for v, e in zip(vids, eps):
        up = [x for x in reversed(v.relative_to(item.parent).parts[:-1])]
        title = clean(str(e.get("title") or ""))
        if not title or MEANINGLESS.match(title) or item.is_dir() and not e.get("season") and g.get("title"):
            title = clean(str(g.get("title") or ""))
        title = re.sub(r"\b(the )?complete( series| collection)?\b", "", title, flags=re.I).strip()
        if not title:
            raise Unsure("I can't tell which show this is. Name the folder after the show.")
        season = first(e.get("season"))
        if season is None:
            season = season_from(up)
        ep = e.get("episode")
        if ep is None:
            raise Unsure(f"'{v.name}' has no episode number. Name it like 'Show name S01E02'.")
        season = 1 if season is None else season
        key = norm(title)
        if key not in shows:
            said = first(e.get("year")) or first(g.get("year"))
            name, year, sure = lookup("Series", title, said)
            name = clean(name)
            anime = forced == "anime" or forced != "show" and is_anime(name, year)
            base = ANIME if anime else SHOWS
            there = find_show(base, name, said or year, bool(said))
            shows[key] = (there or base / (name + (f" ({year})" if year else "")), name)
            unsure |= not sure
        folder, name = shows[key]
        num = "".join(f"E{int(n):02d}" for n in (ep if isinstance(ep, list) else [ep]))
        extra = clean(str(e.get("episode_title") or ""))
        stem = f"{name} S{int(season):02d}{num}" + (f" {extra}" if extra and not MEANINGLESS.match(extra) else "")
        sdir = next((d for d in folder.glob("[Ss]eason*") if re.match(rf"season 0*{int(season)}\b", d.name, re.I)), folder / f"Season {int(season):02d}") \
            if folder.is_dir() else folder / f"Season {int(season):02d}"
        moves.append((v, sdir / (stem + v.suffix.lower())))
        moves += [(s, sdir / (stem + tail)) for s, tail in subs_for(v, subs, len(vids) == 1)]
    where = next(iter(shows.values()))[0]
    return {"kind": "anime" if where.parent == ANIME else "show", "title": " + ".join(f.name for f, _ in shows.values()), "sure": not unsure,
            "where": where, "moves": moves}


def plan_movies(item, vids, subs, g, useful) -> dict:
    if len(vids) > 1:                    # one movie in pieces or with extras: everything that has no name of its own belongs to the biggest
        named = [v for v in vids if not MEANINGLESS.match(v.stem) and norm(str(guess(v.name, "movie").get("title") or "")) != norm(str(g.get("title") or ""))]
        discs = {norm(DISC.sub(" ", v.stem)) for v in vids if DISC.search(v.stem)}
        if not named or len(discs) == 1 and all(DISC.search(v.stem) for v in vids):      # CD1 and CD2 of one movie
            return plan_pieces(item, vids, subs, g, useful)
    moves, titles, all_sure, where = [], [], True, None
    for v in vids:
        gv = guess(v.name, "movie")
        title, year = str(gv.get("title") or ""), first(gv.get("year"))
        if MEANINGLESS.match(v.stem) or not title or MEANINGLESS.match(title) or (len(vids) == 1 and item.is_dir() and not year and g.get("year")):
            if item.is_file() or MEANINGLESS.match(item.name):
                raise Unsure("its name doesn't say which movie it is. Rename it to the movie's title, with the year if you know it.")
            title, year = str(g.get("title") or useful), first(g.get("year"))
        name, y, sure = lookup("Movie", clean(title), year)
        base = clean(name) + (f" ({y})" if y else "")
        where = where or MOVIES / base
        dst = MOVIES / base / (base + v.suffix.lower())
        moves.append((v, dst))
        moves += [(s, dst.with_name(base + tail)) for s, tail in subs_for(v, subs, len(vids) == 1)]
        titles.append(base)
        all_sure &= sure
    return {"kind": "movie", "title": " + ".join(titles), "sure": all_sure, "where": where, "moves": moves}


DISC = re.compile(r"(?:^|[\W_])(?:cd|dis[ck]|dvd)[\W_]*\d{1,2}(?=[\W_]|$)", re.I)
PART = re.compile(r"(?:^|[\W_])(?:cd|dis[ck]|dvd|part|pt)[\W_]*(\d{1,2})(?:[\W_]|$)", re.I)


def plan_pieces(item, vids, subs, g, useful) -> dict:
    """Several videos without a name of their own in one folder. A movie in parts stays together; small ones next to one big one are its extras.
    Anything else could be the episodes of a show: that's for a person to say."""
    if item.is_file() or MEANINGLESS.match(item.name):
        raise Unsure("its name doesn't say which movie it is. Rename it to the movie's title, with the year if you know it.")
    parts = {int(m.group(1)): v for v in vids if (m := PART.search(v.stem) or PART.search(v.parent.name if v.parent != item else ""))}
    big = sorted(vids, key=lambda p: -p.stat().st_size)
    if len(parts) != len(vids) and big[1].stat().st_size > .35 * big[0].stat().st_size:
        names = ", ".join(f"{v.name} ({v.stat().st_size / 1e9:.1f} GB)" for v in big[:4])
        raise Unsure(f"there are {len(vids)} videos in it that could all be the main one: {names}. Episodes of a show? Name them like 'Show name S01E02'. "
                     "One movie? Leave only that one in the folder, or call the parts CD1 and CD2.")
    name, y, sure = lookup("Movie", clean(str(g.get("title") or useful)), first(g.get("year")))
    base = clean(name) + (f" ({y})" if y else "")
    to, moves = MOVIES / base, []
    if len(parts) == len(vids):
        for n, v in sorted(parts.items()):
            moves.append((v, to / f"{base}-cd{n}{v.suffix.lower()}"))
            moves += [(s, to / f"{base}-cd{n}{tail}") for s, tail in subs_for(v, subs, False)]
    else:
        moves = [(big[0], to / (base + big[0].suffix.lower())), *((v, to / "extras" / v.name) for v in big[1:])]
        moves += [(s, to / (base + tail)) for s, tail in subs_for(big[0], subs, False)]
    return {"kind": "movie", "title": base, "sure": sure, "where": to, "moves": moves}


def plan_audiobook(item: Path, files: list[Path]) -> dict:
    n = re.sub(r"\[[^\]]*\]|\((?:un)?abridged\)|\((?:19|20)\d\d\)", " ", item.stem if item.is_file() else item.name, flags=re.I)
    n = re.sub(r"\s+", " ", n.replace("_", " ")).strip(" -.")
    if re.search(r" by ", n, re.I):
        title, author = re.split(r" by ", n, maxsplit=1, flags=re.I)
    elif " - " in n:
        author, title = n.split(" - ", 1)
    else:
        author, title = "Unknown author", n
    dest = BOOKS / clean(author) / clean(title)
    top = item.parent if item.is_file() else item
    return {"kind": "audiobook", "title": f"{clean(title)} by {clean(author)}", "sure": author != "Unknown author", "where": dest,
            "moves": [(p, dest / p.relative_to(top)) for p in files if p.suffix.lower() in AUDIO | PICTURE]}


# ── Viruses ─────────────────────────────────────────────────────────────────
class Infected(Unsure):
    pass


class NoScanner(Exception):
    """Chosen, but it doesn't answer (yet)."""


def clam(command: bytes, stream: Path | None = None) -> str:
    host, _, port = CLAMAV.partition(":")
    try:
        with socket.create_connection((host, int(port or 3310)), timeout=15) as c:
            c.settimeout(3600)
            c.sendall(b"z" + command + b"\0")
            if stream:
                with open(stream, "rb") as f:
                    while x := f.read(1 << 18):
                        c.sendall(struct.pack(">I", len(x)) + x)
                c.sendall(struct.pack(">I", 0))
            out = b""
            while x := c.recv(4096):
                out += x
    except (OSError, ValueError) as e:
        raise NoScanner(str(e)) from None
    if not out:
        raise NoScanner("no answer")
    return out.rstrip(b"\0\n").decode(errors="replace")


def scan(item: Path) -> dict:
    """-> {"state": "checked" | "partly" | "no", "text": ...}. Raises Infected or NoScanner."""
    if not CLAMAV:
        return {"state": "no", "text": "not scanned: there's no virus scanner on this server"}
    if clam(b"PING") != "PONG":
        raise NoScanner("no answer")
    files = [f for f in (sorted(item.rglob("*")) if item.is_dir() else [item]) if f.is_file()]
    not_done: dict[str, int] = {}
    for f in files:
        if f.stat().st_size > SCAN_MAX:
            not_done["bigger than 2 GB"] = not_done.get("bigger than 2 GB", 0) + 1
            continue
        r = clam(b"SCAN " + os.fsencode(str(f)))
        if r.endswith("ERROR"):                            # it may not read this folder itself: hand the file over
            r = clam(b"INSTREAM", f)
        if r.endswith(" FOUND") and "Heuristics.Limits.Exceeded" not in r:
            raise Infected(f"the virus scanner found {r[:-6].rpartition(': ')[2]} in '{f.name}'. It stays here, out of your library. Don't open it; throw it away.")
        if not r.endswith("OK"):
            not_done["the scanner couldn't finish it"] = not_done.get("the scanner couldn't finish it", 0) + 1
    if not_done:
        n = sum(not_done.values())
        return {"state": "partly" if n < len(files) else "no", "text": f"{'not scanned' if n == len(files) else f'{n} of {len(files)} files not scanned'}: {', '.join(not_done)}"}
    return {"state": "checked", "text": "scanned, no known virus found"}


# ── Doing it ────────────────────────────────────────────────────────────────
def do(item: Path, p: dict) -> int:
    clash = [dst for _, dst in p["moves"] if dst.exists()]
    if clash:
        raise Unsure(f"'{clash[0].name}' is already in your library. If this copy is better, take the old one out first.")
    seen = set()
    for _, dst in p["moves"]:
        if dst in seen:
            raise Unsure(f"two files in it would get the same name ('{dst.name}'). Give them different names.")
        seen.add(dst)
    n = 0
    for src, dst in p["moves"]:
        dst.parent.mkdir(parents=True, exist_ok=True)
        try:
            os.rename(src, dst)                       # same drive: instant
        except OSError:
            part = dst.with_name(dst.name + ".part")  # other drive: copy first, and only then let go of the original
            need = sum(f.stat().st_size for f in src.rglob("*") if f.is_file()) if src.is_dir() else src.stat().st_size
            if shutil.disk_usage(dst.parent).free < need + 1e9:
                raise Unsure("there isn't enough room on the drive it goes to.") from None
            if src.is_dir():
                shutil.copytree(src, part)
                part.rename(dst)
                shutil.rmtree(src)
            else:
                shutil.copy2(src, part)
                if part.stat().st_size != src.stat().st_size:
                    part.unlink()
                    raise Unsure("copying it to the other drive went wrong. Is that drive full?")
                part.rename(dst)
                src.unlink()
        n += 1
    if item.is_dir():
        left = [x for x in item.rglob("*") if x.is_file()]
        if left:
            to = DROP / LEFT / item.name
            k = 2
            while to.exists():
                to = DROP / LEFT / f"{item.name} ({k})"
                k += 1
            to.parent.mkdir(exist_ok=True)
            item.rename(to)
        else:
            shutil.rmtree(item)
    return n


def items() -> list[tuple[Path, str]]:
    """What's in the drop folder, with the kind when it's in a folder called Movies, Shows or Anime."""
    out = []
    for p in sorted(DROP.iterdir()):
        if p.name in (NOTE, LEFT) or INCOMPLETE.search(p.name):
            continue
        if p.is_dir() and p.name.lower() in FORCE:
            out += [(x, FORCE[p.name.lower()]) for x in sorted(p.iterdir()) if not INCOMPLETE.search(x.name)]
        elif p.is_dir() or p.suffix.lower() in VIDEO | AUDIO | {".iso"}:
            out.append((p, ""))
    return out


def fingerprint(item: Path) -> tuple[str, float, bool]:
    """(changes whenever something in it changes, last change, still being copied?)"""
    files = [item, *item.rglob("*")] if item.is_dir() else [item]
    n = size = 0
    last = 0.0
    busy = False
    for f in files:
        try:
            st = f.stat()
        except OSError:
            continue
        n += 1
        size += st.st_size if f.is_file() else 0
        last = max(last, st.st_mtime, st.st_ctime)
        busy |= bool(re.search(r"\.(part|partial|crdownload|filepart)$", f.name, re.I))
    return f"{n}:{size}", last, busy


def event(kind: str, text: str, **more):
    with open(EVENTS, "a") as f:
        f.write(json.dumps({"at": time.time(), "kind": kind, "text": text, **more}, ensure_ascii=False) + "\n")


def load() -> dict:
    try:
        return json.loads(STATE.read_text())
    except (OSError, ValueError):
        return {}


def save(st: dict):
    tmp = STATE.with_suffix(".tmp")
    tmp.write_text(json.dumps(st, indent=1, ensure_ascii=False))
    tmp.replace(STATE)


def note(st: dict):
    """'What needs you.txt' in the drop folder: only there while something needs you."""
    f = DROP / NOTE
    stuck = {k: v for k, v in st["stuck"].items() if (DROP / k).exists()}
    st["stuck"] = stuck
    wait = [k for k in st.get("waiting") or [] if (DROP / k).exists()]
    st["waiting"] = wait
    text = ""
    if stuck:
        text += "These are still in the drop folder:\n\n" + "\n".join(f"• {k}\n  {v['why']}\n" for k, v in stuck.items())
        text += "\nRename or fix them and they're tried again by themselves.\n"
    if wait:
        text += f"{chr(10) if stuck else ''}Waiting for the virus scanner, which doesn't answer yet. After {SCANNER_PATIENCE // 60} minutes they're sorted without a scan:\n\n" + "".join(f"• {k}\n" for k in wait)
    if not text:
        f.unlink(missing_ok=True)
    elif not f.exists() or f.read_text() != text:
        f.write_text(text)


def refresh_jellyfin(folders: set[Path]):
    """Tells Jellyfin which folders are new, and it looks at those only. A scan of everything for each movie starts over every time, and with a
    big library it never gets to the end."""
    if JF_URL and JF_KEY:
        try:
            libs = {x: lib.get("ItemId") for lib in jf("GET", "/Library/VirtualFolders") or [] for x in lib.get("Locations") or []}
            # a library without anything in it yet doesn't notice single folders: the very first movie needs a full scan, and then that's a quick one
            known = {x for x, i in libs.items() if (jf("GET", f"/Items?ParentId={i}&Recursive=true&Limit=1") or {}).get("TotalRecordCount")}
            seen = {MOVIES: "/media/Movies", SHOWS: "/media/Shows", ANIME: "/media/Anime", BOOKS: "/media/Audio Books"}      # the same folders as Jellyfin sees them
            there = []
            for f in folders:
                top = next((t for t in seen if t == f or t in f.parents), None)
                if top and seen[top] in known:
                    there.append({"Path": f"{seen[top]}/{f.relative_to(top)}", "UpdateType": "Created"})
            if len(there) == len(folders):
                jf("POST", "/Library/Media/Updated", {"Updates": there})
            else:                                         # still empty, or a Jellyfin somebody set up himself, with other folders
                jf("POST", "/Library/Refresh")
        except Exception as e:
            log.warning("Jellyfin didn't take the refresh: %s", e)


def once(st: dict, dry: bool = False):
    st.setdefault("stuck", {})
    st.setdefault("seen", {})
    st["waiting"] = []
    changed = set()
    for item, forced in items():
        name = str(item.relative_to(DROP))
        fp, last, busy = fingerprint(item)
        if not dry:
            # both the clock of the files and our own: a copy keeps the old date of the original
            s = st["seen"].get(name)
            if not s or s["fp"] != fp:
                st["seen"][name] = {"fp": fp, "at": time.time()}
                continue
            if busy or time.time() - max(s["at"], min(last, time.time())) < WAIT_S:
                continue
            if st["stuck"].get(name, {}).get("fp") == fp:
                continue
        try:
            if not dry:
                try:
                    checked = scan(item)
                except NoScanner as e:
                    since = s.setdefault("no_scanner", time.time())       # for each movie its own wait: being off once doesn't count for the next time
                    if time.time() - since < SCANNER_PATIENCE:
                        st["waiting"].append(name)
                        continue
                    log.warning("the virus scanner doesn't answer: %s", e)
                    checked = {"state": "no", "text": "not scanned: the virus scanner didn't answer"}
                if fingerprint(item)[0] != fp:              # changed while it was being scanned
                    continue
            p = plan(item, forced)
            if dry:
                print(f"{p['kind']}: {name}" + ("" if p["sure"] else "   (not sure)"))
                for a, b in p["moves"]:
                    print(f"   {a.relative_to(DROP)}  →  {b}")
                continue
            n = do(item, p)
            log.info("%s → %s (%d files, %s)", name, p["where"], n, checked["text"])
            event("sorted", p["title"], where=p["kind"], sure=p["sure"], source=name, scan=checked["state"], scan_text=checked["text"])
            st["seen"].pop(name, None)
            st["stuck"].pop(name, None)
            changed |= {top / b.relative_to(top).parts[0] for _, b in p["moves"] for top in (MOVIES, SHOWS, ANIME, BOOKS) if top in b.parents}
        except Unsure as e:
            if dry:
                print(f"stays: {name}: {e}")
                continue
            log.info("stays: %s: %s", name, e)
            st["stuck"][name] = {"why": str(e), "fp": fp, "virus": isinstance(e, Infected)}
            event("virus" if isinstance(e, Infected) else "stuck", name, why=str(e))
        except Exception as e:
            log.exception("problem with %s", name)
            if not dry:
                st["stuck"][name] = {"why": f"something went wrong: {e}", "fp": fp}
                event("stuck", name, why=str(e))
    if not dry:
        st["seen"] = {k: v for k, v in st["seen"].items() if (DROP / k).exists()}
        note(st)
        save(st)
        if changed:
            refresh_jellyfin(changed)


def main():
    if "--dry-run" in sys.argv:
        return once({}, dry=True)
    DATA.mkdir(parents=True, exist_ok=True)
    log.info("watching %s", DROP)
    st = load()
    while True:
        try:
            once(st)
        except Exception:
            log.exception("round failed")
        time.sleep(EVERY_S)


if __name__ == "__main__":
    main()
