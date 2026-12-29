"""First start: makes the owner's account, the libraries and a key for the other apps."""
import urllib.parse

CLIENT = 'MediaBrowser Client="Setup", Device="Server", DeviceId="homelab-setup", Version="1.0"'


def after(app):
    app.wait_http("/health", 600, ok=lambda c, a: c == 200 and a == "Healthy")      # "Degraded" means it's still starting
    code, info = app.http("GET", "/System/Info/Public")
    if not info.get("StartupWizardCompleted"):
        app.say("making your account")
        app.http("POST", "/Startup/Configuration", {"UICulture": "en-US", "MetadataCountryCode": "US", "PreferredMetadataLanguage": "en"})
        app.http("GET", "/Startup/User")
        code, ans = app.http("POST", "/Startup/User", {"Name": app.owner["name"], "Password": app.owner["password"]})
        if code >= 300 or not code:
            app.log(f"jellyfin account: {code} {ans}")
            return app.note("Open it and finish the first page yourself: the account couldn't be made automatically.")
        app.http("POST", "/Startup/RemoteAccess", {"EnableRemoteAccess": True, "EnableAutomaticPortMapping": False})
        app.http("POST", "/Startup/Complete")
    code, me = app.http("POST", "/Users/AuthenticateByName", {"Username": app.owner["name"], "Pw": app.owner["password"]},
                        headers={"Authorization": CLIENT})
    if code != 200:
        return app.note("It was already set up with another login, so its libraries were left as they are.")
    head = {"Authorization": f'{CLIENT}, Token="{me["AccessToken"]}"'}
    have = {v["Name"] for v in app.http("GET", "/Library/VirtualFolders", headers=head)[1] or []}
    for name, kind, path in app.module.get("libraries"):
        if name in have:
            continue
        app.say(f"library {name}")
        q = urllib.parse.urlencode({"name": name, "collectionType": kind, "refreshLibrary": "false"})
        app.http("POST", f"/Library/VirtualFolders?{q}", {"LibraryOptions": {"EnableRealtimeMonitor": True, "PathInfos": [{"Path": path}]}},
                 headers=head, timeout=60)
    accel = {"nvidia": "nvenc", "dri": "vaapi"}.get(app.plan.gpu(app.id))
    if accel:
        code, enc = app.http("GET", "/System/Configuration/encoding", headers=head)
        if code == 200 and enc.get("HardwareAccelerationType") in (None, "", "none"):
            enc.update(HardwareAccelerationType=accel, EnableHardwareEncoding=True)
            enc["HardwareDecodingCodecs"] = ["h264", "hevc", "mpeg2video", "vc1", "vp8", "vp9"]
            if accel == "vaapi":
                enc["VaapiDevice"] = "/dev/dri/renderD128"
            app.http("POST", "/System/Configuration/encoding", enc, headers=head)
    # a key for the other apps (sorting tells Jellyfin to look for new files)
    keys = [k for k in app.http("GET", "/Auth/Keys", headers=head)[1].get("Items", []) if k.get("AppName") == "homelab"]
    if not keys:
        app.http("POST", "/Auth/Keys?app=homelab", headers=head)
        keys = [k for k in app.http("GET", "/Auth/Keys", headers=head)[1].get("Items", []) if k.get("AppName") == "homelab"]
    if keys:
        app.save("JELLYFIN_API_KEY", keys[0]["AccessToken"])
    app.http("POST", "/Library/Refresh", headers=head)
    app.note("Phone and TV: install the Jellyfin app and fill in the address above. Make a login for each person under Dashboard → Users.")
