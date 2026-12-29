"""First start: makes the owner's account and the two libraries."""


def after(app, comics="Comics"):
    code, first = app.http("GET", "/api/admin/exists")
    if first is False:
        app.http("POST", "/api/account/register", {"username": app.owner["name"], "password": app.owner["password"], "email": app.owner["email"]})
    code, me = app.http("POST", "/api/account/login", {"username": app.owner["name"], "password": app.owner["password"]})
    if code != 200:
        return app.note("Its account couldn't be made automatically: open it and make one there.")
    head = {"Authorization": f"Bearer {me['token']}"}
    code, libs = app.http("GET", "/api/library/libraries", headers=head)
    have = {x["name"] for x in libs or []} if code == 200 else set()
    # type: 0 manga, 1 comic, 2 book; file groups: 1 archives, 2 epub, 3 pdf, 4 images
    for name, kind, path in ((comics, 0, "/manga"), ("Books", 2, "/books")):
        if name in have:
            continue
        code, ans = app.http("POST", "/api/library/create", {
            "id": 0, "name": name, "type": kind, "folders": [path], "folderWatching": True, "includeInDashboard": True,
            "includeInSearch": True, "manageCollections": True, "manageReadingLists": True, "allowScrobbling": False,
            "allowMetadataMatching": False, "enableMetadata": True, "removePrefixForSortName": False, "inheritWebLinksFromFirstChapter": False,
            "defaultLanguage": "", "fileGroupTypes": [1, 2, 3, 4], "excludePatterns": []}, headers=head)
        if code >= 300:
            app.log(f"kavita library {name}: {code} {str(ans)[:300]}")
            app.note(f"Add the library '{name}' yourself: Settings → Libraries → Add, folder {path}.")
