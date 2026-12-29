"""The same questions in the terminal, for a computer without a browser. Also runs from a file with answers, for tests."""
from __future__ import annotations

import getpass
import json
import sys
import textwrap
import time
from pathlib import Path

from . import common as C
from . import find, fit, host
from . import system as S
from .install import Job
from .modules import CATEGORIES, Catalog
from .plan import best_gpu
from .runner import Failed
from .web import Session, telegram_check, telegram_owner


def out(text=""):
    for para in str(text).split("\n"):
        print(textwrap.fill(para, 96) if para else "")


def ask(q: str, default: str = "") -> str:
    a = input(f"{q}{f' [{default}]' if default else ''}: ").strip()
    return a or default


def yes(q: str, default: bool = True) -> bool:
    a = input(f"{q} [{'Y/n' if default else 'y/N'}]: ").strip().lower()
    return default if not a else a[0] in "yj1"


def pick(q: str, options: list[tuple[str, str]], default: str) -> str:
    out(q)
    for n, (v, t) in enumerate(options, 1):
        print(f"  {n}. {t}{'  ← now' if v == default else ''}")
    while True:
        a = input("Number: ").strip()
        if not a:
            return default
        if a.isdigit() and 0 < int(a) <= len(options):
            return options[int(a) - 1][0]


