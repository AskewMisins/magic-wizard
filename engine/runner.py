"""Running commands: normal ones, administrator ones (sudo) and Docker ones."""
from __future__ import annotations

import grp
import os
import shlex
import shutil
import signal
import subprocess
import threading
import time
from pathlib import Path

from . import common as C


class Failed(Exception):
    """A step went wrong. The text is shown to the person, so it has to be readable."""


def _family(pid: int) -> set[tuple[int, str]]:
    """A program and everything it started: (number, when it started), so a number that's used again is never mistaken for it."""
    born, kids = {}, {}
    for d in Path("/proc").iterdir():
        if d.name.isdigit():
            try:
                x = (d / "stat").read_text().rsplit(")", 1)[1].split()
            except (OSError, IndexError):
                continue
            born[int(d.name)] = x[19]
            kids.setdefault(int(x[1]), []).append(int(d.name))
    out, todo = set(), [pid]
    while todo:
        p = todo.pop()
        if p in born:
            out.add((p, born[p]))
            todo += kids.get(p, [])
    return out


def _alive(p: int, born: str) -> bool:
    try:
        x = Path(f"/proc/{p}/stat").read_text().rsplit(")", 1)[1].split()
        return x[19] == born and x[0] != "Z"
    except (OSError, IndexError):
        return False


def _stop(pid: int):
    """Stops a program that takes too long, with everything it started. What runs as administrator can only be stopped as administrator."""
    who = _family(pid)
    for sig in (signal.SIGTERM, signal.SIGKILL):
        closed = []
        for p, born in who:
            if _alive(p, born):
                try:
                    os.kill(p, sig)
                except ProcessLookupError:
                    pass
                except PermissionError:
                    closed.append(str(p))
        if closed:
            try:
                subprocess.run(["sudo", "-n", "kill", f"-{int(sig)}", *closed], stdin=subprocess.DEVNULL, capture_output=True, timeout=30)
            except (OSError, subprocess.TimeoutExpired):
                pass                                 # it goes on by itself then; the step still says it took too long
        end = time.time() + 5
        while any(_alive(*x) for x in who):
            if time.time() > end:
                break
            time.sleep(0.1)
        else:
            return


def run(cmd: list[str], timeout: float = 120, inp: str | None = None, env: dict | None = None,
        cwd: Path | None = None, on_line=None) -> tuple[int, str]:
    """Runs a command, returns (exit code, output). on_line gets every line as it comes (for live progress)."""
    full = {**os.environ, **(env or {})}
    try:
        if on_line is None:
            p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=full, cwd=cwd,
                                 stdin=None if inp is None else subprocess.PIPE, errors="replace")
            try:
                out, err = p.communicate(inp, timeout=timeout)
            except subprocess.TimeoutExpired:
                _stop(p.pid)
                try:
                    p.communicate(timeout=5)
                except subprocess.TimeoutExpired:
                    pass
                return 124, f"{cmd[0]}: took longer than {int(timeout)} seconds"
            return p.returncode, out + err
        p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, env=full, cwd=cwd,
                             stdin=subprocess.PIPE if inp else subprocess.DEVNULL, errors="replace")
        if inp:
            p.stdin.write(inp)
            p.stdin.close()
        late = threading.Event()
        killer = threading.Timer(timeout, lambda: (late.set(), _stop(p.pid)))
        killer.start()
        out = []
        try:
            for line in p.stdout:
                out.append(line)
                on_line(line.rstrip())
        finally:
            killer.cancel()
        code = p.wait()
        if late.is_set():                        # say so: the last line it printed has nothing to do with it
            return 124, "".join(out) + f"\n{cmd[0]}: stopped, it took longer than {int(timeout / 60)} minutes. Run the wizard again: it goes on where it was."
        return code, "".join(out)
    except FileNotFoundError:
        return 127, f"{cmd[0]}: not found"


# ── Administrator rights ────────────────────────────────────────────────────
# The password is typed in the terminal, to sudo itself. The wizard never sees it, and the web page never asks for it.
_keep = None


def sudo_ok() -> bool:
    return os.geteuid() == 0 or run(["sudo", "-n", "true"], timeout=10)[0] == 0


