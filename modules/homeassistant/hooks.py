"""First start: settings that work behind Tailscale, the owner's account, and the link to Mosquitto."""

import re

from engine.runner import root, root_write

CONF = """# Made by the homelab wizard. Change it as you like; it's never overwritten.
default_config:

frontend:
  themes: !include_dir_merge_named themes

automation: !include automations.yaml
script: !include scripts.yaml
scene: !include scenes.yaml

# lets the https address of Tailscale work
http:
  use_x_forwarded_for: true
  trusted_proxies: [127.0.0.1, "::1", 172.16.0.0/12]
"""


def before(app):
    d = app.appdata / "homeassistant"
    if not (d / "configuration.yaml").exists():
        (d / "themes").mkdir(exist_ok=True)
        for f in ("automations.yaml", "scripts.yaml", "scenes.yaml"):
            if not (d / f).exists():
                (d / f).write_text("[]\n" if f != "scripts.yaml" else "")
        (d / "configuration.yaml").write_text(CONF)


def _find_devices(app):
    """Devices call out who they are on the home network, and Docker doesn't let such calls through. Avahi passes them on."""
    f = "/etc/avahi/avahi-daemon.conf"
    code, text = root(["cat", f])
    if code:
        return app.log("no avahi here, so no devices are found by themselves")
    new = re.sub(r"(?m)^\s*#?\s*enable-reflector\s*=.*$", "enable-reflector=yes", text)
    if "enable-reflector=yes" not in new:
        new = re.sub(r"(?m)^\[reflector\]\s*$", "[reflector]\nenable-reflector=yes", new) if "[reflector]" in new else new.rstrip("\n") + "\n\n[reflector]\nenable-reflector=yes\n"
    if new != text:
        root_write(f, new)
        root(["systemctl", "restart", "avahi-daemon"])


def after(app):
    _find_devices(app)
    client = app.url + "/"
    code, steps = app.http("GET", "/api/onboarding")
    if code != 200 or next((s["done"] for s in steps if s["step"] == "user"), True):
        return
    app.say("making your account")
    code, ans = app.http("POST", "/api/onboarding/users", {"client_id": client, "name": app.owner["name"], "username": app.owner["name"].lower(),
                                                           "password": app.owner["password"], "language": "en"})
    if code != 200:
        app.log(f"home assistant account: {code} {ans}")
        return app.note("Open it and make your account there.")
    code, tok = app.http("POST", "/auth/token", form={"client_id": client, "grant_type": "authorization_code", "code": ans["auth_code"]})
    if code != 200:
        return
    head = {"Authorization": f"Bearer {tok['access_token']}"}
    app.http("POST", "/api/onboarding/core_config", {}, headers=head)
    app.http("POST", "/api/onboarding/analytics", {}, headers=head)          # nothing is shared: that's the standard when it's left empty
    app.http("POST", "/api/onboarding/integration", {"client_id": client, "redirect_uri": client}, headers=head)
    if app.has("mosquitto"):
        code, flow = app.http("POST", "/api/config/config_entries/flow", {"handler": "mqtt", "show_advanced_options": False}, headers=head)
        for _ in range(3):
            if code != 200 or flow.get("type") not in ("form", "menu"):
                break
            if flow["type"] == "menu":
                body = {"next_step_id": "broker"}
            else:
                body = {"broker": "mosquitto", "port": 1883, "username": app.plan.setting("mosquitto", "MQTT_USER"),
                        "password": app.plan.setting("mosquitto", "MQTT_PASSWORD")}
            code, flow = app.http("POST", f"/api/config/config_entries/flow/{flow['flow_id']}", body, headers=head)
        if code != 200 or flow.get("type") != "create_entry":
            app.log(f"home assistant mqtt: {code} {flow}")
            app.note("Add MQTT yourself: Settings → Devices → Add integration → MQTT, server 'mosquitto'.")
    app.note(f"Your login name is '{app.owner['name'].lower()}' (small letters). Set your home's place under Settings → System → General.")
