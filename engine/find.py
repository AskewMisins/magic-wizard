""" "I'll do it myself": looks whether the person already has an app running, and where."""
from __future__ import annotations

import re
import urllib.error
import urllib.request

from . import system as S
from .runner import run


def _answers(url: str, marks: list[str]) -> bool:
    try:
        with urllib.request.urlopen(url, timeout=4) as r:
            text = r.read(200_000).decode(errors="replace") + str(r.headers) + r.geturl()
    except urllib.error.HTTPError as e:
        text = e.read(200_000).decode(errors="replace") + str(e.headers)
    except OSError:
        return False
    return any(m.lower() in text.lower() for m in marks) if marks else True


def find(module) -> dict:
    """{'found': bool, 'url': address, 'text': explanation}. Only looks."""
    s = module.get("self") or {}
    marks = s.get("marks") or [module.title]
    for c in S.containers():
        if any(re.search(rf"(^|/){re.escape(i)}(:|@|$)", c["image"]) for i in s.get("images") or []):
            m = re.search(r"(?:0\.0\.0\.0|127\.0\.0\.1|[\d.]+):(\d+)->(\d+)/tcp", c["ports"])
            if m:
                return {"found": True, "url": f"http://localhost:{m.group(1)}", "text": f"Found it: container '{c['name']}'."}
            return {"found": True, "url": "", "text": f"Found the container '{c['name']}' ({c['state']}), but it has no address. Fill it in yourself."}
    open_ports = S.listening()
    for p in s.get("ports") or []:
        if p in open_ports:
            for scheme in ("http", "https"):
                if _answers(f"{scheme}://127.0.0.1:{p}{s.get('path', '')}", marks):
                    return {"found": True, "url": f"{scheme}://localhost:{p}", "text": f"Found it on port {p}."}
    for u in s.get("units") or []:
        if run(["systemctl", "is-active", "--quiet", u])[0] == 0:
            return {"found": True, "url": "", "text": f"The service '{u}' is running. Fill in its address."}
    return {"found": False, "url": "", "text": "Not found yet. Install it first (the link opens the official page), then press Find it again, or type its address."}
