"""Which AI model fits next to the picked apps. The sums are in the server watch's fits.py, because the dashboard needs them too."""
from __future__ import annotations

from . import common as C
from . import system as S
from .modules import _load

fits = _load("fits", C.ROOT / "modules/watch/src/fits.py")


def room(plan) -> dict:
    """plan: the picked apps, with what they can use themselves."""
    g = S.gpu_state()
    mine = [i for i in plan.install if any(s["type"] == "model" for s in plan.cat.modules[i].get("settings") or [])]
    on_card = g["kind"] == "nvidia" and any(plan.gpu(i) == "nvidia" for i in mine or plan.install)
    rest = [plan.cat.modules[i] for i in plan.install if i not in mine]
    return fits.room(S.ram_mb(), sum(m.get("ram_mb", 0) for m in rest), S.card_mb() if on_card else 0,
                     sum(m.get("gpu_mb", 0) for m in rest if plan.gpu(m.id) == "nvidia"), unknown=on_card and not g["driver"])


def panel(plan) -> dict:
    """What the setup page shows."""
    r = room(plan)
    return {"auto": fits.recommend(r), "why": fits.why(r), "list": fits.table(r)}


def one(plan, name: str) -> dict:
    """Any other model: how big, and does it fit?"""
    size, bad = fits.look_up(name)
    if bad:
        return {"ok": False, "text": bad}
    fit, says = fits.judge(size, room(plan))
    return {"ok": True, "name": fits.clean(name), "gb": size, "need": fits.need(size), "fit": fit, "says": says}


def warnings(plan, name: str, title: str, where: str) -> list[str]:
    if not name:
        return []
    r = one(plan, name)
    if not r["ok"]:
        return [f"{title}: {r['text']}"]
    out = []
    if r["fit"] in ("heavy", "no"):
        out.append(f"{title}, model {name}: {r['says']}")
    try:
        free = S.free_bytes(where) / 1e9
    except OSError:
        return out
    if r["gb"] + 5 > free and not plan.has_model(name):
        out.append(f"!{title}: the model {name} is a download of {r['gb']:.0f} GB, and there's only {free:.0f} GB free in {where}. Pick a smaller one, or another drive for the apps' own data.")
    return out
