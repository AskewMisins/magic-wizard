"""Tells when there is nothing to scan yet."""


def after(app):
    if not set(app.plan.used_dirs()) - {"cameras", "backups", "appdata"}:
        app.note("None of the apps you chose keeps files that need scanning, so for now it has nothing to do. It starts by itself once you add one that does.")