def questions(s: Session):
    a, cat = s.answers, s.cat
    out(f"\nServer setup{'  (' + cat.pack + ')' if cat.pack else ''}\n")
    out("Everything you type stays on this computer. Nothing changes until you say yes at the end. Press Enter to keep what's between [ ].\n")
    there = [c["name"] for c in s.look["containers"] if not c["ours"]]
    if there:
        out(f"⚠ This computer already runs apps that this wizard didn't make: {', '.join(there[:12])}{' and more' if len(there) > 12 else ''}. They are left alone, "
            "and the wizard won't install a second one of the same app next to them. Is this a server you already use every day? Then a spare computer is a better place for this.\n")
    # apps
    while True:
        ids, n = [], 0
        for c, title in CATEGORIES:
            ms = sorted((m for m in cat.modules.values() if m.get("category") == c), key=lambda m: m.get("order", 50))
            if ms:
                print(f"\n{title}")
            for m in ms:
                n += 1
                ids.append(m.id)
                mode = a["apps"].get(m.id, {}).get("mode", "none")
                print(f"  {n:2}. [{'x' if mode == 'install' else 'o' if mode == 'self' else ' '}] {m.title}: {m.get('tagline')}")
        x = input("\nType numbers to switch apps on or off, 'm' and a number for one you install yourself, or Enter to go on: ").strip().lower()
        if not x:
            break
        mine = x.startswith("m")
        for num in x.lstrip("m").replace(",", " ").split():
            if num.isdigit() and 0 < int(num) <= len(ids):
                i = ids[int(num) - 1]
                m, app = cat.modules[i], a["apps"].setdefault(i, {})
                if mine:
                    out(f"\nInstall {m.title} yourself from {m.get('site')}")
                    r = find.find(m)
                    out(r["text"])
                    app.update(mode="self", self_url=ask("Its address", r["url"] or app.get("self_url", "")) if m.get("ports") else "")
                else:
                    app["mode"] = "none" if app.get("mode") in ("install", "self") else "install"
                    app.setdefault("gpu", best_gpu(m, s.look))
    p = s.plan()
    a["apps"] = p.apps
    out()
    a["reach"]["lan"] = yes("May devices on your home network open the apps?", a["reach"].get("lan", True))
    a["reach"]["tailscale"] = yes("Reach it from anywhere with Tailscale (free, private, recommended)?", a["reach"].get("tailscale", True))
    g = s.look["gpu"]
    if g["kind"] != "cpu":
        for i in p.install:
            m = cat.modules[i]
            if g["kind"] in (m.get("gpu") or {}):
                a["apps"][i]["gpu"] = pick(f"\n{m.title} runs on:", [(g["kind"], f"{g['name']}: {m.get('gpu')[g['kind']].get('note', '')}"), ("cpu", "Processor")],
                                           a["apps"][i].get("gpu") or g["kind"])
    # places
    out("\nDrives:")
    for d in [x for x in s.look["drives"] if not x["mount"] and x["uuid"]]:
        now = f"open for now at {d['open']}, but gone after a restart" if d["open"] else "not in use yet"
        if yes(f"  {d['label'] or d['model'] or d['dev']} ({d['size'] / 1e9:.0f} GB) is {now}. Connect it? Everything on it stays", d["good"]):
            try:
                print(f"  connected: {host.connect_drive(d['uuid'])}")
            except Failed as e:
                out(f"  {e}")
    s.look["drives"] = S.drives()
    ready = [d for d in s.look["drives"] if d["mount"]]
    for d in ready:
        print(f"  {d['mount']}  ({d['kind']}, {d['free'] / 1e9:.0f} GB free)")
    a["folders"]["_main"] = ask("Where should your files go", a["folders"]["_main"])
    for k in [*p.used_dirs(), "appdata"]:
        cur = a["folders"].get(k) or (p.appdata if k == "appdata" else f"{a['folders']['_main']}/{cat.folders[k]['name']}")
        a["folders"][k] = ask(f"  {cat.folders[k]['label']}", cur)
    # details
    typed = {}
    if any(cat.modules[i].get("account") for i in p.install):
        out("\nYour login for the apps:")
        a["owner"]["name"] = ask("  Login name", a["owner"].get("name", ""))
        a["owner"]["email"] = ask("  E-mail address (optional, nothing is sent to it)", a["owner"].get("email", ""))
        if s.been_here():
            out("  Use the same password as last time. It isn't kept here, so the wizard needs it again. Apps you already have keep their own password.")
        typed["owner.password"] = getpass.getpass("  Password, at least 12 characters (hidden; Enter keeps a saved one): ") or s.secrets.get("owner.password", "")
        while not s.been_here() and typed["owner.password"] != s.secrets.get("owner.password", "") and getpass.getpass("  The same once more: ") != typed["owner.password"]:
            out("  Those two aren't the same.")
            typed["owner.password"] = getpass.getpass("  Password, at least 12 characters (hidden): ")
    for i in p.install:
        m = cat.modules[i]
        for d in m.get("settings") or []:
            if d.get("advanced") or d["type"] in ("generated", "made") or not p._shown(i, d):
                continue
            st = a["apps"][i].setdefault("settings", {})
            label = f"{m.title}: {d['label']}"
            if d["type"] == "telegram_id" and not (typed.get(f"{i}.{d['token']}") or p.setting(i, d["token"])):
                continue                                    # no bot, so nobody to listen to
            if d.get("help"):
                out(f"\n{d['help']}")
            if d["type"] == "model":
                r = fit.panel(p)
                out(r["why"])
                rows = [("auto", f"The one that fits this computer: {r['auto'] or 'none, there is too little memory'}")]
                rows += [(x["name"], f"{x['label']}: {x['name']}, {x['gb']} GB. {x['says']}") for x in r["list"] if x["fit"] != "no"]
                st[d["key"]] = pick(label, [*rows, ("other", "Another one, by its name at ollama.com/library"), ("", "None now, I'll pick one later")], st.get(d["key"], "auto"))
                while st[d["key"]] == "other":
                    x = fit.one(p, ask("  Name of the model", "qwen3:32b"))
                    out(x["text"] if not x["ok"] else f"{x['name']}: a download of {x['gb']} GB. {x['says']}")
                    if x["ok"] and yes("  Use this one?", x["fit"] in ("good", "tight", "slow")):
                        st[d["key"]] = x["name"]
                    elif not yes("  Try another name?"):
                        st[d["key"]] = "auto"
            elif d["type"] == "choice":
                st[d["key"]] = pick(label, [tuple(x) for x in d["choices"]], str(p.setting(i, d["key"])))
            elif d["type"] == "bool":
                st[d["key"]] = "true" if yes(label, p.setting(i, d["key"]) == "true") else "false"
            elif d["type"] == "list":
                rows = st.setdefault(d["key"], [])
                while yes(f"{label}: {len(rows)} so far. Add a {d['one']}?", not rows):
                    r = {"id": f"r{int(time.time() * 1000):x}"}
                    for f in d["fields"]:
                        if f.get("when") and not all(r.get(k) in v for k, v in f["when"].items()):
                            continue
                        if f["type"] == "secret":
                            typed[f"{i}.{d['key']}.{r['id']}.{f['key']}"] = getpass.getpass(f"  {f['label']} (hidden): ")
                        elif f["type"] == "choice":
                            r[f["key"]] = pick(f"  {f['label']}", [tuple(x) for x in f["choices"]], f.get("default", ""))
                        else:
                            r[f["key"]] = ask(f"  {f['label']}", f.get("default", ""))
                    rows.append(r)
            elif d["type"] == "telegram_id":
                token = typed.get(f"{i}.{d['token']}") or p.setting(i, d["token"])
                while token and (not st.get(d["key"]) or yes(f"{label}: connect again?", False)):
                    try:
                        r = telegram_owner(token)
                        input(f"\nOpen {r['link']} in Telegram, press Start, and then press Enter here. ")
                        w = telegram_owner(token, r["code"])
                    except Failed as e:
                        w = {}
                        out(e)
                    if w.get("id"):
                        st[d["key"]] = w["id"]
                        out(f"Connected: {w['name']}")
                        break
                    if not yes("Nothing came in. Try again?"):
                        break
            elif d["type"] in ("secret", "telegram_token"):
                while True:
                    v = getpass.getpass(f"{label} (hidden; Enter keeps a saved one): ")
                    if v and d["type"] == "telegram_token":
                        r = telegram_check(v)
                        out(r["text"])
                        if not r["ok"] and yes("Type it again?"):
                            continue
                    break
                if v:
                    typed[f"{i}.{d['key']}"] = v
            else:
                st[d["key"]] = ask(label, str(p.setting(i, d["key"])))
            s.save(a, typed)
            p = s.plan()
    s.save(a, typed)


