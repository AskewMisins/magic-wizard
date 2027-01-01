"""The morning news as a voice message, for who wants it. Off until it's switched on, and nothing is downloaded before that.

The voices run in a closed box of their own (a container without internet, that can't write anywhere): text goes in, sound comes out. See speak.py.
Programs and voices come from their makers, each checked against its fingerprint: voice_list.py. They're not in the backup, they can be downloaded again."""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import threading
import time
import urllib.request
from pathlib import Path

import models
from voice_list import CREDIT, ENGLISH, IMAGE, KOKORO_FILES, OTHERS, PIPER, PROGRAMS, PROGRAMS_MB

W = None
HERE = Path(__file__).resolve().parent
DIR = HERE / "voice"
GETTING: dict = {}                                 # while something is coming in: {text, got, total}
LOCK, STOP, TALKING = threading.Lock(), threading.Event(), threading.Lock()
LIMIT = 200                                        # sentences; a report has about thirty

#        hello, goodbye, and the names of the ready-made topics
WORDS = {
    "English": ("Here is the news.", "That was the news.", ""),
    "Dutch": ("Dit is het nieuws.", "Dat was het nieuws.", "Wereld, Technologie, Wetenschap, Economie, Gezondheid, Sport, Games"),
    "Finnish": ("Tässä ovat uutiset.", "Siinä olivat uutiset.", "Maailma, Teknologia, Tiede, Talous, Terveys, Urheilu, Pelit"),
    "French": ("Voici les informations.", "C'étaient les informations.", "Monde, Technologie, Sciences, Économie, Santé, Sport, Jeux vidéo"),
    "German": ("Hier sind die Nachrichten.", "Das waren die Nachrichten.", "Welt, Technik, Wissenschaft, Wirtschaft, Gesundheit, Sport, Spiele"),
    "Italian": ("Ecco le notizie.", "Queste erano le notizie.", "Mondo, Tecnologia, Scienza, Economia, Salute, Sport, Videogiochi"),
    "Norwegian": ("Her er nyhetene.", "Det var nyhetene.", "Verden, Teknologi, Vitenskap, Økonomi, Helse, Sport, Spill"),
    "Polish": ("Oto wiadomości.", "To były wiadomości.", "Świat, Technologia, Nauka, Gospodarka, Zdrowie, Sport, Gry"),
    "Portuguese": ("Aqui estão as notícias.", "Essas foram as notícias.", "Mundo, Tecnologia, Ciência, Economia, Saúde, Esporte, Jogos"),
    "Spanish": ("Estas son las noticias.", "Esas fueron las noticias.", "Mundo, Tecnología, Ciencia, Economía, Salud, Deportes, Videojuegos"),
    "Swedish": ("Här är nyheterna.", "Det var nyheterna.", "Världen, Teknik, Vetenskap, Ekonomi, Hälsa, Sport, Spel"),
}
COMMON = {                                         # words nearly every sentence in that language has, to notice when the AI wrote in another one
    "English": "the and of to in is for with that from by has after was as on its are will", "Dutch": "de het een van en in is dat met voor op zijn te door niet naar heeft wordt",
    "Danish": "og i det er på som en til af for med at har ikke den efter fra blev mod",          # no voice, but it looks a lot like Norwegian
    "Finnish": "ja on ei että se oli ovat mukaan kun myös sekä joka jälkeen vuoden mutta kuin tai yli", "French": "le la les des et en du une un est dans pour que sur par au avec qui",
    "German": "der die das und in den von zu mit ist für auf im dem nicht ein eine sich nach", "Italian": "il di che la e in un per è del con una dei della nel sono alla gli",
    "Norwegian": "og i det er på som en til av for med at har ikke den etter fra ble mot", "Polish": "w i na z do się że nie o jest po przez dla od oraz za ma został",
    "Portuguese": "o a de que e do da em um para com não uma os no na por dos ao", "Spanish": "el la de que y en los del las un por con una para se su al es",
    "Swedish": "och i att det är på som en för av med till den har inte om efter från ett"}
