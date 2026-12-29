"""The Telegram bots: which there are, and what each of them does. All of it can be changed on the dashboard, without the wizard.

A bot is a token plus a list of switches (CAN). Bots typed in the wizard stay in the wizard's settings; bots.json holds the ones added on the
dashboard, and every switch that was changed there. Commands and warnings only ever go to the owner. The wishlist is the only part other people
reach, and it lives in one bot at a time.
"""
from __future__ import annotations

import json
import re
import secrets
import threading
import time
import traceback
import urllib.error
from pathlib import Path

W = None
FILE = Path(__file__).resolve().parent / "bots.json"
LOCK = threading.RLock()

# switch, what it's called on the dashboard, what Telegram's menu says. The app it needs, if any, is in NEEDS.
COMMANDS = [["status", "📊 How is the server doing", "How is the server doing?"], ["problems", "⚠️ What's wrong right now", "What's wrong right now"],
            ["docker", "🐳 Every app: running or not", "Every app: running or not"], ["restart", "🔁 Restart an app, Docker or the computer", "Restart an app, Docker or the computer"],
            ["temps", "🌡 Temperatures", "How warm is everything?"], ["drives", "💾 Drives: room and health", "Drives: room and health"],
            ["backup", "🛟 The backup, and one right now", "The last backup, or make one now"], ["updates", "⬆️ Updates for the apps", "Which apps have an update?"],
            ["cams", "📷 A picture from a camera", "A picture from a camera"], ["sorted", "🗂 Last sorted from the drop folder", "Last sorted from the drop folder"],
            ["links", "🔗 Links to every app", "Open an app"], ["warnings", "📜 Warnings of the last days", "What went wrong lately"], ["news", "📰 The news, summed up", "The news of today, summed up"]]
MESSAGES = [["m:apps", "An app or Docker stops"], ["m:drives", "A drive is gone, full or failing"], ["m:heat", "Something gets too hot"], ["m:net", "The internet or Tailscale was gone"],
            ["m:backup", "The nightly backup didn't work"], ["m:power", "The server was off or restarted"], ["m:updates", "An update waits for you, or went wrong"],
            ["m:drop", "The drop folder needs you"], ["m:virus", "A virus was found"], ["m:morning", "Good morning: how everything is, every day at 8"], ["m:news", "The morning news"]]
NEEDS = {"backup": "backup", "m:backup": "backup", "cams": "frigate", "sorted": "sorter", "m:drop": "sorter", "m:virus": "clamav", "news": "news", "m:news": "news"}
ALL = [x[0] for x in COMMANDS + MESSAGES]
USUAL = [x for x in ALL if x != "m:morning"]
JOBS = {"server": USUAL, "warnings": [x for x in USUAL if x.startswith("m:")], "wishlist": [], "empty": []}

NAMES: dict[str, str] = {}                       # number → @name, as Telegram told
TROUBLE: dict[str, str] = {}
LISTENING: dict[str, str] = {}
NEW: dict = {}                                   # the one being connected right now


class Oops(Exception):
    """A sentence for the owner."""


def start(watch):
    global W
    W = watch
    if not W.OWNER:
        W.OWNER = int(saved().get("owner") or 0)
    sync()


# ── what there is ──
def saved(strict: bool = False) -> dict:
    try:
        d = json.loads(FILE.read_text())
        if not isinstance(d, dict) or not isinstance(d.get("bots", {}), dict):
            raise ValueError
    except FileNotFoundError:
        d = {}
    except (OSError, ValueError):
        if strict:                               # changing it now would throw the bots in it away
            raise Oops("The file with the bots (bots.json) can't be read, so I leave it alone.")
        d = {}
    return {"wishlist": "", "owner": 0, **d, "bots": {k: v for k, v in d.get("bots", {}).items() if isinstance(v, dict)}}


def _save(d: dict):
    tmp = FILE.with_suffix(".tmp")
    tmp.touch(0o600)
    tmp.chmod(0o600)
    tmp.write_text(json.dumps(d, indent=1, ensure_ascii=False))
    tmp.replace(FILE)


def number(token: str) -> str:
    return token.split(":")[0]


def every() -> dict[str, dict]:
    """number → its token and switches. The server watch's own bot first, then the ones from the dashboard, then the wizard's wishlist bot."""
    d, out = saved(), {}

    def put(token, usual, wizard):
        n = number(token)
        if token and n not in out:
            b = d["bots"].get(n, {})
            can = b.get("can")
            out[n] = {"token": token, "wizard": wizard, "can": [x for x in ALL if x in (can if isinstance(can, list) else usual)], "name": NAMES.get(n) or b.get("name") or ""}
    first, wish = W.CFG.get("token") or "", W.wishes.token() if W.wishes else ""
    put(first, USUAL, True)
    for n, b in d["bots"].items():
        if n != number(wish) and b.get("token"):
            put(str(b["token"]), [], False)
    put(wish, [], True)
    return out


def wish() -> str:
    """The number of the bot the wishlist lives in."""
    if not W.wishes:
        return ""
    bs, n = every(), saved()["wishlist"]
    if n in bs:
        return n
    own = number(W.wishes.token())
    return own if own in bs else next(iter(bs), "")


