"""First start: signs you up. GameVault gives the first account the keys, and only then can sign-ups be closed."""
import base64
import re
import time


def _name(app) -> str:
    """GameVault only takes letters, numbers and _ in a login name."""
    return re.sub(r"\W", "_", app.owner["name"])


def env(plan, e):
    return {"SERVER_ADMIN_USERNAME": re.sub(r"\W", "_", e["SERVER_ADMIN_USERNAME"])}


def _login(app) -> int:
    who = base64.b64encode(f"{_name(app)}:{app.owner['password']}".encode()).decode()
    return app.http("GET", "/api/auth/basic/login", headers={"Authorization": "Basic " + who})[0]


def _people(app) -> str:
    return app.docker("exec", "gamevault-db", "psql", "-U", "gamevault", "-d", "gamevault", "-Atc", "select count(*) from gamevault_user")[1].strip()


def after(app):
    if _login(app) != 200:
        if _people(app) == "0":
            app.say("making your account")
            try:
                app.save("SIGNUP_CLOSED", "false")
                app.compose("up", "-d", timeout=300)
                app.wait_http("/api/status", 300)
                code, ans = app.http("POST", "/api/auth/basic/register", {"username": _name(app), "password": app.owner["password"]})
                app.log(f"gamevault: signing up gave {code}" + ("" if code in (200, 201) else f" {ans}"))
            finally:
                app.save("SIGNUP_CLOSED", "true")
                app.compose("up", "-d", timeout=300)
            app.wait_http("/api/status", 300)
            time.sleep(2)
            if _login(app) != 200:
                app.note("Your account couldn't be made. Run the wizard again; it tries once more.")
        else:
            app.note("It already has other accounts, so nothing was changed. You log in the way you always did.")
    if _name(app) != app.owner["name"]:
        app.note(f"Your login name in GameVault is {_name(app)}: it doesn't take other signs.")
    app.note("On your PC: install the GameVault app (gamevau.lt), fill in the address above and log in with your own login.")
