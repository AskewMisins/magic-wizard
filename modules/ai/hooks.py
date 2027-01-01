"""The memory it may take, and the first model."""
from engine import fit
from engine import system as S


def env(plan, e):
    return {"OLLAMA_MEM": f"{fit.fits.limit(S.ram_mb())}g"}


def after(app):
    model = app.env.get("MODEL")
    have = [x.split()[0] for x in app.docker("exec", "ollama", "ollama", "list")[1].splitlines()[1:] if x.split()]
    if model and not {model, model + ":latest"} & set(have):
        app.say(f"downloading the AI model {model}")
        pull = lambda: app.docker("exec", "ollama", "ollama", "pull", model, timeout=6 * 3600, on_line=lambda s: app.job.detail(s) if "%" in s else None)      # noqa: E731
        code, out = pull()
        if code and "sha256-" in app.docker("exec", "ollama", "sh", "-c", fit.fits.DAMAGED, timeout=60)[1]:
            app.say("the power went during an earlier download, so that one is damaged; starting it again")
            code, out = pull()
        if code:
            app.log(out[-500:])
            app.note(f"The model {model} didn't download. Try it again on the dashboard, under AI models.")
    if not model and not have:
        app.note("There's no AI model yet, so the chat can't answer. Pick one on the dashboard, under AI models: it says which ones fit.")
    app.note(f"Log in with the e-mail address {app.owner['email']}. Other models: on the dashboard, under AI models.")
