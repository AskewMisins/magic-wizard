"""Starts the wizard: the setup page if there's any way to open one, otherwise the questions in the terminal."""
from __future__ import annotations

import argparse
import fcntl
import json
import os
import shutil
import socket
import subprocess
import sys
import webbrowser

from . import common as C
from . import tui
from .modules import Catalog
from .runner import sudo_keepalive, sudo_ok
from .web import Session, close_when_forgotten, make_server


def ask_admin():
    """Asks for the password up front, in sudo's own prompt. The wizard never sees it."""
    if sudo_ok() or not sys.stdin.isatty() or not shutil.which("sudo"):
        return
    print("\nInstalling Docker and changing system settings needs administrator rights.")
    print("Type your password for this computer (nothing shows while you type). Ctrl+C skips it.\n")
    try:
        subprocess.run(["sudo", "-v"], check=False)
    except KeyboardInterrupt:
        print()


def main() -> int:
    ap = argparse.ArgumentParser(prog="wizard.sh", description="Sets up your own home server.")
    ap.add_argument("--terminal", action="store_true", help="ask the questions here instead of in the browser")
    ap.add_argument("--answers", metavar="FILE", help="take all answers from a file and ask nothing (for tests)")
    ap.add_argument("--port", type=int, default=8700, help="port of the setup page (default 8700)")
    ap.add_argument("--check-update", action="store_true", help=argparse.SUPPRESS)      # these are for the update button (modules/watch/src/renew.py)
    ap.add_argument("--update", action="store_true", help=argparse.SUPPRESS)
    ap.add_argument("--dashboard", action="store_true", help=argparse.SUPPRESS)         # opened from the dashboard (modules/watch/src/setup.py)
    ap.add_argument("--leave-off", default="", help=argparse.SUPPRESS)
    ap.add_argument("--no-browser", action="store_true", help="don't open a browser by itself")
    a = ap.parse_args()
    sys.stdout.reconfigure(line_buffering=True)      # the link has to show right away, also in a log file
    if os.geteuid() == 0:
        print("Start the wizard as your normal user, not as root and without sudo. It asks for your password when it needs it.")
        return 1
    C.ensure_dirs()
    if a.check_update:
        C.UPDATING = True
        return tui.can_update(Catalog())
    one = open(C.STATE_DIR / ".running", "a")          # held as long as the wizard is open: an update waits for that, and the other way round
    try:
        fcntl.flock(one, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        print("The wizard is already open in another window, or it's being updated right now. Close that one first.")
        return 1
    if a.update:
        C.UPDATING, C.LEAVE_OFF = True, set(filter(None, a.leave_off.split(",")))
        sudo_keepalive()
        return tui.update(Catalog())
    # switched off on the dashboard: that's not the same as not wanted, and it doesn't come on again by itself
    C.LEAVE_OFF = {i for i in C.read_json(C.WORK / "watch/state.json", {}).get("off") or {} if (C.STACKS / i / ".on").exists()}
    if not a.dashboard:
        ask_admin()
    sudo_keepalive()
    cat = Catalog()
    if a.terminal or a.answers:
        try:
            return tui.run(cat, a.answers or "")
        except (KeyboardInterrupt, EOFError):
            print("\nStopped. Your answers are kept.")
            return 1
    session = Session(cat)
    srv, code = make_server(session, a.port)
    port = srv.server_address[1]
    if a.dashboard:
        session.dash = True
        close_when_forgotten(session, srv)
        C.write_private(C.STATE_DIR / "open.json", json.dumps({"port": port, "code": code, "pid": os.getpid()}))       # the dashboard passes the page on
        try:
            srv.serve_forever()
        finally:
            (C.STATE_DIR / "open.json").unlink(missing_ok=True)
        return 0
    link = f"http://localhost:{port}/?code={code}"
    print(f"\n  Open this link in the browser on this computer:\n\n      {link}\n")
    if os.environ.get("SSH_CONNECTION") or not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
        me = f"{C.me().pw_name}@{socket.gethostname()}"
        print("  Is the server somewhere else? Run this on your own computer first, leave it open, and then open the link there:\n")
        print(f"      ssh -L {port}:localhost:{port} {me}\n")
        print("  No browser at all? Stop with Ctrl+C and start again with:  ./wizard.sh --terminal\n")
    elif not a.no_browser:
        webbrowser.open(link)
    print("  Leave this window open until everything is installed. Ctrl+C stops the wizard.")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        if session.job and session.job.state == "running":
            print("\nStopped halfway. Start the wizard again and press Install: it goes on where it was.")
        else:
            print("\nStopped. Your answers are kept.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
