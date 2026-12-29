"""First start: sets the server password."""


def after(app):
    code, ans = app.http("GET", "/account/needs-bootstrap")
    if code == 200 and not (ans.get("data") or {}).get("bootstrapped"):
        code, ans = app.http("POST", "/account/bootstrap", {"password": app.owner["password"]})
        if code != 200:
            return app.note("Open it and choose a password there.")
    app.note("It only asks for your password, no name.")