def command(c: dict):
    out(f"\n{c['title']}\n{c['does']}")
    print(f"\n    {c['cmd']}\n")
    out(f"You should see: {c['see']}")


def last_card(s: Session, c: dict, quiet: bool):
    """What still deserves attention when all is done, like the first backup."""
    print(f"\n── {c['title']} ──")
    for x in c["lines"]:
        out(x)
    if c.get("button") and not quiet and yes(f"\n{c['button']}?"):
        out(c["busy"].replace("page", "window"))
        s.job.press(c["id"]).join()
        c = s.job.cards[c["id"]]
        out(("✓ " if c["state"] == "ok" else "✗ ") + c["text"])
    if c.get("command") and c["state"] != "ok":
        command(c["command"])
    a = c.get("away")
    if a:
        out(f"\n{a['title']}\n{a['text']}")
        for n, x in enumerate(a["steps"], 1):
            out(f"  {n}. {x}")
        out("⚠ " + a["warn"])
        if a.get("command"):
            command(a["command"])


def other_way(s: Session) -> bool:
    """An add-on pack can bring another way to begin, like a restore. True when it's on its way."""
    if s.job and s.job.way:                      # stopped halfway, or the computer was restarted in between
        w = s.cat.ways[s.job.way]
        out(f"\n{w.TITLE}: it stopped halfway. This is done already:")
        for st in s.job.steps:
            if st["status"] in ("ok", "skip"):
                print(f"✓ {st['title']}")
        if yes("Go on where it was?"):
            s.again()
            return True
        wid = s.job.way
    elif s.cat.ways:
        wid = pick("\nWhat do you want to do?", [("", "Set up a server: pick apps")] + [(k, f"{w.TITLE}. {w.TEXT}") for k, w in s.cat.ways.items()], "")
    else:
        return False
    if not wid:
        return False
    fields = next(w for w in s.info()["ways"] if w["id"] == wid)["fields"]
    v = {f["key"]: f["default"] for f in fields}
    while True:
        out()
        for f in fields:
            if f.get("help"):
                out(f"\n{f['help']}")
            k = f["key"]
            v[k] = yes(f["label"], v[k]) if f["type"] == "bool" else pick(f["label"], [tuple(c) for c in f["choices"]], v[k]) if f["type"] == "choice" else ask(f["label"], v[k])
        if not yes("\nStart it now?"):
            out("Nothing was changed.")
            raise SystemExit(0)
        r = s.way(wid, v)
        if r["ok"]:
            return True
        for e in r["errors"]:
            out(f"✗ {e['text']}")


