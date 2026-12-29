"""First start: makes the owner's account."""


def after(app):
    code, cfg = app.http("GET", "/api/server/config")
    if code == 200 and not cfg.get("isInitialized"):
        code, ans = app.http("POST", "/api/auth/admin-sign-up", {"name": app.owner["name"], "email": app.owner["email"], "password": app.owner["password"]})
        if code >= 300 or not code:
            app.log(f"immich sign-up: {code} {ans}")
            return app.note("Its account couldn't be made automatically: open it and make one there.")
    app.note(f"You log in with the e-mail address {app.owner['email']}. Phone: install the Immich app, fill in the address, log in, and switch on Backup.")
