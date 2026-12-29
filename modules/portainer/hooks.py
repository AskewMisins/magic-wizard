"""First start: makes the owner's account (Portainer locks itself when nobody does that within 5 minutes)."""
import re
import time


def after(app):
    code, ans = app.http("GET", "/api/users/admin/check")
    if "timeout" in str(ans):                       # its five minutes are over: a restart gives five new ones
        app.compose("restart", timeout=120)
        time.sleep(3)
        app.wait_http("/api/system/status", 120)
        code, ans = app.http("GET", "/api/users/admin/check")
    if code == 404:
        # newer versions print a one-time code in their log, so that nobody else can make the first account
        # (every start makes a new one: only the last one counts)
        for _ in range(5):
            codes = re.findall(r"setup_token=([A-Za-z0-9_-]+)", re.sub(r"\x1b\[[0-9;]*m", "", app.docker("logs", "--tail", "400", "portainer")[1]))
            code, ans = app.http("POST", "/api/users/admin/init", {"Username": app.owner["name"], "Password": app.owner["password"]}, headers={"X-Setup-Token": codes[-1]} if codes else None)
            if code != 403:
                break
            time.sleep(3)
        if code != 200:
            app.log(f"portainer: {code} {ans}")
            app.note("Open it within 5 minutes and make your account, or it locks itself (docker restart portainer opens it again).")