def main() -> str:
    """The bot for what isn't about one switch, like the answer to a button on the dashboard."""
    bs = every()
    return next((n for n, b in bs.items() if b["can"]), next(iter(bs), ""))


def token(n: str) -> str:
    return every().get(n, {}).get("token", "")


def can(n: str, what: str) -> bool:
    return what in every().get(n, {}).get("can", [])


def which(kind: str) -> list[str]:
    """Which bots bring this kind of message?"""
    return [n for n, b in every().items() if f"m:{kind}" in b["can"]] if kind else [x for x in [main()] if x]


def fits(what: str) -> bool:
    return what not in NEEDS or any(a["id"] == NEEDS[what] for a in W.manifest()["apps"])


# ── listening ──
def sync():
    """Every bot gets somebody who listens to it."""
    with LOCK:
        for n, b in every().items():
            if n not in LISTENING:
                LISTENING[n] = b["token"]
                threading.Thread(target=listen, args=(n, b["token"]), daemon=True).start()


def menu(n: str):
    """The list behind Telegram's Menu button: only what this bot does."""
    base, here = W.base(token(n)), n == wish()
    mine = [{"command": c, "description": d} for c, _, d in COMMANDS if can(n, c) and fits(c)]
    W.tg("setMyCommands", bot=base, commands=W.wishes.COMMANDS if here else [])           # what everybody else sees
    if W.OWNER:
        try:
            W.tg("setMyCommands", bot=base, commands=[*mine, *([*W.wishes.COMMANDS, W.wishes.PEOPLE] if here else [])], scope={"type": "chat", "chat_id": W.OWNER})
        except urllib.error.HTTPError:                                                    # the owner hasn't opened this bot yet
            pass


def listen(n: str, tok: str):
    """Hands every message and every pressed button of one bot on, until the bot is taken away."""
    pos, named, base = 0, False, W.base(tok)
    try:
        while token(n) == tok:
            try:
                if not named:
                    NAMES[n] = "@" + W.tg("getMe", bot=base)["username"]
                    try:
                        menu(n)
                    except urllib.error.HTTPError:             # only the list of commands; answering matters more
                        pass
                    named = True
                for u in W.tg("getUpdates", wait=70, bot=base, offset=pos, timeout=50, allowed_updates=["message", "callback_query"]):
                    pos = u["update_id"] + 1
                    if token(n) == tok:
                        W.update(u, pos, n)
                TROUBLE.pop(n, None)
            except Exception as e:
                if isinstance(e, urllib.error.HTTPError) and e.code in (401, 404, 409):
                    TROUBLE[n] = "Another program uses this bot too. Every program needs its own bot." if e.code == 409 else "Telegram doesn't know this bot any more. Was its token changed at @BotFather?"
                elif not isinstance(e, (OSError, ValueError, KeyError)):
                    traceback.print_exc()
                time.sleep(20)
    finally:
        with LOCK:
            LISTENING.pop(n, None)
            TROUBLE.pop(n, None)
        sync()                                                 # it may have a new token


# ── the dashboard ──
def public() -> dict:
    """For the page. Never with a token in it."""
    bs, w = every(), wish()
    return {"bots": [{"id": n, "name": b["name"] or "a bot that doesn't answer yet", "link": f"https://t.me/{b['name'][1:]}" if b["name"] else "", "wizard": b["wizard"], "can": b["can"], "wish": n == w,
                      "trouble": TROUBLE.get(n, "")} for n, b in bs.items()],
            "commands": [x[:2] for x in COMMANDS if fits(x[0])], "messages": [x for x in MESSAGES if fits(x[0])], "wishlist": bool(W.wishes),
            "new": {k: NEW[k] for k in ("id", "name", "link", "text", "done") if k in NEW} if NEW else None}


def act(action: str, target: str, data) -> tuple[bool, str]:
    data = data if isinstance(data, dict) else {}
    try:
        if action == "bot-add":
            return True, add(target.strip(), str(data.get("job", "")))
        if action == "bot-stop":
            NEW.clear()
            return True, "Stopped."
        with LOCK:
            d, bs = saved(strict=True), every()
            if target not in bs:
                raise Oops("That bot isn't here any more.")
            if action == "bot-set":
                d["bots"].setdefault(target, {})["can"] = [x for x in ALL if x in (data.get("can") or [])]
                _save(d)
                text = "Saved."
            elif action == "bot-wish":
                text = move(d, target)
            elif action == "bot-remove":
                if bs[target]["wizard"]:
                    raise Oops("This bot was set in the wizard. Run the wizard to take it away, or switch off everything it does here.")
                text = f"{bs[target]['name'] or 'The bot'} is taken away. In Telegram it still exists; @BotFather can delete it."
                had = wish() == target
                d["bots"].pop(target)
                d["wishlist"] = "" if d["wishlist"] == target else d["wishlist"]
                _save(d)
                if had and wish():
                    text += told(bs[target]["token"], wish())
            else:
                raise Oops("I don't know that one.")
        threading.Thread(target=menus, daemon=True).start()
        return True, text
    except Oops as e:
        return False, str(e)