TRANSLATE = {                                      # asked in the language itself: a small model forgets it otherwise
    "English": "Translate into English. Write only the translation, one line for each sentence.", "Dutch": "Vertaal naar het Nederlands. Schrijf alleen de vertaling, één regel per zin.",
    "Finnish": "Käännä suomeksi. Kirjoita vain käännös, yksi rivi lausetta kohti.", "French": "Traduis en français. Écris seulement la traduction, une ligne par phrase.",
    "German": "Übersetze ins Deutsche. Schreibe nur die Übersetzung, eine Zeile pro Satz.", "Italian": "Traduci in italiano. Scrivi solo la traduzione, una riga per frase.",
    "Norwegian": "Oversett til bokmål. Skriv bare oversettelsen, én linje for hver setning.", "Polish": "Przetłumacz na polski. Napisz tylko tłumaczenie, jedna linia na zdanie.",
    "Portuguese": "Traduza para o português do Brasil. Escreva apenas a tradução, uma linha por frase.", "Spanish": "Traduce al español. Escribe solo la traducción, una línea por frase.",
    "Swedish": "Översätt till svenska. Skriv bara översättningen, en rad per mening."}
READY = "World, Technology, Science, Business, Health, Sport, Games".split(", ")


# ── what's needed, and what's here ──────────────────────────────────────────
def files(lang: str) -> list[tuple]:
    """(name here, where it comes from, size, fingerprint)"""
    if lang == "English":
        return KOKORO_FILES
    if lang not in OTHERS:
        return []
    v, _, _, folder, size, sha, size2, sha2 = OTHERS[lang]
    return [(f"{v}.onnx", f"{PIPER}{folder}/{v}.onnx", size, sha), (f"{v}.onnx.json", f"{PIPER}{folder}/{v}.onnx.json", size2, sha2)]


def there(f: tuple) -> bool:
    p = DIR / "voices" / f[0]
    return p.is_file() and p.stat().st_size == f[2]


def mark() -> str:
    """Another list of programs in a newer wizard = fetch them again."""
    return hashlib.sha256((IMAGE + PROGRAMS).encode()).hexdigest()


def programs() -> bool:
    try:
        return (DIR / "programs/.ready").read_text() == mark()
    except OSError:
        return False


def offered() -> list[str]:
    return ["English", *OTHERS]


def speaks(lang: str) -> bool:
    return bool(files(lang)) and all(there(f) for f in files(lang))


def missing(d: dict) -> list[tuple]:
    return [f for f in files(d["speak"]) if not there(f)]


def ready(d: dict) -> bool:
    return programs() and speaks(d["speak"])


def megabytes(d: dict) -> int:
    return round(sum(f[2] for f in missing(d)) / 1e6) + (0 if programs() else PROGRAMS_MB)


def public(d: dict) -> dict:
    return {"on": d["voice"], "speak": d["speak"], "who": d["who"], "ready": ready(d), "mb": megabytes(d), "getting": dict(GETTING) or None, "bad": "" if GETTING else W.STATE.get("voice_bad", {}).get("text", ""), "here": DIR.is_dir(),
            "english": [[k, v] for k, v in ENGLISH.items()], "credit": CREDIT,
            "langs": [{"lang": x, "who": "Kokoro" if x == "English" else OTHERS[x][1], "licence": "Apache 2.0" if x == "English" else OTHERS[x][2], "mb": round(sum(f[2] for f in files(x)) / 1e6), "here": speaks(x)} for x in offered()]}


# ── getting it ──────────────────────────────────────────────────────────────
class Stopped(Exception):
    pass


