"""The morning news runs inside the server watch. Here it's put next to it."""
import json
import shutil

from engine import common as C
from engine.runner import root_script


def after(app):
    d = C.WORK / "watch"
    for f in (app.stack / "src").glob("*.py"):
        shutil.copy2(f, d / f.name)
    new = {"at": app.env["NEWS_AT"], "lang": app.env["NEWS_LANG"], "voice": app.env["NEWS_VOICE"] == "true"}
    old = C.read_json(d / "news.json", {})
    was = {"voice": False, **(old.get("wizard") or {})}
    if old.get("wizard") != new:                         # another choice here counts for more than an older one on the dashboard; what wasn't changed here stays as it is there
        C.write_private(d / "news.json", json.dumps({**old, **{k: v for k, v in new.items() if was.get(k) != v}, "wizard": new}, indent=1, ensure_ascii=False))
    root_script("systemctl restart homelab-watch.service")
    app.note(f"The morning news comes at {new['at']}. Choose your topics on the dashboard, under Morning news. There's a button to make one right now.")
    if new["voice"]:
        app.note("The voice for the morning news is coming in now, in the background. It speaks English; another language is on the dashboard, under Morning news.")


def off(job):
    for f in ("news.py", "news_more.py", "voice.py", "voice_list.py", "speak.py"):
        (C.WORK / "watch" / f).unlink(missing_ok=True)
    shutil.rmtree(C.WORK / "watch/voice", ignore_errors=True)        # the downloaded voices
    root_script("systemctl try-restart homelab-watch.service")
