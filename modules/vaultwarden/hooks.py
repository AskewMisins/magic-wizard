def check(plan):
    if not plan.reach.get("tailscale"):
        return [("", "Vaultwarden only works over https. Switch on Tailscale, or leave Vaultwarden out.")]


def after(app):
    if app.env["SIGNUPS_ALLOWED"] == "true":
        app.note("Make your account(s) on its page first. Then run the wizard again and switch off 'New accounts can be made'. "
                 "Your master password can't be reset by anyone: write it down somewhere safe.")
