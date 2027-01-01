# Magic Wizard

**Turns a spare computer into your own home server. You tick what you want on one page, and it finds the programs, installs them and puts them together.**

![Keep it at home. Home network or VPN only. Never open to the internet. Use it at your own risk, there is no guarantee.](docs/safety.svg)

![The setup page with apps to tick, and the finished dashboard next to it](docs/guide/top.jpg)

[What you get](#what-you-get) · [How to use it](#how-to-use-it) · [How it works](#how-it-works) · [Who owns what](#who-owns-what) · [What isn't tested](#what-isnt-tested-yet) · [What's coming](#whats-coming)

> [!WARNING]
> **This server is for you and your family, not for the public.** Use it on your home network, or from outside through a VPN like Tailscale. The wizard opens nothing to the internet, so please leave it that way. A login page that anyone can reach is one that anyone can attack, and behind it are your photos, papers and passwords. If you open it anyway, it's at your own risk, and nobody can promise that it's safe.

## Why I made it

A home server can do a lot: your own streaming service, your own photo cloud, your own cameras, without a monthly bill for each of them. The programs already exist, and most of them are free.

The hard part is everything around them:

- **Finding them.** Which program is good for photos? Which one for recipes? You first have to know that they exist.
- **Installing them.** Every program has its own guide, and most guides expect you to know the words already.
- **Putting them together.** Folders, passwords, updates, backups, and a warning when something stops.

I did all of that by hand for my own server. Not everybody knows how to, or wants to spend that time. So this wizard shows you what there is and where it comes from, and does the putting together.

## What you get

There are 21 parts to choose from. Take three or take them all. Everything together is about 23 containers, which are closed boxes that each hold one program.

| Part | What it does for you | Made by others? |
|---|---|---|
| **Watch, listen and read** | | |
| Jellyfin | Your own streaming service: movies, shows and music on your TV and phone | [Jellyfin](https://jellyfin.org/downloads/server) |
| Drop folder | Put a movie or show in one folder, and it gets a proper name and goes to the right place | Part of the wizard |
| Navidrome | Your own music streaming | [Navidrome](https://www.navidrome.org/docs/installation/) |
| Kavita | Books, comics and manga in the browser | [Kavita](https://wiki.kavitareader.com/installation/docker/) |
| GameVault | Your own shelf for games without copy protection | [GameVault](https://gamevau.lt/docs/server-docs/setup/) |
| Wishlist | Family and friends tell a Telegram bot what they'd like to watch or hear | Part of the wizard |
| **Photos** | | |
| Immich | Your own photo cloud. The phone app backs up your photos by itself | [Immich](https://immich.app/docs/install/docker-compose) |
| **Home and paperwork** | | |
| Paperless | All your letters and receipts, found by any word in them | [Paperless-ngx](https://docs.paperless-ngx.com/setup/) |
| Actual Budget | Where the money goes | [Actual](https://actualbudget.org/docs/install/) |
| Mealie | Recipes, meal plans and shopping lists | [Mealie](https://docs.mealie.io/documentation/getting-started/installation/installation-checklist/) |
| Vaultwarden | Your own password manager | [Vaultwarden](https://github.com/dani-garcia/vaultwarden/wiki) |
| **Smart home and cameras** | | |
| Home Assistant | Lights, heating and sensors in one app | [Home Assistant](https://www.home-assistant.io/installation/) |
| Mosquitto | Lets smart things talk to each other | [Mosquitto](https://mosquitto.org/download/) |
| Frigate | Security cameras that can tell a person from a cat | [Frigate](https://docs.frigate.video/frigate/installation) |
| **Tools** | | |
| Web search | A search engine that doesn't follow you | [SearXNG](https://docs.searxng.org/admin/installation-docker.html) |
| Local AI | An AI chat that stays at home. Not as clever as the big ones. [Which model fits](#which-ai-model-fits-your-computer) | [Ollama](https://ollama.com) and [Open WebUI](https://docs.openwebui.com/getting-started/quick-start/) |
| Morning news | The headlines you choose, summed up by that AI. [How it works](#morning-news) | Part of the wizard |
| Portainer | A technical control panel for the containers | [Portainer](https://docs.portainer.io/start/install-ce/server/docker/linux) |
| **Looking after the server** | | |
| Server watch and dashboard | One page with everything, and a message on your phone when something breaks | Part of the wizard |
| Nightly backup | Every night a copy of all settings on another drive | Part of the wizard |
| ClamAV | Virus scanner for your folders | [ClamAV](https://docs.clamav.net/manual/Installing/Docker.html) |

The wishlist is only a list. The wizard doesn't set up Sonarr, Radarr or Prowlarr. You can add those yourself, like any other program.

## What you need

- **A computer that can stay on.** An old PC or laptop is fine. 8 GB of memory is enough for a handful of apps, 16 GB for most of them.
- **Ubuntu 24.04**, or something based on it, freshly installed. Debian 12 or newer should work too.
- **Room for your files**, on one or more drives. The wizard never formats or erases a drive.

**Start with a computer you can miss.** This is an early version, so don't put the only copy of your photos on it.

## How to use it

The numbers belong to the red outlines. These are real pictures from a test computer with 4 GB of memory and two empty drives.

### 1. Start it

Open the terminal on the computer that becomes the server, and paste this:

```bash
sudo apt install -y git
git clone https://github.com/AskewMisins/magic-wizard.git
cd magic-wizard
./wizard.sh
```

It shows a link. Open it in the browser on that computer. Leave the terminal open, because the wizard asks for your computer's password there.

No screen on that computer? The terminal also shows how to open the page from another one. Or use `./wizard.sh --terminal`, which asks the same questions in the terminal.

### 2. See what it found

<img src="docs/guide/1-welcome.jpg" width="720" alt="The welcome page with three numbered outlines">

1. Had a server made by this wizard before? Its backup can be put back here.
2. What the wizard found: memory, graphics card, drives and Docker. If something is missing, it says what happens with it.
3. Go on. **Nothing is installed until you press Install on the last page.** Only connecting a new drive, in step 5, happens right away.

### 3. Choose your apps

<img src="docs/guide/2-apps.jpg" width="720" alt="The list of apps with four numbered outlines">

1. Tick what you want. Under each app it says how much memory and download it takes.
2. **Install it for me**, or **I'll do it myself**. With the second one you get a link to the official page of that program, and the wizard leaves it to you.
3. How much memory your choice needs, against what you have.
4. Go on. You can start the wizard again later to add more.

### 4. Choose who can reach it

<img src="docs/guide/3-access.jpg" width="720" alt="The access page with three numbered outlines">

1. The TV, phones and computers on your own Wi-Fi.
2. Your own devices from anywhere, through [Tailscale](https://tailscale.com), a private tunnel. It needs a free account. You can leave this off.
3. The server looks after itself: security updates, extra memory for busy moments, and a restart when it freezes completely.

**Nothing is opened to the internet.**

### 5. Choose where your files go

<img src="docs/guide/4-storage.jpg" width="720" alt="The storage page with four numbered outlines">

1. Your drives. Is one not in use yet? Then there is a **Connect it** button, and everything on that drive stays on it.
2. Start with one drive for everything.
3. Then change what you want, for each kind of file.
4. Put the backups on another drive than the app settings. If one drive dies, you still have the other.

### 6. Fill in a few details

<img src="docs/guide/5-details.jpg" width="720" alt="The details page with four numbered outlines">

1. One login name for your apps.
2. One password, at least 12 characters. A short sentence works well.
3. Want messages on your phone? Paste the key of your own Telegram bot here. It explains how to get one. You can skip this and do it later.
4. Let the apps update themselves at night. If an app doesn't start afterwards, the old version is put back.

The passwords *between* the apps are made for you.

### 7. Check and install

<img src="docs/guide/6-check.jpg" width="720" alt="The last page before installing, with four numbered outlines">

1. Read the yellow box, if there is one. Here it warns that the memory is tight.
2. Where everything goes.
3. Every single step, if you're curious.
4. Install. How long it takes depends on your internet.

<img src="docs/guide/7-installing.jpg" width="720" alt="The list of steps while the wizard is installing">

If a step doesn't work, the page says which one and why. **Try again** only does what isn't finished. Did the power go out halfway? Start the wizard again, and it goes on from there.

### 8. Your server is ready

<img src="docs/guide/8-ready.jpg" width="720" alt="The last page with the addresses of the apps and three numbered outlines">

1. The addresses of your apps. Bookmark them.
2. Make the first backup right away. It's read back afterwards, to be sure it's good.
3. How to keep a copy outside the house, once a month.

Further down it says how to use each app on your phone and TV.

### 9. The dashboard

This is the page you'll use from now on. Open it with the password you chose.

<img src="docs/guide/9-dashboard.jpg" width="720" alt="The dashboard with five numbered outlines">

1. Search for anything: an app, a setting or a drive. Under it is **Add an app**, which opens the wizard again.
2. How the server is doing. "Restart needed" only means that an update waits for a restart.
3. What the drop folder just sorted.
4. Updates. Most apps update themselves at night. Apps that need care, like your photos, wait for your tap.
5. Your apps. Green is good. Click an app to open it, or the three dots for more.

Behind the three dots:

<img src="docs/guide/10-app.jpg" width="720" alt="The menu of one app with six numbered outlines">

1. Open the app.
2. Restart it when it acts up.
3. Help for this app, in plain words.
4. Let it update itself at night, or not.
5. Switch it off to save memory. Its settings stay.
6. Remove it from your server. Its files and settings stay on the drive, so you can take it back later.

At the bottom of the dashboard are your Telegram bots, what happened in the last 24 hours, and **Rescue**, with a manual for when something is broken.

## The local AI and the morning news

Both are optional. If you don't tick them, they aren't installed, and there's nothing about them on your dashboard.

### Which AI model fits your computer

An AI model is one big file, and the whole file has to fit in memory. Too small and it's often wrong. Too big and it's so slow that you stop using it. That's hard to know beforehand, so the wizard works it out for you:

1. It looks at your graphics card and your memory.
2. It takes off what the computer itself and the other apps you ticked need.
3. It recommends the biggest model that still fits next to them, and tells you why.

| Your computer | What it usually recommends |
|---|---|
| No graphics card, 8 GB of memory or more | Medium, `qwen3:4b-instruct` |
| Graphics card with 4 or 6 GB | Medium, `qwen3:4b-instruct` |
| Graphics card with 8 GB | Large, `qwen3:8b` |
| Graphics card with 12 GB | Extra large, `qwen3:14b` |
| Graphics card with 16 GB | Big thinker, `gpt-oss:20b`, or Extra large when other apps use the card too |
| Graphics card with 24 GB or more | Very big, `qwen3:30b-instruct` |

With only 4 GB of memory and no graphics card it may recommend none at all. The two smallest did start on a test computer with 4 GB, but they take almost all the memory, so your other apps can get slow. Without a graphics card it never recommends more than Medium, because a bigger one can take minutes for one answer.

**It's only advice.** You can pick any other model from [ollama.com/library](https://ollama.com/library). Before you download it, you see how big it is, how much memory it needs and if it will be slow. Later you can add or remove models on the dashboard, under **AI models**.

**What to expect:** a small model at home is not ChatGPT or Claude. It's fine for short texts, summaries and simple questions. It also makes things up now and then, so check what matters. In return, what you ask it stays on your computer.

### What the AI can and can't do

**The AI has no control over your server.** It gets text and gives text back, and that's all. It can't install or change anything, can't restart an app, can't open your files and doesn't know your passwords.

It's used in two places:

- **The chat page:** you ask, it answers.
- **The morning news:** a normal program collects the headlines, the AI sums them up, and that program sends the text to your Telegram. If you want to hear the news in another language than you read it in, the AI translates it too. The AI can't send messages by itself.

The wizard isn't an AI. It's an ordinary program that does what you ticked.

### Morning news

**What's the point?** Instead of opening five news sites and scrolling, you get one short message in the morning with the topics you care about. No ads, and nobody else decides what you see first.

**What you get:** for each topic a few short points, with the most important first. Each point links to the article it came from, so you can read the whole story at the source.

**How it works**

1. You choose your topics and stations on the dashboard, under **Morning news**. World, technology and science are on from the start. Business, health, sport and games are ready to switch on, and you can make your own.
2. Half an hour before your time (7:00, unless you change it) it reads the headlines those stations publish. Many news sites offer such a list for free, for apps like this. It's called an RSS feed.
3. It keeps the newest ones, at most 12 for each topic, and leaves out what's older than 30 hours.
4. The AI on your own computer puts headlines about the same story together and sums them up, in the language you chose.
5. You get it on Telegram if you've set that up. It's also on the dashboard, and **Make one now** shows how it looks without waiting for tomorrow.

**Choose what it reads**

There are 47 stations to choose from, and you can add other news sites yourself:

1. On the dashboard, go to **Morning news** and press **Change** next to a topic. For a new one, press **+ Add a topic** and then **Make my own**.
2. Under **Stations**, switch on the ones you want.
3. Is yours not there? Type its address under **Another news site**, like `www.example.com`, and press **Find its headlines**. When it works, you see the name of the site and its newest headline. Some sites don't offer a list, and then it says so.
4. If you only want some of the news, fill in words. **Only headlines with one of these words** keeps just those, and **Never with these words** leaves them out.
5. Press **Save**, and then **Make one now** to see how it looks.

One topic can have up to 12 stations, and you can have 8 topics.

**Listen to it instead**

You can also get the news as a voice message, so you can hear it while you make coffee. It's off until you switch it on, and nothing is downloaded before that.

1. On the dashboard, go to **Morning news**, press **Change**, and switch on **Also as a voice message**. You can also tick it in the wizard, when you choose the morning news.
2. It tells you how much it downloads and asks first. English is about 500 MB.
3. Choose the **Spoken language**. It starts on English. You can also choose Dutch, Finnish, French, German, Italian, Norwegian, Polish, Portuguese (from Brazil), Spanish or Swedish. Those are about 60 MB each, plus about 140 MB the first time.
4. For English you can choose between four voices, two women and two men.
5. Press **Let me hear it** to try the voice.

From then on you get the text first, and the voice message after it. Without Telegram, press **Listen** on the dashboard.

- **The voice is made on your own computer,** by a separate program in a closed box. It has no internet and can't change anything: text goes in, sound comes out.
- **If the voice fails, you still get the text,** and the dashboard tells you why.
- **It's best to read and listen in the same language.** If you don't, the AI has to translate, and a small AI makes real mistakes in that. In a test, "eastern" became "western" and six dead became eight. So believe the text, not the voice.
- **If the AI can't manage your language,** that topic isn't read out, and the dashboard says so.
- **There's no Danish voice.** The only one I found was built on recordings that are for research only.
- **Don't want it anymore?** **Remove the voice** deletes the voices, the last recording and the program that speaks. The plain Python box from Docker's site goes too, unless it was there before or another app uses it. Did you switch the voice on with the version of 30 December? Then that box stays (about 190 MB). You can remove it yourself with `docker image rm python:3.12-slim-bookworm`.

**Good to know**

- **It only reads headlines and the short text under them,** not the whole article. It doesn't copy articles and doesn't get around paywalls.
- **It can be wrong.** A small AI mixes things up sometimes. That's why the links are there.
- **If the AI makes nothing useful of a topic,** you get the plain headlines instead.
- **A station that doesn't answer** is skipped that day.
- **What leaves your computer:** the stations see that somebody reads their list, like with any news app. With Telegram, the finished message goes through Telegram, and so does the voice message. The summing up and the reading out loud happen at home.
- **It needs the local AI**, so that one is installed with it. So far it has only been tried with small models, up to Medium.

## How it works

![Drawing: you choose on a page, the wizard downloads each program from its own maker, connects them, and the dashboard and the backup look after them. All on your own computer](docs/guide/how-it-works.svg)

1. **It looks** at your computer: drives, memory, graphics card and what's already there.
2. **It installs Docker**, the program that runs the containers.
3. **It downloads each app from the people who made it.** They aren't in this repository.
4. **It writes the settings:** folders, passwords, and which app may talk to which.
5. **It checks** that every app really answers before it ticks it off.
6. **It keeps watch.** The dashboard looks after the apps, and the backup runs every night at 3.

Each app gets its own folder in `~/homelab/stacks`, with ordinary files you can read and change. So if you stop using the wizard, your server keeps working. You also get `SERVER.md`, a description of your server that you can give to any AI helper when you need help. Read it first, because it describes your home setup.

### Is it private?

- **Everything you type stays on that computer**, in files only you can read. There is no account and no tracking, and nothing is sent to me.
- **The setup page only opens on the computer itself**, with a code that is made fresh each time.
- **What does go out:** downloads from the makers of the apps, and whatever those apps do themselves. If you set up Telegram, the messages go through Telegram.

### What it changes on your computer

It needs your password, because installing programs needs that. It installs Docker and a few small tools, adds the drives you chose so they're there after a restart, and sets up the things you ticked on the Access page. It doesn't format drives, and it doesn't delete your files.

**What rights the wizard gets, plainly:**

- **The wizard can change anything on this computer while it runs.** It checks your hardware, installs programs, connects drives, and writes folders and settings. It can't do that without these rights. That's why it should be a computer for this, and not the only place where your photos are.
- **When you open the wizard from the dashboard later,** it gets those rights again without asking for your password. They end when the page closes, which it does by itself after 20 quiet minutes. If something goes wrong they run out by themselves after about two hours, or at the next start on older systems.
- **Your user can run Docker without a password.** Whoever gets into your user account can then do almost anything on this computer. That's how Docker works on most home servers, but you should know it.
- **The AI gets none of these rights.** See [What the AI can and can't do](#what-the-ai-can-and-cant-do).

## Who owns what

**The wizard is free to use.** Take it, change it, share it, even sell it. MIT licence, see [LICENSE](LICENSE).

**The programs it installs aren't mine.** They belong to the people who made them, and each one has its own licence. Most are open source, but **not all of them**. At home you can use them for free. Read the licence yourself before you use one in a business, sell it or pass it on.

| Program | Licence | Good to know |
|---|---|---|
| Docker Engine, Docker Compose | Apache 2.0 | Open source |
| Tailscale | BSD 3-Clause | The program on Linux is open source. The service behind it belongs to a company |
| Jellyfin | GPL 2.0 | Open source |
| Navidrome, Kavita, Paperless-ngx | GPL 3.0 | Open source |
| Immich, Mealie, Vaultwarden, SearXNG | AGPL 3.0 | Open source |
| Home Assistant | Apache 2.0 | Open source |
| Mosquitto | EPL 2.0 or EDL 1.0 | Open source |
| Actual Budget, Ollama | MIT | Open source. AI models have their own licences |
| Frigate | MIT | On a graphics card it uses the YOLOv9 model, which is GPL 3.0 |
| Portainer Community Edition | zlib | Open source. There is also a paid edition, which this isn't |
| ClamAV | GPL 2.0 | Open source |
| Piper and Kokoro, for the voice message | GPL 3.0 and Apache 2.0 | Open source. Only downloaded if you switch the voice on |
| The voices | Kokoro's Apache 2.0, French CC BY 4.0, the others CC0 | The dashboard names the makers |
| **Open WebUI** | Its own licence | **Not** open source in the strict sense: the name and logo have to stay, with a few exceptions |
| **GameVault** (the server) | CC BY-NC-SA 4.0 | **Not** open source in the strict sense: no commercial use |

I looked these up on 29 and 30 December 2026. Licences can change, so the program's own page is always right.

## What isn't tested yet

This is an early version, so here is the honest list.

- **It has only run on virtual computers**, not yet on a real one.
- **Never tried:** real cameras, a drive that really dies, and the restart when a real computer freezes.
- **The voice message** has been tried with a pretend Telegram and checked by a speech recognition program. Not yet with the real Telegram, on an iPhone, or on a computer with an ARM processor.
- **Some parts are built, but still wait for a real test.** They're in the list under [What's coming](#whats-coming).
- **It's made for a home.** Don't use it for a company.

Did something go wrong? The details are in `~/homelab/wizard/install.log`, with passwords left out. You can [open an issue](https://github.com/AskewMisins/magic-wizard/issues) here. Look through what you paste first, so there's nothing private in it.

## What's coming

This project isn't abandoned. I'm still working on it, and this is what's next.

**Already built, still to be tested for real**

- **Graphics cards**, for faster video, photo search, cameras and local AI. The wizard already offers it, but it has never run with a real card.
- **The newer Telegram buttons:** the wishlist, restarting an app and the morning news. They've been tested with a pretend Telegram, not yet with the real one.
- **Updating Docker, Tailscale and the graphics driver from the dashboard.**
- **Morning news with a bigger AI model.** So far only small ones have been tried, up to Medium.
- **The update button for the wizard itself.** It isn't switched on yet, because it still needs the key that proves an update really comes from here. Your apps do get their updates. If a new version of the wizard comes out before that, this page will say how to install it.

**Next**

- The first installation on a real computer, in January 2027.
- A clearer first page in the wizard. It says nothing changes until you press Install, but connecting a new drive happens right away.

## Can I help?

**Ideas and bug reports: yes, please.** [Open an issue](https://github.com/AskewMisins/magic-wizard/issues) and tell me what you miss or what went wrong.

**Code: not for now.** This program gets full rights on somebody's computer. I don't want to answer for something a stranger hid in it, so I don't take code from others. That's no judgement about you. It just means I know where every change comes from.

**Want to do it your own way?** Go ahead. Make your own copy, change it and share it. The license allows all of that.

## For programmers

Plain Python and JavaScript, no frameworks, nothing to install first.

| Part | What it is |
|---|---|
| `wizard.sh`, `engine/` | The setup page, looking at the computer, installing and restoring |
| `modules/` | One folder per app: `module.json` (what it is, what to ask) and `compose.yml` |
| `modules/watch/` | The dashboard, the warnings, the Telegram bots and the updates |
| `modules/backup/` | The nightly backup |
| `tests/` | The tests: `python3 -m unittest discover tests` |

- **Adding an app:** look at `modules/mealie` for a small example.
- **Changing an app on your own server:** put your change in `compose.override.yml` in that app's folder. The wizard never touches that file.

## How it was made

I'm not a programmer. I decided what it should do, what it must never do, and what a beginner should see. [Claude](https://claude.com/claude-code) wrote the code. It was installed, broken and fixed again on virtual computers, many times, before it came here.
