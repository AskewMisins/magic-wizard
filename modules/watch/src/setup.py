#!/usr/bin/env python3
"""Opens the wizard's own setup page for the dashboard. Runs as the administrator, started by homelab-setup.service; the wizard itself runs as you.

The wizard asks for administrator rights with sudo, and here nobody can type a password. So it goes without for as long as the page is open.
The page closes itself after 20 quiet minutes, and the rights are taken away when it does. They also have an end time of their own, for a power cut.
"""
import json
import os
import pwd
import subprocess
import sys
import threading
import time
from pathlib import Path

CFG = json.loads(Path(os.environ.get("SETUP_CONFIG", "/etc/homelab/wizard.json")).read_text())
SUDO = Path(os.environ.get("SETUP_SUDO", "/etc/sudoers.d/homelab-setup"))
SAID = Path(os.environ.get("SETUP_SAID", "/var/lib/homelab/setup.json"))


def allow():
    until = time.strftime("%Y%m%d%H%M%SZ", time.gmtime(time.time() + 2 * 3600))
    new = SUDO.parent.parent / "homelab-setup.new"                       # not in sudoers.d itself: a mistake in there can block sudo
    for line in (f"{CFG['user']} ALL=(ALL) NOTAFTER={until} NOPASSWD: ALL\n", f"{CFG['user']} ALL=(ALL) NOPASSWD: ALL\n"):      # not every sudo knows an end time
        new.unlink(missing_ok=True)
        with os.fdopen(os.open(new, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o440), "w") as f:
            f.write(line)
        if subprocess.run(["visudo", "-cf", str(new)], capture_output=True).returncode == 0:
            new.replace(SUDO)
            return
    new.unlink(missing_ok=True)
    raise SystemExit("sudo doesn't accept the rights for this")


def main() -> int:
    u, last, over = pwd.getpwnam(CFG["user"]), "", threading.Event()
    allow()

    def longer():
        while not over.wait(3600):
            allow()
    threading.Thread(target=longer, daemon=True).start()
    cmd = ["runuser", "-u", u.pw_name, "--", "env", "-i", f"HOME={u.pw_dir}", f"USER={u.pw_name}", f"LOGNAME={u.pw_name}", "LANG=C.UTF-8", f"HOMELAB_DIR={CFG['work']}",
           "PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin", *[f"{k}={os.environ[k]}" for k in ("WIZ_TELEGRAM",) if k in os.environ],
           str(Path(CFG["root"]) / "wizard.sh"), "--dashboard", "--port", "8710"]
    try:
        with subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, text=True, errors="replace", cwd=CFG["root"]) as p:
            for line in p.stdout:
                last = line.strip()[:300] or last
    finally:
        over.set()
        SUDO.unlink(missing_ok=True)
        SAID.write_text(json.dumps({"at": time.time(), "code": p.returncode, "text": last}))
        SAID.chmod(0o644)
    return p.returncode


if __name__ == "__main__":
    sys.exit(main())
