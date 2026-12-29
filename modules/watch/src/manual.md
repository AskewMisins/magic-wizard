# 📖 Server manual

Most of this has a button here. For the rest: open a terminal on the server, or from another computer `ssh {user}@{host}`. Commands with `sudo` ask for your password.

## Is everything fine?
```
uptime; free -h; df -h
docker ps --format '{{.Names}}: {{.Status}}' | sort
```
All apps say **Up**, and no drive is full: all is well.

## One app doesn't work
- Restart it: the ⋯ next to the app, then Restart.
- Still not? The Log button there says what's wrong, usually in the last lines.
- Its Help page has the usual problems of that app.

## No app works
- Look at **Docker** at the top of this page. Off? Rescue, then Start Docker.
- Docker waits for your data drives on purpose. A drive that's missing keeps the apps down, so nothing is written to the wrong place.

## Your drives
{drives}
- Missing? Check the cable, then `sudo mount -a`, then Start Docker.
- Health: `sudo smartctl -H /dev/sda` (or sdb, nvme0n1). This page warns you by itself when a drive starts failing.
- Full? See what takes the room: `sudo du -xh --max-depth=2 / | sort -h | tail -20`

## It's slow
- Look at **Memory**. The number that counts is what's still available. Parked memory (swap) being used is normal.
- Which app is it: `docker stats --no-stream`

## Find or change something
- The search box at the top of this page finds every app, setting and button. Can't find it? Try another word.
- **Add an app, or change its settings, folders or addresses:** the wizard opens inside this page. Choose, press Next until Check, then Install. Your other apps and your files stay as they are.
- **Switch an app off:** the ⋯ button of the app, then Switch off. It stays off, also after a restart, and it's still in the backup. Its memory is free for something else.
- The wizard closes itself after 20 quiet minutes.

## AI models
- This page looks at your graphics card, your memory and your other apps, and says which model fits. You see what a model needs before anything is downloaded.
- Bigger is smarter, but one that doesn't fit is very slow or doesn't start. Remove it here, and pick a smaller one.
- Which one the chat page uses: pick it at the top of the chat page.

## Telegram bots and people
- Under **Telegram bots** on this page: what each bot writes to you about, and which commands it knows. Send a bot `/help` to see them.
- Another bot: press Add a bot, make one at @BotFather, paste its token, and press Start in it. Every program needs its own bot.
- Under **People**: who may use the wishlist, and what for. They never reach anything else on this server.
- The bots are in `{work}/watch/bots.json`. Treat that file like a password.

## Restart the whole server
- Rescue, then Restart server. It closes everything properly and is back in 3 to 5 minutes. There's no off button here on purpose: from far away you couldn't turn it on again.
- Completely frozen? Hold its power button for 10 seconds, then press it again.

## Updates
- Security updates of the system install themselves. "Restart needed" means one of them waits for a restart. No hurry.
- Apps update at 4 at night, one at a time. If one doesn't run afterwards, the old version is put back. Apps that need care wait for your tap: read What's new first.

- Every app and its version: press Every version. There you also choose which apps may update by themselves.
- Docker, Tailscale, the graphics driver and the system are under **The computer itself**. They have no way back like the apps, so press Update when you have a moment.

## A newer version of the wizard
- This page tells you when there is one, and it waits for your tap. It makes a backup first. No good backup, no update.
- **Something wrong afterwards?** Press Go back, or in a terminal `sudo homelab-back`. That works for 30 days, also when this page is broken. What you added in the apps after the update is lost then. Movies, photos and music aren't touched.
- Stopped halfway by a power cut? Leave the server on. It goes on or goes back by itself.
- What it did: `sudo cat /var/lib/homelab/wizard-update.log`

## Backup
- Every night at 3, to the backup folder you chose. It keeps the last 7 days, 8 Sundays and the first of every month for a year. When it fails you get a warning.
- Once a month, copy the newest file to a drive that is NOT in this computer. If the whole computer is lost, that copy is all you have. It holds the passwords of all your apps: keep it private.
- **One app back the way it was:** `sudo python3 /usr/local/lib/homelab/restore.py` shows what there is. With the name of an app behind it, that app goes back to the newest backup; `--file FILE` takes an older one. What the app has now is set aside, not deleted.
- **A new computer:** put the backup file on it (or connect the drive it's on), start the wizard there and press "I have a backup". It fills everything in and brings every app back with its data.
- One file back: `tar --zstd -tf BACKUPFILE | grep NAME` shows the path, `sudo tar --zstd -xf BACKUPFILE -C /tmp PATH` takes it out.

## This page and the warnings
- Restart it: `sudo systemctl restart homelab-watch`
- What it says: `journalctl -u homelab-watch -n 50`
- Forgot the password? Run the wizard again and type a new one.

## Where everything is
- How each app starts: `{work}/stacks/`. After changing something there: `docker compose up -d` in that folder.
- The whole setup, written for you or an AI helper: `{work}/SERVER.md`
