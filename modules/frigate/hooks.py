"""Writes Frigate's settings from the list of cameras, gets the AI model for a graphics card, and makes the owner's login."""
import hashlib
import json
import re
import shutil
from urllib.parse import quote

from engine import common as C

PATHS = {"tapo": ("/stream1", "/stream2"), "reolink": ("/h264Preview_01_main", "/h264Preview_01_sub"),
         "hikvision": ("/Streaming/Channels/101", "/Streaming/Channels/102"),
         "amcrest": ("/cam/realmonitor?channel=1&subtype=0", "/cam/realmonitor?channel=1&subtype=1")}
MODEL = "yolov9-s-320.onnx"
MARK = "# Made by the homelab wizard"


def check(plan):
    for c in plan.rows("frigate", "CAMERAS"):
        a = c.get("address") or ""
        if c.get("brand") != "other" and a and not re.fullmatch(r"[A-Za-z0-9.-]+(:\d+)?", a):
            yield "CAMERAS", f"Frigate: '{a}' isn't an address. It looks like 192.168.1.50."
        if c.get("brand") == "other" and any(u and not re.match(r"^rtsps?://[^@]+$", u) for u in (c.get("main"), c.get("sub"))):
            yield "CAMERAS", f"Frigate: the address of '{c.get('name')}' has to start with rtsp:// and have no password in it."


def env(plan, e):
    # these end up inside an address, so signs like @ and / have to be written differently
    return {k: quote(v, safe="") for k, v in e.items() if k.startswith("FRIGATE_CAM_")}


def _slug(name):
    return C.slug(name)                            # the same name its login has in .env


def _streams(c):
    s = _slug(c["name"])
    login = f"{{FRIGATE_CAM_{s.upper()}_USER}}:{{FRIGATE_CAM_{s.upper()}_PASSWORD}}@" if c.get("user") else ""
    if c.get("brand") == "other":
        return [re.sub(r"^(rtsps?://)", rf"\1{login}", u) for u in (c.get("main"), c.get("sub")) if u]
    host = c["address"] if ":" in c["address"] else c["address"] + ":554"
    return [f"rtsp://{login}{host}{p}" for p in PATHS[c.get("brand") or "tapo"]]


def config(app) -> dict:
    gpu = app.plan.gpu("frigate")
    cams = app.plan.rows("frigate", "CAMERAS")
    labels = app.env["WATCH_FOR"].split(",")
    days = int(app.env["KEEP_DAYS"])
    c = {"mqtt": {"enabled": False}, "auth": {"enabled": True}, "tls": {"enabled": False}, "detect": {"enabled": True}}
    if app.has("mosquitto"):
        c["mqtt"] = {"enabled": True, "host": "mosquitto", "port": 1883, "user": "{FRIGATE_MQTT_USER}", "password": "{FRIGATE_MQTT_PASSWORD}"}
    if gpu == "nvidia":
        c["detectors"] = {"onnx": {"type": "onnx"}}
        c["model"] = {"model_type": "yolo-generic", "width": 320, "height": 320, "input_tensor": "nchw", "input_dtype": "float",
                      "path": f"/config/model_cache/{MODEL}", "labelmap_path": "/labelmap/coco-80.txt"}
    else:
        intel = gpu == "dri" and any(g["vendor"] == "intel" for g in app.job.gpu["cards"])
        c["detectors"] = {"ov": {"type": "openvino", "device": "GPU" if intel else "CPU"}}
        c["model"] = {"width": 300, "height": 300, "input_tensor": "nhwc", "input_pixel_format": "bgr",
                      "path": "/openvino-model/ssdlite_mobilenet_v2.xml", "labelmap_path": "/openvino-model/coco_91cl_bkgr.txt"}
    c["ffmpeg"] = {"output_args": {"record": "preset-record-generic-audio-aac"}}
    if gpu != "cpu":
        c["ffmpeg"]["hwaccel_args"] = "preset-nvidia" if gpu == "nvidia" else "preset-vaapi"
    c["record"] = {"enabled": True, "continuous": {"days": 0}, "motion": {"days": 0},
                   "alerts": {"pre_capture": 5, "post_capture": 10, "retain": {"days": days, "mode": "motion"}},
                   "detections": {"pre_capture": 3, "post_capture": 5, "retain": {"days": min(days, 7), "mode": "motion"}}}
    c["snapshots"] = {"enabled": True, "bounding_box": True, "retain": {"default": days}}
    c["objects"] = {"track": labels, "filters": {"person": {"min_score": 0.5, "threshold": 0.75}}}
    c["review"] = {"alerts": {"labels": [x for x in labels if x in ("person", "car")]}, "detections": {"labels": labels}}
    c["go2rtc"] = {"streams": {}}
    c["cameras"] = {}
    for cam in cams:
        s, st = _slug(cam["name"]), _streams(cam)
        c["go2rtc"]["streams"][s] = [st[0]]
        both = len(st) > 1
        if both:
            c["go2rtc"]["streams"][s + "_sub"] = [st[1]]
        inputs = [{"path": f"rtsp://127.0.0.1:8554/{s}", "input_args": "preset-rtsp-restream", "roles": ["record"] if both else ["record", "detect"]}]
        if both:
            inputs.append({"path": f"rtsp://127.0.0.1:8554/{s}_sub", "input_args": "preset-rtsp-restream", "roles": ["detect"]})
        c["cameras"][s] = {"friendly_name": cam["name"], "ffmpeg": {"inputs": inputs}, "detect": {"fps": 5}}
    return c


