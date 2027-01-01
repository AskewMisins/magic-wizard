"""Which AI model fits this computer. Only sums, no settings: the wizard uses it before anything is installed, the dashboard afterwards.

Everything is in GB of 1000 million bytes, like the download sizes. A model needs its own size in memory plus some room to think in.
"""
from __future__ import annotations

import json
import re
import urllib.error
import urllib.request

# name at ollama.com, how we call it, billions of parameters, GB to download, what it's like. Sizes read from Ollama's own list on 25 Dec 2026.
LIST = [
    ("qwen3:0.6b", "Tiny", 0.6, 0.5, "Quick on anything, but often wrong. Fine for trying it out."),
    ("qwen3:1.7b", "Small", 1.7, 1.4, "For computers with little memory. Simple questions and short texts."),
    ("qwen3:4b-instruct", "Medium", 4, 2.5, "Steady and quick. Good summaries, reasonable answers."),
    ("qwen3.5:4b", "Medium, sees pictures", 4, 3.4, "Can also describe a photo you give it."),
    ("qwen3:8b", "Large", 8, 5.2, "Clearly better answers than Medium."),
    ("qwen3.5:9b", "Large, sees pictures", 9, 6.6, "Can also describe a photo you give it."),
    ("qwen3:14b", "Extra large", 14, 9.3, "For a graphics card with 12 GB or more."),
    ("gpt-oss:20b", "Big thinker", 20, 13.8, "Thinks before it answers. For a graphics card with 16 GB or more."),
    ("qwen3:30b-instruct", "Very big", 30, 18.6, "For a graphics card with 24 GB."),
    ("qwen3.6:35b", "Very big, sees pictures", 35, 22.6, "For a graphics card with 32 GB."),
    ("gpt-oss:120b", "Huge", 120, 65.4, "For a workstation with 80 GB or more on its graphics cards."),
    ("qwen3:235b", "Enormous", 235, 142.2, "For a server with several very expensive graphics cards."),
    ("deepseek-v3.1:671b", "Gigantic", 671, 404.5, "One of the biggest you can have at home. For a computer that costs more than a car."),
]
PICK = ["qwen3:0.6b", "qwen3:1.7b", "qwen3:4b-instruct", "qwen3:8b", "qwen3:14b", "gpt-oss:20b", "qwen3:30b-instruct", "gpt-oss:120b"]      # what's ever recommended, small to big
SLOW = "qwen3:4b-instruct"                      # without a graphics card a bigger one takes minutes for an answer
SYSTEM, CHAT = 2.0, 1.0                         # what the computer itself and the chat page keep
BARE = 1.0                                      # what the computer can't do without: with 4 GB and the chat page on, qwen3:1.7b still started
# Runs inside the box of Ollama. The power went during a download: Ollama's own notes about it (…-partial-0, -1, …) can be empty or cut off, and then every new try says EOF, for ever.
# A good note ends with }. Looks twice, because a note is empty for a blink while it's written. Throws away only that one half download, and says which.
DAMAGED = r"""cd /root/.ollama/models/blobs 2>/dev/null || exit 0
bad() { for f in sha256-*-partial-*; do [ -f "$f" ] && { tail -c 3 "$f" | grep -q "}" || echo "${f%-partial-*}"; }; done | sort -u; }
a=$(bad); [ -n "$a" ] || exit 0; sleep 2
for x in $(bad); do case "$a" in *"$x"*) rm -f "$x"-partial*; echo "$x";; esac; done"""
NAME = re.compile(r"(?!.*\.\.)[A-Za-z0-9][\w.-]*(/[\w.-]+){0,3}(:[\w.-]+)?")
HUBS = {"hf.co": "hf.co", "huggingface.co": "hf.co", "registry.ollama.ai": "registry.ollama.ai", "ollama.com": "registry.ollama.ai"}


def need(size: float) -> float:
    return round(size * 1.1 + 1, 1)


def limit(ram_mb: float) -> int:
    """The most memory, in GB, the AI may ever take from the computer itself. The rest stays for everything else."""
    g = ram_mb / 1024
    return max(4, int(g - max(6, g / 4)))


def room(ram_mb: float, apps_mb: float, card_mb: float, card_apps_mb: float, unknown: bool = False) -> dict:
    """card, ram: what's left next to the other apps. card_all, ram_all: when everything else makes room."""
    gb = lambda mb: mb * 1.048576 / 1000                               # noqa: E731
    most = limit(ram_mb) * 1.0737
    left = gb(ram_mb) - SYSTEM - CHAT
    return {"card": round(max(0, gb(card_mb) - gb(card_apps_mb)), 1), "card_all": round(gb(card_mb), 1), "ram": round(max(0, min(most, left - gb(apps_mb))), 1),
            "ram_all": round(max(0, min(most, gb(ram_mb) - BARE)), 1), "unknown": unknown}


