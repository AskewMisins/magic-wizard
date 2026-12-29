"""First start: makes the owner's account and adds the podcasts as their own library."""


def after(app):
    code, me = app.http("POST", "/auth/createAdmin", {"username": app.owner["name"], "password": app.owner["password"]})
    if code != 200:
        code, me = app.http("POST", "/auth/login", {"username": app.owner["name"], "password": app.owner["password"]})
    if code != 200:
        return app.note("It already has another login, so nothing was changed.")
    head = {"x-nd-authorization": f"Bearer {me['token']}"}
    code, libs = app.http("GET", "/api/library", headers=head)
    if code == 200 and not any(x.get("path") == "/podcasts" for x in libs or []):
        app.http("POST", "/api/library", {"name": "Podcasts", "path": "/podcasts"}, headers=head)
    app.note("Phone: use any app that supports Subsonic or Navidrome (for example Symfonium or Tempo on Android, play:Sub or Amperfy on iPhone).")
