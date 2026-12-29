"""First start: Mealie begins with a well-known standard login. Replace it with the owner's right away."""


def after(app):
    first = {"username": "changeme@example.com", "password": "MyPassword"}
    code, ans = app.http("POST", "/api/auth/token", form=first)
    if code != 200:
        return
    head = {"Authorization": f"Bearer {ans['access_token']}"}
    code, me = app.http("GET", "/api/users/self", headers=head)
    code, ans = app.http("PUT", "/api/users/password", {"currentPassword": first["password"], "newPassword": app.owner["password"]}, headers=head)
    if code >= 300 or not code:
        app.log(f"mealie password: {code} {ans}")
        return app.note("⚠️ Log in with changeme@example.com and MyPassword, and change both right away.")
    me.update(username=app.owner["name"], fullName=app.owner["name"], email=app.owner["email"])
    code, ans = app.http("PUT", f"/api/users/{me['id']}", me, headers=head)
    if code >= 300 or not code:
        app.log(f"mealie user: {code} {ans}")
        app.note("Log in with changeme@example.com and your own password; change the e-mail address in your profile.")
