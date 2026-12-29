"""Writes the settings and the password file (only the scrambled form of the password is stored in it)."""
import base64
import hashlib
import os

CONF = """# Made by the homelab wizard
listener 1883
allow_anonymous false
password_file /mosquitto/config/passwd
persistence true
persistence_location /mosquitto/data/
log_dest stdout
"""


def extra_compose(plan):
    return ["compose.devices.yml"] if plan.setting("mosquitto", "DEVICES") == "true" else []


def _fits(text: str, user: str, pw: str) -> bool:
    """Is this the password in the file? It can be an old one: changed by the owner, or from an earlier server on the same drive."""
    line = next((x for x in text.splitlines() if x.startswith(user + ":")), "")
    try:
        _, kind, rounds, salt, want = line.split(":", 1)[1].split("$")
        return kind == "7" and hashlib.pbkdf2_hmac("sha512", pw.encode(), base64.b64decode(salt), int(rounds), 64) == base64.b64decode(want)
    except (IndexError, ValueError):
        return False


def before(app):
    d = app.appdata / "mosquitto/config"
    if not (d / "mosquitto.conf").exists():
        (d / "mosquitto.conf").write_text(CONF)
    f = d / "passwd"
    user, pw = app.env["MQTT_USER"], app.env["MQTT_PASSWORD"]
    if not (f.exists() and _fits(f.read_text(), user, pw)):
        salt = os.urandom(12)
        h = hashlib.pbkdf2_hmac("sha512", pw.encode(), salt, 101, 64)
        keep = [x for x in f.read_text().splitlines() if x and not x.startswith(user + ":")] if f.exists() else []
        f.write_text("\n".join([f"{user}:$7$101${base64.b64encode(salt).decode()}${base64.b64encode(h).decode()}", *keep]) + "\n")
        f.chmod(0o600)
