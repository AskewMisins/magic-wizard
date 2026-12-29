"""The wishlist runs inside the server watch, with a Telegram bot of its own or with the same one. Here it's put next to it."""
import json
import shutil

from engine import common as C
from engine.runner import root_script


def check(plan):
    added = any(b.get("token") for b in C.read_json(C.WORK / "watch/bots.json", {}).get("bots", {}).values())        # on the dashboard
    if not plan.setting("watch", "WATCH_TOKEN") and not added:
        yield "", "The wishlist works with Telegram. Give the server watch a Telegram bot, or leave the wishlist out."
    elif plan.setting("wishlist", "WISH_OWN") == "true":
        token = plan.setting("wishlist", "WISH_TOKEN")
        if not token:
            yield "WISH_TOKEN", "Wishlist: paste the token of the second bot, or switch the second bot off."
        elif token == plan.setting("watch", "WATCH_TOKEN"):
            yield "WISH_TOKEN", "Wishlist: this is the token of the server watch. Make a second bot, or switch the second bot off."


def after(app):
    d = C.WORK / "watch"
    own = app.env["WISH_TOKEN"] if app.env["WISH_OWN"] == "true" else ""
    if not app.env["JELLYFIN_API_KEY"]:
        app.note("The wishlist can't look anything up yet, because it has no key for Jellyfin. Set up Jellyfin first, then run the wizard again.")
    if own != C.read_json(d / "wishes-settings.json", {}).get("token", own):
        b = C.read_json(d / "bots.json", {})                # another choice here counts for more than an older one on the dashboard
        b.pop("wishlist", None)
        C.write_private(d / "bots.json", json.dumps(b, indent=1))
    if not (d / "wishes.json").exists():
        C.write_private(d / "wishes.json", "{}")            # the backup wants to find it
    shutil.copy2(app.stack / "src/wishes.py", d / "wishes.py")
    C.write_private(d / "wishes-settings.json", json.dumps({"jellyfin": app.env["JELLYFIN_LOCAL"], "address": app.env["JELLYFIN_ADDRESS"], "key": app.env["JELLYFIN_API_KEY"],
                                                              "token": own, "all": app.env["WISH_ALL"] == "true"}))
    root_script("systemctl restart homelab-watch.service")
    if own:
        app.note("Open your wishlist bot in Telegram once and press Start. Before that it can't send you anything.")
    app.note(f"Give family or friends the name of your {'wishlist' if own else 'Telegram'} bot. When somebody writes to it for the first time, you get a message with Allow and No. They only reach the wishlist, nothing else on this server. Who may what is on the dashboard, under People.")


def off(job):
    for n in ("wishes.py", "wishes-settings.json"):
        (C.WORK / "watch" / n).unlink(missing_ok=True)
    root_script("systemctl try-restart homelab-watch.service")