def docker(*args: str, data: bytes | None = None, wait: float = 900, name: str = "homelab-voice") -> tuple[int, bytes, str]:
    """One job in a closed box, which is gone again afterwards."""
    W.run(["docker", "rm", "-f", name], 60)
    new = W.run(["docker", "image", "inspect", IMAGE], 60)[0] != 0
    try:
        p = subprocess.run(["docker", "run", "--rm", "--name", name, "--user", f"{os.getuid()}:{os.getgid()}", "--cap-drop", "ALL", "--security-opt", "no-new-privileges", "--pids-limit", "256", "--cpu-shares", "128",
                            "--cpus", str(max(1, (os.cpu_count() or 2) // 2)), "-e", "HOME=/tmp", *args], input=data, capture_output=True, timeout=wait, env=W.ENV)
        return p.returncode, p.stdout, p.stderr.decode(errors="replace")
    except (OSError, subprocess.TimeoutExpired) as e:
        return 1, b"", str(e)
    finally:
        W.run(["docker", "rm", "-f", name], 60)
        if new and DIR.is_dir() and W.run(["docker", "image", "inspect", IMAGE], 60)[0] == 0:
            (DIR / "image").write_text(IMAGE)      # it came in for the voice, so it goes with the voice; one that was here before stays


def _fetch(f: tuple):
    name, url, size, sha = f
    to = DIR / "voices" / name
    part, h, done = to.with_name(name + ".part"), hashlib.sha256(), 0
    with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "homelab-wizard"}), timeout=60) as r, open(part, "wb") as o:
        while b := r.read(1 << 18):
            if STOP.is_set():
                raise Stopped
            done += len(b)
            if done > size:
                break
            o.write(b)
            h.update(b)
            GETTING["got"] = GETTING.get("got", 0) + len(b)
    if done != size or h.hexdigest() != sha:
        part.unlink(missing_ok=True)
        raise ValueError(f"{name} isn't the file it should be, so I threw it away")
    part.replace(to)


def _programs():
    new, old = DIR / "programs.new", DIR / "programs"
    shutil.rmtree(new, ignore_errors=True)
    new.mkdir(parents=True)
    (DIR / "programs.txt").write_text(PROGRAMS.strip() + "\n")
    code, _, err = docker("--memory", "1g", "-v", f"{new}:/out", "-v", f"{DIR / 'programs.txt'}:/programs.txt:ro", IMAGE, "pip", "install", "--no-cache-dir", "--disable-pip-version-check", "--no-deps", "--only-binary", ":all:",
                          "--require-hashes", "--target", "/out", "-r", "/programs.txt", wait=3600, name="homelab-voice-get")
    if STOP.is_set():
        raise Stopped
    if code:
        print("voice:", err[-1500:], flush=True)
        raise OSError("the programs didn't come in")
    (new / ".ready").write_text(mark())
    shutil.rmtree(old, ignore_errors=True)
    new.replace(old)


def get(d: dict) -> tuple[bool, str]:
    """In the background: what's missing for this language."""
    if ready(d):
        return True, "Saved."
    if not LOCK.acquire(blocking=False):
        return True, "Saved. It's still coming in."
    need, todo = megabytes(d), missing(d)
    try:
        free = shutil.disk_usage(HERE).free / 1e6
        if free < need * 2 + 1500:
            W.STATE["voice_bad"] = {"at": time.time(), "text": f"There's too little room for the voice: it needs {need} MB to download, and {round(free / 1000, 1)} GB is free."}
            LOCK.release()
            return False, W.STATE["voice_bad"]["text"]
        STOP.clear()
        W.STATE.pop("voice_bad", None)
        GETTING.update(text="The programs" if not programs() else "The voice", got=0, total=round(sum(f[2] for f in todo)))
        threading.Thread(target=_get, args=(todo,), daemon=True).start()
    except BaseException:
        GETTING.clear()
        LOCK.release()
        raise
    return True, f"Getting the voice, about {need} MB."


def _get(todo: list):
    try:
        (DIR / "voices").mkdir(parents=True, exist_ok=True)
        if not programs():
            _programs()
        GETTING["text"] = "The voice"
        for f in todo:
            _fetch(f)
    except Stopped:
        pass
    except Exception as e:                         # the news itself goes on without it
        print("voice:", type(e).__name__, e, flush=True)
        W.STATE["voice_bad"] = {"at": time.time(), "text": f"The voice didn't come in: {str(e)[:160] or type(e).__name__}. I'll try again in an hour."}
        W.save()
    finally:
        GETTING.clear()
        LOCK.release()


def tick(d: dict):
    """Every minute: something is missing, or the last try went wrong."""
    if d["voice"] and not GETTING and time.time() - W.STATE.get("voice_bad", {}).get("at", 0) > 3600 and not ready(d):
        get(d)


def remove():
    STOP.set()
    W.run(["docker", "rm", "-f", "homelab-voice", "homelab-voice-get"], 60)
    with LOCK, TALKING:                            # until the download or the talking has really stopped
        ours = (DIR / "image").is_file()
        shutil.rmtree(DIR, ignore_errors=True)
        if ours:
            W.run(["docker", "image", "rm", IMAGE], 120)      # not forced: when something else uses it, it stays
        W.STATE.pop("voice_bad", None)
        W.save()


# ── reading it out ──────────────────────────────────────────────────────────
def clean(text: str) -> str:
    """What you'd say, not what you'd write."""
    t = re.sub(r"https?://\S+", " ", re.sub(r"\[\d+(?:\s*,\s*\d+)*\]", " ", text))
    t = re.sub(r"[*_#•\[\]“”«»\"<>|`~]", " ", t)
    t = re.sub(r"\s[–—]\s", ", ", re.sub(r"\s+", " ", t)).strip(" -–—,;")
    t = re.sub(r"\s+([.,;:!?])", r"\1", t)
    return t if not t or t[-1] in ".!?" else t + "."


def title(text: str, lang: str) -> str:
    name = re.sub(r"^\W+|\W+$", "", text)
    own = WORDS[lang][2]
    return clean(own.split(", ")[READY.index(name)] if own and name in READY else name)


def written_in(lines: list, lang: str) -> bool:
    """Did the AI really write in this language? Another one in this voice would be gibberish."""
    words = re.findall(r"[^\W\d_]+", " ".join(lines).lower())
    n = {x: sum(w in c.split() for w in words) for x, c in COMMON.items()}
    return n[lang] == max(n.values()) and n[lang] >= max(1, len(words) // 25)


def sentences(text: str, lang: str) -> list[str]:
    """Nothing when it's in another language."""
    lines = [y for y in (clean(re.sub(r"^\s*(?:[•*-]|\d+[.)])\s+", "", x)) for x in text.splitlines()) if y and not any(c.isalpha() and ord(c) > 0x24f for c in y)]     # a small model sometimes falls into Chinese
    return lines if lines and written_in(lines, lang) else []


def script(say: list, d: dict) -> list:
    """say = [(title, [lines])], all in the spoken language -> [[voice, sentence, silence]]"""
    lang = d["speak"]
    v = f"kokoro:{d['who']}" if lang == "English" else f"piper:{OTHERS[lang][0]}"
    out = [[v, WORDS[lang][0], .8]]
    for name, lines in say:
        if lines := [x for x in map(clean, lines) if x]:
            out += [[v, title(name, lang), .6], *[[v, x, .7] for x in lines]]
            out[-1][2] = 1.2
    return [*[x for x in out if x[1]][:LIMIT], [v, WORDS[lang][1], .3]] if len(out) > 1 else []


def speak(lines: list, to: Path) -> int:
    """-> how many seconds it lasts; 0 = it didn't work."""
    with TALKING:
        if W.psutil.virtual_memory().available < 2e9:
            for m in models.have() or []:          # the AI has done its work, so its memory can go to the voice
                if m.get("in_use"):
                    try:
                        models.ask("/api/generate", {"model": m["name"], "keep_alive": 0}, wait=20).close()
                    except (OSError, ValueError):
                        pass
        # exec: the English voice loads its library from there
        code, sound, err = docker("-i", "--network", "none", "--read-only", "--tmpfs", "/tmp:size=100m,exec", "--memory", "1500m", "--memory-swap", "1500m", "-v", f"{DIR / 'programs'}:/programs:ro", "-v", f"{DIR / 'voices'}:/voices:ro",
                                  "-v", f"{HERE / 'speak.py'}:/speak.py:ro", IMAGE, "python", "-B", "/speak.py", data=json.dumps({"lines": lines}).encode())
        m = re.search(r"^seconds (\d+)$", err, re.M)
        if code or not m or not sound.startswith(b"OggS"):
            print("voice:", code, err[-1500:], flush=True)
            return 0
        to.parent.mkdir(exist_ok=True)
        tmp = to.with_suffix(".part")
        tmp.write_bytes(sound)
        tmp.chmod(0o600)
        tmp.replace(to)
        return max(1, int(m[1]))


def make(topics: list, d: dict, to: Path, ask) -> dict:
    """topics = [{title, lang, text}], lang "" = the AI made nothing of it, so the text is the headlines of the stations.
    The voice says what the text says: as it is when that's in the spoken language already, else translated by the AI. ask(question) = its answer.
    -> {secs, bad, note, took} for the dashboard."""
    lang, t0 = d["speak"], time.time()
    if not ready(d):
        return {"secs": 0, "bad": "The voice isn't here yet, so this one is text only."}
    say, lost = [], []
    for t in topics:
        lines = sentences(t["text"], lang) if t["lang"] in (lang, "") else []
        if not lines:
            try:
                own = "\n".join(x for x in (clean(y.lstrip("• ")) for y in t["text"].splitlines()) if x)
                lines = sentences(ask(f"{TRANSLATE[lang]}\n\n{own}"), lang)
            except (OSError, ValueError, KeyError) as e:
                print("voice:", type(e).__name__, e, flush=True)
        if lines:
            say.append((t["title"], lines))
        else:
            lost.append(t["title"])
    note = f"Not read out: {', '.join(lost)}. The AI couldn't put it into {lang}." + (" A bigger model does better." if len(lost) > 1 else "") if lost else ""
    lines = script(say, d)
    if not lines:
        return {"secs": 0, "bad": note or "There was nothing to read out."}
    secs = speak(lines, to)
    return {"secs": secs, "bad": "" if secs else "The voice didn't work this time, so this one is text only.", "note": note, "took": round(time.time() - t0)}


def sample(d: dict, to: Path) -> bool:
    """So you can hear the voice before the first morning."""
    lines = script([("", ["x"])], d)
    return bool(speak([lines[0], lines[-1]], to))