def sudo_keepalive():
    """Keeps an approved sudo alive while the wizard runs."""
    global _keep
    if _keep or os.geteuid() == 0:
        return

    def loop():
        while True:
            time.sleep(50)
            run(["sudo", "-n", "-v"], timeout=10)
    _keep = threading.Thread(target=loop, daemon=True)
    _keep.start()


def root(cmd: list[str], **kw) -> tuple[int, str]:
    if os.geteuid() != 0:
        if not sudo_ok():
            raise Failed("This step needs administrator rights. Go to the terminal window where you started the wizard, "
                         "press Ctrl+C, start it again and type your password when it asks.")
        cmd = ["sudo", "-n", *cmd]
    return run(cmd, **kw)


def root_script(script: str, timeout: float = 1800, on_line=None, env: dict | None = None) -> str:
    """Runs a small shell script as administrator. Raises Failed with its last lines if it goes wrong."""
    pre = "".join(f"export {k}={shlex.quote(v)}\n" for k, v in (env or {}).items())
    code, out = root(["bash", "-c", "set -Eeuo pipefail\nexport DEBIAN_FRONTEND=noninteractive NEEDRESTART_MODE=a\n" + pre + script],
                     timeout=timeout, on_line=on_line or (lambda s: None))
    if code:
        raise Failed("\n".join(out.strip().splitlines()[-8:]) or f"stopped with code {code}")
    return out


def root_write(path: str, text: str, mode: str = "644") -> bool:
    """Puts a system file in place. Keeps a copy of an existing one. Returns True if something changed."""
    code, old = root(["cat", path])
    if code == 0 and old == text:
        return False
    if code == 0:
        root(["cp", "-n", path, f"{path}.before-homelab"])
    root(["mkdir", "-p", str(Path(path).parent)])
    code, out = root(["tee", path], inp=text)
    if code:
        raise Failed(f"couldn't write {path}: {out[-200:]}")
    root(["chmod", mode, path])
    return True


# ── Docker ──────────────────────────────────────────────────────────────────
# Always the Docker Engine of this computer, whatever "context" Docker Desktop may have switched to, and with an empty
# client config (a locked password store can otherwise make every download hang).
def _docker_env() -> dict:
    cfg = C.STATE_DIR / "docker-client"
    if not (cfg / "config.json").exists():
        C.write_private(cfg / "config.json", "{}\n")
    return {"DOCKER_HOST": "unix:///var/run/docker.sock", "DOCKER_CONFIG": str(cfg), "COMPOSE_ANSI": "never",
            "COMPOSE_PROGRESS": "plain"}


_how: list[str] | None = None


def docker_ready(fresh: bool = False) -> str:
    """'' when Docker can be used, else why not: 'missing', 'stopped', 'group'."""
    global _how
    if fresh:
        _how = None
    if _how is not None:
        return ""
    if not shutil.which("docker"):
        return "missing"
    env = _docker_env()
    if run(["docker", "info"], env=env, timeout=30)[0] == 0:
        _how = []
        return ""
    try:                                     # just added to the 'docker' group: works without logging out and in
        if C.me().pw_name in grp.getgrnam("docker").gr_mem and run(["sg", "docker", "-c", "docker info"], env=env, timeout=30)[0] == 0:
            _how = ["sg"]
            return ""
    except KeyError:
        pass
    if run(["systemctl", "is-active", "--quiet", "docker"])[0] != 0:
        return "stopped"
    return "group"


def docker(*args: str, **kw) -> tuple[int, str]:
    if _how is None and docker_ready():
        return 1, "Docker isn't running."
    cmd = ["docker", *args]
    if _how == ["sg"]:
        cmd = ["sg", "docker", "-c", shlex.join(cmd)]
    kw["env"] = {**_docker_env(), **(kw.get("env") or {})}
    return run(cmd, **kw)


def docker_says(*args: str, **kw) -> str:
    """Docker's answer, for when the wizard decides something with it. An error or a timeout is a sentence too: never read that as names or numbers."""
    code, out = docker(*args, **kw)
    if code:
        raise Failed("Docker didn't answer in time, so this couldn't be checked. The computer is probably very busy." if code == 124 else
                     "Docker couldn't answer: " + (out.strip()[-300:] or f"code {code}"))
    return out