def judge(size: float, r: dict) -> tuple[str, str]:
    """-> (good, tight, slow, heavy or no; what that means, in plain words)"""
    n = need(size)
    if n <= r["card"]:
        return "good", "Fits on your graphics card, next to your other apps. Quick answers."
    if r["unknown"]:
        return ("good", "Fits on most graphics cards.") if size <= 2.6 else ("tight", f"Needs a graphics card with about {n:.0f} GB. Yours can't be measured before its driver is installed; the dashboard tells you afterwards.")
    if n <= r["card_all"]:
        return "tight", "Fits on your graphics card, but not when your other apps use it too. Then the processor does a part, and it gets slow."
    if n <= r["card"] + r["ram"]:
        return ("slow", "Too big for the room on your graphics card, so the processor does a part. Slow answers.") if r["card_all"] else \
            ("good", "Fits in the memory. Without a graphics card, answers take a while.") if size <= 2.6 else ("slow", "Fits in the memory, but without a graphics card it's slow: minutes for one answer.")
    if n <= r["card_all"] + r["ram_all"]:
        return "heavy", "Takes almost all the memory of this computer. Your other apps can get slow or stop. Not recommended."
    return "no", f"Too big for this computer: it needs about {n:.0f} GB of memory, and there's {r['card_all'] + r['ram_all']:.0f} GB for it. You can download it, but it probably won't start."


def recommend(r: dict) -> str:
    """The biggest one that fits next to everything else. '' when even the smallest doesn't."""
    size = {x[0]: x[3] for x in LIST}
    if r["unknown"]:
        return SLOW
    best = ""
    for n in PICK:
        if need(size[n]) <= r["card"]:
            best = n
    if best and PICK.index(best) >= PICK.index(SLOW):
        return best
    for n in PICK[:PICK.index(SLOW) + 1]:                       # the processor does (a part of) it
        if need(size[n]) <= r["card"] + r["ram"]:
            best = n
    return best


def why(r: dict) -> str:
    """What the advice is based on."""
    if r["unknown"]:
        return "Your graphics card can't be measured before its driver is installed, so this is a safe choice for most cards."
    if r["card_all"]:
        sold = lambda x: f"{x / 1.0737:.0f} GB"                            # the way it's written on the box      # noqa: E731
        return f"Your graphics card has {sold(r['card_all'])}. " + (f"Your other apps can use {sold(r['card_all'] - r['card'])} of that, so about {sold(r['card'])} is left for AI." if r["card_all"] - r["card"] > .3 else "Nothing else needs it.")
    return f"There's no graphics card it can use, so it runs on the processor. About {r['ram']:.0f} GB of memory is left for AI."


def table(r: dict) -> list[dict]:
    out = []
    for name, label, params, size, text in LIST:
        code, says = judge(size, r)
        out.append({"name": name, "label": label, "params": params, "gb": size, "need": need(size), "text": text, "fit": code, "says": says})
    return out


_sizes: dict = {}


def clean(name: str) -> str:
    """People paste the whole address, or the command from the website."""
    return re.sub(r"^(https?://|ollama (run|pull) )?(www\.)?(ollama\.com/(library/)?)?", "", (name or "").strip()).strip("/ ")


def look_up(name: str) -> tuple[float, str]:
    """How big is any model there is? Asks Ollama's own list, or Hugging Face for hf.co/… -> (GB, '') or (0, why not). Downloads nothing."""
    name = clean(name)
    known = next((x[3] for x in LIST if x[0] == name), 0)
    if known:
        return known, ""
    if not NAME.fullmatch(name):
        return 0, "That isn't the name of a model. It looks like qwen3:8b. You find the names at ollama.com/library."
    if name in _sizes:
        return _sizes[name], ""
    path, _, tag = name.partition(":")
    parts = path.split("/")
    hub = "registry.ollama.ai"
    if "." in parts[0] and len(parts) > 1:
        if parts[0] not in HUBS:
            return 0, "Only models from ollama.com and hf.co can be downloaded here."
        hub, parts = HUBS[parts[0]], parts[1:]
    if len(parts) > 2:
        return 0, "That isn't the name of a model. It looks like qwen3:8b."
    if len(parts) == 1:
        parts = ["library", *parts]
    try:
        req = urllib.request.Request(f"https://{hub}/v2/{'/'.join(parts)}/manifests/{tag or 'latest'}", headers={"Accept": "application/vnd.docker.distribution.manifest.v2+json", "User-Agent": "ollama"})
        with urllib.request.urlopen(req, timeout=20) as r:
            d = json.loads(r.read(1_000_000))
        size = sum(int(x["size"]) for x in d["layers"]) / 1e9
    except urllib.error.HTTPError as e:
        said = e.read(2000).decode(errors="replace") if e.fp else ""
        if "sharded" in said:
            return 0, "This one is so big that it's cut in pieces, and Ollama can't download those by itself yet."
        return 0, "I can't find a model with that name. Copy it exactly from ollama.com/library, with the part after the colon." if e.code in (400, 401, 404) else f"The list of models doesn't answer (code {e.code}). Try again later."
    except (OSError, ValueError, KeyError, TypeError):
        return 0, "I can't reach the list of models right now. Is the internet there?"
    if size < 0.01:
        return 0, "That one runs on somebody else's computers, not on yours. This server only uses models that stay at home."
    _sizes[name] = round(size, 1)
    return _sizes[name], ""
