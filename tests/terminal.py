#!/usr/bin/env python3
"""Run on a TEST computer: answers the terminal version like a person, and shows every question with its answer.

    python3 tests/terminal.py app,app,app [install]
"""
import os
import pty
import re
import select
import subprocess
import sys
import time
from pathlib import Path

if subprocess.run(["systemd-detect-virt", "--vm", "-q"]).returncode:
    sys.exit("Only in a virtual machine: this is a test, it changes the apps it finds.")
HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE if (HERE / "engine").is_dir() else Path.home() / "public"))
from engine.modules import Catalog  # noqa: E402

cat = Catalog()
want = set(sys.argv[1].split(","))
titles = {m.title: m.id for m in cat.modules.values()}
RULES = [(r"Password, at least 12.*: $", os.environ.get("PW", "a throwaway sentence 42")), (r"Login name.*: $", "sam"), (r"E-mail address.*: $", "sam@example.org"), (r"with Tailscale.*: $", "n"),
         (r"Where should your files go.*: $", "/mnt/Big"), (r"^  Backups.*: $", "/mnt/Second/Backups"), (r"^  App settings.*: $", "/mnt/Second/Apps"),
         (r"\(hidden.*\): $", ""), (r"Add a .*: $", "n")]
pid, fd = pty.fork()
if pid == 0:
    os.chdir(Path.home() / "public")
    os.execvp("./wizard.sh", ["./wizard.sh", "--terminal"])
buf, asked, switched, end = "", 0, False, time.time() + 3600
while time.time() < end:
    r, _, _ = select.select([fd], [], [], 1.5)
    if r:
        try:
            new = os.read(fd, 65536).decode(errors="replace")
        except OSError:
            break
        sys.stdout.write(new)
        sys.stdout.flush()
        buf += new
        continue
    line = buf.replace("\r", "").split("\n")[-1]
    if not line.strip() or not re.search(r"[:?\])] ?$", line):
        continue
    asked += 1
    if asked > 90:
        sys.exit("\nIt keeps asking.")
    if "Type numbers to switch" in line:
        rows = re.findall(r"^ *(\d+)\. \[(.)\] (.+?): ", buf.replace("\r", ""), re.M)
        flip = [n for n, x, t in rows if (x != " ") != (titles.get(t) in want)]
        a = "" if switched else " ".join(flip)
        switched = True
    elif re.search(r"(Install|Go|Start|Shall|OK).*\[(Y/n|y/N)\]: $", line) and "again" not in line:
        a = "y" if len(sys.argv) > 2 else "n"
    elif "AI model" in buf and line.startswith("Number"):
        a = "3"                                    # the smallest one is enough for a test
    else:
        a = next((x for p, x in RULES if re.search(p, line)), "")
    buf = ""
    os.write(fd, (a + "\n").encode())
_, st = os.waitpid(pid, 0)
print(f"\n── {asked} questions, exit {os.waitstatus_to_exitcode(st)}")