def _yaml(v, ind=0) -> str:
    """Just enough YAML: every text is quoted the JSON way, which YAML reads the same."""
    pad = "  " * ind
    if isinstance(v, dict) and v:
        return "".join(f"{pad}{k}:" + (f" {json.dumps(x)}\n" if not isinstance(x, dict) or not x else "\n" + _yaml(x, ind + 1)) for k, x in v.items())
    return pad + json.dumps(v) + "\n"


def before(app):
    d = app.appdata / "frigate"
    if app.has("mosquitto"):
        app.save("FRIGATE_MQTT_USER", app.plan.setting("mosquitto", "MQTT_USER"))
        app.save("FRIGATE_MQTT_PASSWORD", app.plan.setting("mosquitto", "MQTT_PASSWORD"))
    f, seal = d / "config.yml", app.stack / ".config-made"
    body = _yaml(config(app))
    old = f.read_text() if f.exists() else ""
    if not old or seal.exists() and seal.read_text() == hashlib.sha256(old.encode()).hexdigest():
        text = f"{MARK}. Change it here or in Frigate's own editor: once you did, the wizard leaves it alone.\n{body}"
        app.reread = bool(old) and old != text             # it only reads its settings when it starts
        f.write_text(text)
        seal.write_text(hashlib.sha256(text.encode()).hexdigest())
    else:
        app.note("You changed Frigate's settings yourself, so the wizard didn't touch them. Add new cameras in Frigate's own editor.")
    if app.plan.gpu("frigate") == "nvidia" and not (d / "model_cache" / MODEL).exists():
        ready = app.module.file(MODEL)                 # an add-on pack can bring the finished file
        if ready:
            shutil.copy2(ready, d / "model_cache" / MODEL)
            return
        app.say("building the AI model for the graphics card (about 10 minutes, once)")
        out = app.stack / "model"
        code, text = app.docker("build", "--output", str(out), "-f", str(app.module.file("model.Dockerfile")), str(app.stack / "model-build"),
                                timeout=3600, on_line=app.job.detail) if _mk(app.stack / "model-build") else (1, "")
        if code or not (out / MODEL).exists():
            raise RuntimeError("the AI model for the graphics card couldn't be built. Try again, or choose the processor for Frigate. " + text[-300:])
        shutil.move(str(out / MODEL), d / "model_cache" / MODEL)
        shutil.rmtree(out, ignore_errors=True)
        app.docker("builder", "prune", "-f", timeout=300)


def _mk(p):
    p.mkdir(exist_ok=True)
    return True


def after(app):
    if getattr(app, "reread", False):
        app.say("starting it again with the changed cameras")
        app.compose("restart", timeout=300)
        app.wait_http(app.module["health"]["path"], 300)
    api = f"http://127.0.0.1:{app.env['API_PORT']}"
    code, users = app.http("GET", api + "/api/users")
    names = {u["username"] for u in users} if code == 200 and isinstance(users, list) else set()
    body = {"username": app.owner["name"], "password": app.owner["password"], "role": "admin"}
    code, ans = (200, "") if app.owner["name"] in names else app.http("POST", api + "/api/users", body)
    if code not in (200, 201):
        app.log(f"frigate user: {code} {ans}")
        app.note("Its first login is 'admin'; the password is in its log: docker logs frigate 2>&1 | grep -i password")
    elif "admin" in names and app.owner["name"] != "admin":
        # the built-in admin gets your password too, so no login with a password from the log is left behind
        app.http("PUT", api + "/api/users/admin/password", {"password": app.owner["password"]})
