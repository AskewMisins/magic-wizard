"""Paths, small helpers, and the saved answers. Everything stays on this computer."""
from __future__ import annotations

import atexit
import hashlib
import json
import os
import pwd
import re
import secrets
import shutil
import string
import sys
import tempfile
import time
import unicodedata
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent          # the wizard's own folder
VERSION = "2.0"
UPDATING = False                    # a newer wizard over an older one, with nobody there to answer
LEAVE_OFF: set[str] = set()         # apps the owner had switched off before that


def me() -> pwd.struct_passwd:
    return pwd.getpwuid(os.getuid())


def _work() -> Path:
    if not os.environ.get("HOMELAB_DIR") and "unittest" in sys.modules:       # an automatic test never touches the real folder, also when it forgot to say so
        top = tempfile.mkdtemp()
        atexit.register(shutil.rmtree, top, True)
        os.environ["HOMELAB_DIR"] = top + "/homelab"                          # what the test starts follows along
    return Path(os.environ.get("HOMELAB_DIR") or Path(me().pw_dir) / "homelab")


WORK = _work()                      # everything the wizard makes
STACKS = WORK / "stacks"            # one folder per app: compose.yml + .env
STATE_DIR = WORK / "wizard"         # answers, progress, log
ANSWERS = STATE_DIR / "answers.json"
SECRETS = STATE_DIR / "secrets.json"    # only while installing; removed when everything is up
INSTALLED = STATE_DIR / "installed.json"    # the answers that were really installed
PROGRESS = STATE_DIR / "progress.json"
LOGFILE = STATE_DIR / "install.log"


def ensure_dirs():
    for d in (WORK, STACKS, STATE_DIR):
        d.mkdir(parents=True, exist_ok=True)
        os.chmod(d, 0o700 if d != WORK else 0o755)


def write_private(path: Path, text: str, mode: int = 0o600):
    """Write a file only this user can read; never leaves a half-written file behind."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode)
    with os.fdopen(fd, "w") as f:
        f.write(text)
    os.chmod(tmp, mode)
    tmp.replace(path)


def read_json(path: Path, default):
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return default


def random_text(n: int = 40) -> str:
    abc = string.ascii_letters + string.digits
    return "".join(secrets.choice(abc) for _ in range(n))


def deep_merge(a: dict, b: dict) -> dict:
    """b on top of a. Lists are replaced, unless the key in b ends with '+', then they're added."""
    out = dict(a)
    for k, v in b.items():
        if k.endswith("+") and isinstance(v, list):
            out[k[:-1]] = list(out.get(k[:-1]) or []) + v
        elif isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = deep_merge(out[k], v)
        else:
            out[k] = v
    return out


def slug(s: str) -> str:
    """A name for files and settings. Letters of other alphabets can't go in, so then a short code keeps two names apart."""
    plain = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode()
    r = re.sub(r"[^a-z0-9]+", "_", plain.lower()).strip("_") or "x"
    lost = sum(c.isalnum() for c in s) != sum(c.isalnum() for c in plain)
    return f"{r}_{hashlib.sha256(s.encode()).hexdigest()[:4]}" if lost else r


# ── Secrets never reach the screen or the log ───────────────────────────────
_MASK: set[str] = set()


def remember_secret(value):
    if isinstance(value, str) and len(value) >= 6:
        _MASK.add(value)


def mask(text: str) -> str:
    for s in sorted(_MASK, key=len, reverse=True):
        text = text.replace(s, "••••••")
    return text


def log(line: str):
    line = mask(line.rstrip("\n"))
    try:
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        new = not LOGFILE.exists()
        with open(LOGFILE, "a") as f:
            f.write(f"{time.strftime('%F %T')} {line}\n")
        if new:
            os.chmod(LOGFILE, 0o600)
    except OSError:                                # a full drive must not stop the work, or hide what's wrong
        pass