def menus():
    for n in every():
        try:
            menu(n)
        except (OSError, ValueError, KeyError):
            pass


def move(d: dict, n: str) -> str:
    """The wishlist goes to another bot. People can't be moved along: Telegram wants each of them to press Start there."""
    if not W.wishes:
        raise Oops("The wishlist isn't installed. Run the wizard to add it.")
    old = wish()
    if old == n:
        return "The wishlist is in this bot already."
    was = token(old)
    d["wishlist"] = n
    _save(d)
    return "The wishlist is in this bot now." + told(was, n)


def told(old: str, n: str) -> str:
    who, name = W.wishes.family(), every()[n]["name"]
    if not who or not name:
        return ""

    def go():
        for p in who:
            try:
                W.tg("sendMessage", bot=W.base(old), chat_id=p, text=f"👋 The wishlist has moved to another bot. Open https://t.me/{name[1:]} and press Start, then it works there.")
            except (OSError, ValueError, KeyError):
                pass
    threading.Thread(target=go, daemon=True).start()
    return f" Everybody who uses it is told to open {name} and press Start."


def add(tok: str, job: str) -> str:
    """Checks the token and waits up to 10 minutes for the owner to open the bot: that shows it's really theirs, and a bot can't write first anyway."""
    if not re.fullmatch(r"\d{5,}:[A-Za-z0-9_-]{30,}", tok):
        raise Oops("That isn't a complete token. It looks like 123456789:AAE… and comes from @BotFather.")
    if job not in JOBS or (job == "wishlist" and not W.wishes):
        raise Oops("Choose what the bot is for.")
    saved(strict=True)
    n = number(tok)
    if tok == token(n):
        raise Oops("That bot is here already.")
    if every().get(n, {}).get("wizard"):
        raise Oops("That's a bot from the wizard, with another token. Run the wizard to change its token.")
    try:
        name = W.tg("getMe", bot=W.base(tok), wait=15)["username"]
    except urllib.error.HTTPError:
        raise Oops("Telegram doesn't know this token. Copy it again from @BotFather.")
    except (OSError, ValueError, KeyError):
        raise Oops("Telegram can't be reached right now. Try again in a moment.")
    code = "me" + secrets.token_hex(8)
    NEW.clear()
    NEW.update(id=n, name="@" + name, link=f"https://t.me/{name}?start={code}", code=code, text="", done=False)
    threading.Thread(target=wait_for, args=(code, tok, job, "@" + name), daemon=True).start()
    return f"Found @{name}."


def wait_for(code: str, tok: str, job: str, name: str, minutes: float = 10):
    base, end, busy, pos = W.base(tok), time.time() + minutes * 60, 0, -20
    say = lambda text: NEW.update(text=text) if NEW.get("code") == code else None              # noqa: E731
    while time.time() < end and NEW.get("code") == code:
        try:
            us = W.tg("getUpdates", wait=40, bot=base, offset=pos, timeout=20, allowed_updates=["message", "callback_query"])
            busy = 0
        except urllib.error.HTTPError as e:
            busy += e.code == 409
            if busy > 12:                                      # a minute: longer than an old question of our own can still be open
                return say("Another program uses this bot already. Make a new one at @BotFather; every program needs its own.")
            time.sleep(5)
            continue
        except (OSError, ValueError, KeyError):
            time.sleep(5)
            continue
        for u in us:
            pos = u["update_id"] + 1
            m = u.get("message") or {}
            if code not in (m.get("text") or "") or (m.get("chat") or {}).get("type") != "private":
                continue
            who = m["from"]["id"]
            if W.OWNER and who != W.OWNER:
                say("Somebody else's Telegram opened that link. Open it with your own.")
                continue
            try:
                W.tg("getUpdates", bot=base, offset=pos, timeout=0, limit=1)                   # dealt with
            except (OSError, ValueError, KeyError):
                pass
            return connected(code, tok, job, name, who)
    say("Nothing came in for 10 minutes, so I stopped waiting. Press Add a bot to try again.")


def connected(code: str, tok: str, job: str, name: str, who: int):
    n = number(tok)
    with LOCK:
        if NEW.get("code") != code:                            # stopped in the meantime
            return
        try:
            d = saved(strict=True)
        except Oops as e:
            NEW.update(text=str(e))
            return
        if not W.OWNER:
            d["owner"] = W.OWNER = who
        d["bots"][n] = {"token": tok, "name": name, "can": JOBS[job]}
        NAMES[n] = name
        _save(d)
        if job == "wishlist":
            move(d, n)
        NEW.update(done=True)
    sync()
    try:
        W.tg("sendMessage", bot=W.base(tok), chat_id=W.OWNER, text="✅ This bot is connected to your server. " + (
            "Send me the name of a movie, show, song or album." if job == "wishlist" else "What it does is chosen on the dashboard, under Telegram bots." if job == "empty" else
            "I write when something needs you." if job == "warnings" else "I write when something needs you. /help shows what else I can do."))
    except (OSError, ValueError, KeyError):
        pass
