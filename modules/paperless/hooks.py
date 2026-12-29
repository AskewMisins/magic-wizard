"""Text recognition comes with a few languages; the others are fetched at the first start."""
BUILT_IN = {"eng", "deu", "fra", "ita", "spa"}


def env(plan, e):
    return {"OCR_INSTALL": " ".join(x.replace("_", "-") for x in e["OCR_LANG"].split("+") if x not in BUILT_IN)}


def after(app):
    app.note(f"Put a scan or PDF in '{app.env['DIR_DOCUMENTS']}/Scan here' and it's read and filed by itself. Phone: 'Paperless Mobile' (Android) or 'Swift Paperless' (iPhone).")