def run(cat: Catalog, answers_file: str = "") -> int:
    s = Session(cat)
    if not answers_file and other_way(s):
        return follow(s, "")
    if answers_file:                      # {"answers": {...}, "secrets": {...}}
        data = json.loads(Path(answers_file).read_text())
        mine = data.get("answers") or {}
        if "apps" in mine:                              # exactly these apps, not the usual ones on top
            s.answers["apps"] = {}
        s.save(C.deep_merge(s.answers, mine), data.get("secrets") or {})
    else:
        if not s.cat.ways and not s.been_here() and not s.answers.get("from_backup") and yes("\nDo you have a backup of an earlier server, made by this wizard?", False):
            while True:
                f = ask("Backup file (homelab-DATE.tar.zst)", s.from_backup("")["found"] or "")
                try:
                    out(f"Filled in from your backup of {s.from_backup(f)['made']}. Go through the questions; look at the folders if this computer has other drives.")
                    break
                except Failed as e:
                    out(f"✗ {e}")
        questions(s)
    while True:
        info = s.summary()
        for w in info["warnings"]:
            out(f"⚠ {w.lstrip('!')}")
        if not info["errors"] and not any(w.startswith("!") for w in info["warnings"]):
            break
        for e in info["errors"]:
            out(f"✗ {e['text']}")
        if answers_file:
            return 2
        input("\nPress Enter to go through the questions again (your answers are kept). ")
        questions(s)
    out("\nReady to install: " + ", ".join(x["title"] for x in info["apps"] if x["mode"] == "install"))
    for f in info["folders"]:
        print(f"  {f['label']}: {f['path']}")
    if not answers_file and not yes("\nInstall it now?"):
        out("Nothing was changed. Your answers are kept for next time.")
        return 0
    s.install()
    return follow(s, answers_file)


def _as_installed(cat: Catalog) -> tuple[Session, list[str]]:
    """The choices of the last installation, not what somebody ticked later without installing it. And what stands in the way of doing that again."""
    s, was = Session(cat), C.read_json(C.INSTALLED, {})
    if not was.get("answers"):
        return s, ["Start the wizard once and press Install, so it knows what's on this server."]
    s.answers, s.secrets = was["answers"], {}
    for i in was["ids"]:                                  # thrown away by hand
        if not (C.STACKS / i / ".on").exists():
            C.LEAVE_OFF.add(i)
    info = s.summary()
    bad = [e["text"] for e in info["errors"]] + [w[1:] for w in info["warnings"] if w.startswith("!")]
    bad += [f"{x['title']} has to be added, and it needs your password for that. Start the new wizard yourself." for x in info["apps"]
            if x["mode"] == "install" and x["id"] not in was["ids"] and cat.modules[x["id"]].get("account")]
    return s, bad


def can_update(cat: Catalog) -> int:
    """For an update, before anything changes: can this version go over the old one without a question? Answers in one line of JSON."""
    try:
        bad = _as_installed(cat)[1]
    except Exception as e:
        bad = [f"It stopped: {e}."]
    print(json.dumps({"version": C.VERSION, "errors": bad}))
    return 2 if bad else 0


def update(cat: Catalog) -> int:
    s, bad = _as_installed(cat)
    for x in bad:
        print(f"✗ {x}")
    if bad:
        return 2
    s.job = Job(cat, json.loads(json.dumps(s.answers)), {})
    s.job.start()
    return follow(s, "-")


def follow(s: Session, answers_file: str) -> int:
    cat, last = s.cat, {}
    while True:
        busy = s.job.state == "running"
        for st in s.job.steps:
            now = (st["status"], st["text"], (st["link"] or {}).get("url"))
            if st["status"] != "wait" and last.get(st["id"]) != now:
                last[st["id"]] = now
                mark = {"run": "…", "ok": "✓", "skip": "–", "fail": "✗", "pause": "!"}[st["status"]]
                print(f"{mark} {st['title']}" + (f": {st['text']}" if st["text"] else ""), flush=True)
                if st["link"]:
                    print(f"   {st['link']['label']}: {st['link']['url']}", flush=True)
        if not busy:
            break
        time.sleep(1)
    job = s.job.public()
    if job["message"]:
        out("\n" + job["message"])
    if job["links"]:
        out("\nYour apps:")
        for x in job["links"]:
            print(f"  {x['title']:22} {x['url']}")
    if job["state"] != "paused" and job["notes"]:
        out("\nGood to know:")
        for i, ns in job["notes"].items():
            for n in ns:
                out(f"  {cat.modules[i].title + ': ' if i in cat.modules else ''}{n}")
    for c in job["cards"] if not C.UPDATING else []:
        last_card(s, c, bool(answers_file))
    if job["state"] == "done" and any(x["id"] == "handoff" for x in job["steps"]):
        out(f"\nDone. A description of this server is in {C.WORK}/SERVER.md")
    return {"done": 0, "paused": 3}.get(job["state"], 1)


if __name__ == "__main__":
    sys.exit(run(Catalog()))
