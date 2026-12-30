"use strict";
// Find and change anything: the wizard's own pages, apps off and on, AI models, the morning news, versions and the computer's own programs.
const MORE = {};
const sure = (title, text, yes, go, kind = "main") => sheet(h("h3", {}, title), [].concat(text).map((t) => h("p", {}, t)), h("div", { class: "btns" }, btn(yes, go, kind), btn("Cancel", shut)));
const jump = (k) => { shut(); const e = $("#s-" + k); if (e) { e.scrollIntoView({ behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth" }); } };
const pickOne = (label, value, options, onchange) => h("label", { class: "field" }, h("span", { class: "small" }, label), h("select", { onchange: (e) => onchange(e.target.value) }, options.map(([v, t]) => h("option", { value: v, selected: v === value }, t))));

// ── the wizard, inside this page ──
function wizard(where) {                                             // where: apps, access, storage, details, add/ID, apps/ID, details/ID
  const go = async () => {
    sheet(h("h3", {}, "Opening the wizard…"), h("p", {}, "This can take half a minute."));
    let r;
    try { r = await send("setup", ""); } catch { r = { text: "No connection with the server." }; }
    if (!r) { full = false; return login(); }
    if (!r.ok) return sheet(h("h3", {}, "That didn't work"), h("p", {}, r.text), h("div", { class: "btns" }, btn("Close", shut)));
    location.assign("/setup/#" + where);
  };
  const login = () => sheet(passForm(go, "Password", "The wizard can change everything, so it asks for your password, once on this device."), h("div", { class: "btns" }, btn("Cancel", shut)));
  return full ? go() : login();
}

// ── find anything ──
function things() {
  const L = [], add = (t, s, k, go) => L.push({ t, s, k: `${t} ${s} ${k}`.toLowerCase(), go }), has = (id) => id in (D.settings || {});
  for (const a of D.apps) {
    if (a.url) add("Open " + a.title, a.tagline, "start use address", () => window.open(a.url, "_blank", "noopener"));
    add(a.title, "Restart, log, help, switch off, version", "app stop turn off on start update remove delete uninstall version logs", () => appSheet(a.id));
    for (const s of D.settings[a.id] || []) add(`${a.title}: ${s}`, "Change it in the wizard", "setting settings change", () => wizard("details/" + a.id));
  }
  for (const a of D.more || []) add("Add " + a.title, a.tagline, "install new app download get " + a.about, () => moreSheet(a.id));
  add("Folders and drives", "Where every kind of file goes", "storage disk move place movies photos music documents backup location connect drive", () => wizard("storage"));
  add("Who can reach it", "Home network, Tailscale, security updates", "access network address remote outside wifi ssh lan", () => wizard("access"));
  add("Your login and password", "For the dashboard and new apps", "account email user name change", () => wizard("details"));
  add("Graphics card or processor", "Per app, in the wizard", "gpu cpu nvidia hardware faster", () => wizard("apps"));
  add("Updates and versions", "Every app, and what updates by itself", "newest version upgrade night automatic", everySheet);
  if (D.programs) add("Docker, Tailscale, graphics driver, system", "Versions and updates of the computer itself", "nvidia apt ubuntu upgrade security package", () => jump("programs"));
  if (D.models) add("AI models", "Which ones fit, download, remove", "ollama llm chat gpu model size", () => jump("models"));
  if (D.news) { add("Morning news", "Topics, stations, time, language", "rss headlines report", () => jump("news")); add("Morning news: voice message", "Hear it instead of reading it", "speak spoken audio sound listen read out loud language", () => newsSheet()); }
  for (const s of (D.settings || {}).watch || []) add("Dashboard: " + s, "Change it in the wizard", "setting telegram", () => wizard("details/watch"));
  if (has("backup")) { add("Backup: where and what", "Change it in the wizard", "restore copy safe nightly", () => wizard("storage")); add("Back up now", "Takes a few minutes", "restore copy safe", () => act("backup", "")); }
  add("Telegram bots", "What they write about, commands, another bot", "message warning notification phone", () => jump("bots"));
  if (D.people) add("People", "Who may use the bot", "family friends account whitelist allow", () => jump("people"));
  add("Server manual", "Checks, fixes, commands", "help problem broken how", () => help("server"));
  add("Restart the server or Docker", "The safe way", "reboot off hang frozen slow", () => jump("rescue"));
  return L;
}
let query = "";
MORE.find = {
  of: () => [D.apps.map((a) => a.id), (D.more || []).map((a) => a.id), !!D.models, !!D.news, !!D.people, !!D.programs],
  draw: () => {
    const out = h("div", { class: "list", hidden: true }), inp = h("input", { type: "search", placeholder: "What are you looking for? For example: camera", "aria-label": "Find anything", autocomplete: "off" });
    const show = () => {
      query = inp.value; const w = query.toLowerCase().split(/\s+/).filter(Boolean), hit = w.length ? things().filter((x) => w.every((y) => x.k.includes(y))) : [];
      hit.sort((a, b) => w.every((y) => b.t.toLowerCase().includes(y)) - w.every((y) => a.t.toLowerCase().includes(y)));
      out.hidden = !w.length;
      out.replaceChildren(...(hit.length ? hit.slice(0, 12).map((x) => h("button", { class: "row hit", onclick: x.go }, h("span", { class: "fill" }, h("b", {}, x.t), h("span", { class: "small line" }, x.s)), h("span", { "aria-hidden": "true" }, "›"))) : [h("div", { class: "row small" }, "Nothing found. Try another word.")]));
    };
    inp.value = query; inp.addEventListener("input", show); setTimeout(show);
    return [h("h2", {}, "Find or change anything"), inp, out, h("div", { class: "btns quick" }, btn("➕ Add an app", addSheet), btn("🧰 Apps and settings", () => wizard("apps")), btn("📁 Folders and drives", () => wizard("storage")), btn("⬆️ Versions", everySheet),
      D.models ? btn("🧠 AI models", () => jump("models")) : null, D.news ? btn("📰 News", () => jump("news")) : null, btn("🤖 Bots", () => jump("bots")), D.people ? btn("👥 People", () => jump("people")) : null, btn("🛟 Rescue", () => jump("rescue")))];
  },
};
const uses = (a) => `up to ${a.ram_mb >= 1000 ? (a.ram_mb / 1000).toFixed(1) + " GB" : (a.ram_mb || 0) + " MB"} memory, ${a.disk_gb || 1} GB download` + (a.needs.length ? `. Comes with ${a.needs.join(" and ")}` : "");
function addSheet() {
  const l = D.more || [];
  sheet(h("h3", {}, "Add an app"), l.length ? CATS.map(([c, t]) => { const m = l.filter((a) => a.category === c); return m.length ? [h("h2", {}, t), m.map((a) => h("div", { class: "row" }, h("div", { class: "fill" }, h("b", {}, a.title), h("div", { class: "small" }, a.tagline), h("div", { class: "small" }, uses(a))), btn("Look", () => moreSheet(a.id))))] : null; }) : h("p", {}, "You have everything there is."), h("div", { class: "btns" }, btn("Close", shut)));
}
function moreSheet(id) {
  const a = D.more.find((x) => x.id === id);
  sheet(h("h3", {}, a.title), h("p", {}, a.about), h("p", { class: "small" }, uses(a)), h("p", {}, "The wizard opens with this app ticked. Go through its pages, and press Install at the end. Your other apps stay as they are."),
    h("div", { class: "btns" }, btn("Add it", () => wizard("add/" + id), "main"), btn("Back", addSheet)));
}

// ── one app: what the ⋯ button shows on top of the rest ──
function appMore(a) {
  const u = (D.updates.all || []).find((x) => x.id === a.id), again = () => keep(() => appSheet(a.id)), set = (D.settings[a.id] || []).length;
  if (!u) return h("div", { class: "btns" }, btn("Settings", () => wizard("apps/" + a.id)));
  return [h("div", { class: "row small" }, u.version ? `Version ${u.version}. ` : "", u.ready ? "A newer one is waiting." : u.looked ? `Newest one, looked ${ago(u.looked)}.` : "Not looked for a newer one yet."),
    D.updates.night ? sw(u.auto, "Updates by itself at night", (on) => change("auto", a.id, { on }, again)) : null, u.why && !u.auto ? h("p", { class: "small" }, "By hand is better here: " + u.why + ".") : null,
    h("div", { class: "btns" }, btn("⚙️ Settings", () => wizard((set ? "details/" : "apps/") + a.id)),
      a.state === "off" ? btn("Switch on", () => act("on", a.id), "main") : btn("Switch off", () => act("off", a.id, `Switch ${a.title} off? It stays off until you switch it on here, also after a restart. Everything in it is kept, and its memory comes free.`)),
      btn("Remove", () => sure(`Remove ${a.title}?`, ["The wizard opens at this app. Take its tick away, go on to Check, and press Install. It's switched off and leaves this page.", "Its files and settings stay on the drive, so you can take it back later. To only stop it for a while, use Switch off."], "Open the wizard", () => wizard("apps/" + a.id)), "danger"))];
}

// ── every version ──
function everySheet() {
  const U = D.updates, again = () => keep(everySheet);
  sheet(h("h3", {}, "Every app and its version"), h("p", { class: "small" }, U.checked ? `Looked for newer ones ${ago(U.checked)}, at the makers' own download place.` : "Not looked yet."),
    sw(U.night, "Update apps by themselves at night", (on) => change("auto", "", { on }, again)), h("p", { class: "small" }, "One at a time, with a copy of the app's data first. If the new one doesn't work, the old one comes back."), h("h2", {}, U.night ? "By itself, per app" : "Apps"),
    U.all.map((u) => { const text = [h("b", {}, u.title), h("span", { class: "small line" + (u.ready ? " warn" : "") }, (u.version || "no version number") + (u.off ? ", switched off" : u.ready ? ", a newer one is waiting" : u.looked ? ", newest" : ""))]; return U.night ? sw(u.auto, text, (on) => change("auto", u.id, { on }, again)) : h("div", { class: "row" }, h("div", { class: "fill" }, text)); }),
    h("div", { class: "btns" }, btn(U.checking ? "Checking…" : "Check now", () => act("check", ""), "main", U.checking || U.busy), btn("Close", shut)));
}
MORE.programs = {
  of: () => D.programs && { ...D.programs, looked: ago(D.programs.looked), when: ago((D.programs.result || {}).at) },
  draw: (P) => {
    if (!P) return null;
    const ask = { docker: "Every app is away for a minute or two.", tailscale: "If you're away from home, this page can be gone for a moment.", nvidia: "Restart the server afterwards. Until then, apps that use the graphics card may not find it.", system: "This can take ten minutes. Sometimes the server wants a restart afterwards; this page tells you." };
    return [h("h2", {}, "The computer itself"), h("div", { class: "list" }, P.items.map((x) => h("div", { class: "row" }, h("div", { class: "fill" }, h("b", {}, x.title), h("div", { class: "small" }, x.new && x.new !== x.have ? `${x.have} → ${x.new}` : x.have),
      x.count ? h("div", { class: "small warn" }, x.id === "system" ? `${x.count} part${x.count > 1 ? "s" : ""} can be updated` + (x.security ? `, ${x.security} for security` : "") : "a newer one is there") : h("div", { class: "small ok" }, "newest")),
      x.count ? btn(P.busy === x.id ? "Updating…" : "Update", () => act("program", x.id, `Update ${x.id === "system" ? "the system" : x.title} now? ${ask[x.id]} There's no way back like with the apps, so do it when you have a moment.`), "", !!P.busy) : null)),
      P.result ? h("div", { class: "row small" }, P.result.ok ? "✅" : "❌", h("span", { class: "fill" }, P.result.text), h("span", { class: "end" }, P.when)) : null, P.error ? h("div", { class: "row small bad" }, P.error) : null,
      h("div", { class: "row small" }, h("span", { class: "fill" }, P.busy === "look" ? "Looking…" : P.busy ? "Busy. This can take a few minutes." : `Last looked: ${P.looked}. Every night again.`), btn("Look now", () => act("program", "look"), "", !!P.busy)))];
  },
};

// ── AI models ──
const FIT = { good: ["✓", "ok"], tight: ["△", "warn"], slow: ["△", "warn"], heavy: ["⚠️", "bad"], no: ["⚠️", "bad"] };
const fit = (x) => [h("span", { class: "small line " + FIT[x.fit][1] }, `${FIT[x.fit][0]} ${x.says}`), h("span", { class: "small line" }, `${x.gb} GB to download, needs about ${Math.round(x.need)} GB of memory`)];
const here = (n) => D.models.have.some((x) => x.name === n || x.name === n + ":latest");
MORE.models = {
  of: () => D.models && { ...D.models, looked: null, getting: D.models.getting && D.models.getting.name },
  draw: (M) => {
    if (!M) return null;
    const last = M.have.length === 1;
    return [h("h2", {}, "AI models"), h("div", { class: "list" }, M.off ? h("div", { class: "row small" }, "The local AI is switched off.") : !M.up ? h("div", { class: "row small bad" }, "The local AI doesn't answer. Is it running?") : null,
      M.have.map((x) => h("div", { class: "row" }, h("div", { class: "fill" }, h("b", {}, x.name), h("div", { class: "small" }, `${x.gb} GB on the drive` + (x.in_use ? (x.card > 95 ? ", working on the graphics card now" : x.card > 4 ? `, working now, ${x.card}% on the graphics card` : ", working on the processor now") : "")), x.new ? h("div", { class: "small warn" }, "a newer build is there") : null),
        h("div", { class: "btns" }, x.new ? btn("Update", () => change("model-get", x.name, null, shut), "", !!M.getting) : null, btn("Remove", () => sure(`Remove ${x.name}?`, `That frees ${x.gb} GB. You can download it again any time.` + (last ? " It's your only one: without a model the chat can't answer." : ""), "Remove", () => change("model-remove", x.name, null, shut), "danger"))))),
      M.up && !M.have.length && !M.getting ? h("div", { class: "row small" }, "None yet, so the chat can't answer.") : null,
      M.getting ? h("div", { class: "row" }, h("div", { class: "fill" }, h("b", {}, M.getting), h("div", { class: "small", "data-getting": "" }, "…")), btn("Stop", () => change("model-stop", "", null, shut)), h("div", { class: "full", "data-bar": "" })) : null,
      h("div", { class: "row" }, h("span", { class: "fill small" }, M.why + (M.auto ? ` Best fit: ${M.auto}.` : " That's too little for even the smallest one.")), btn("+ Get another", () => modelsSheet(), "", !M.up)))];
  },
};
function modelsSheet(err = "") {
  const M = D.models, inp = h("input", { placeholder: "qwen3:32b", "aria-label": "Name of another model", autocapitalize: "off", autocomplete: "off", spellcheck: "false" }), look = () => change("model-look", inp.value, null, (r) => (r.ok ? modelSheet(D.models.looked) : modelsSheet(r.text)));
  sheet(h("h3", {}, "Get an AI model"), h("p", {}, M.why), h("p", { class: "small" }, "It's your computer: every size can be downloaded, also the ones we don't recommend."),
    M.list.map((x) => h("button", { class: "row hit", onclick: () => modelSheet(x) }, h("span", { class: "fill" }, h("b", {}, `${x.label} · ${x.name}`), x.name === M.auto ? h("span", { class: "small ok" }, "  ★ recommended") : null, here(x.name) ? h("span", { class: "small" }, "  you have it") : null, h("span", { class: "small line" }, x.text), fit(x)), h("span", { "aria-hidden": "true" }, "›"))),
    h("h2", {}, "Any other one"), h("p", { class: "small" }, "Copy its name from ", h("a", { href: "https://ollama.com/library", target: "_blank", rel: "noreferrer noopener" }, "ollama.com/library"), ", with the part after the colon."),
    h("form", { onsubmit: (e) => { e.preventDefault(); look(); } }, inp, err ? h("p", { class: "small bad", role: "alert" }, err) : null, h("div", { class: "btns" }, h("button", { class: "btn" }, "What does it need?"), btn("Close", shut))));
  if (err) inp.focus();
}
function modelSheet(x) {
  const bad = ["heavy", "no"].includes(x.fit), free = D.models.free, room = free - x.gb;
  sheet(h("h3", {}, x.name), x.text ? h("p", {}, x.text) : null, h("div", { class: "parts" }, [["To download", `${x.gb} GB`], ["Room on the drive", `${free} GB free` + (room > 5 ? `, ${Math.round(room)} GB left afterwards` : ", too little for this one")], ["Memory it needs", `about ${Math.round(x.need)} GB`]].map(([a, b]) => h("div", { class: "row" }, a, h("span", { class: "end" }, b)))),
    h("p", { class: "small " + FIT[x.fit][1] }, `${FIT[x.fit][0]} ${x.says}`), here(x.name) ? h("p", {}, "You have this one already.") : null,
    h("div", { class: "btns" }, btn(bad ? "Download it anyway" : "Download", () => change("model-get", x.name, null, (r) => (r.ok ? jump("models") : modelsSheet())), bad ? "danger" : "main", here(x.name) || room <= 5 || !!D.models.getting), btn("Back", () => modelsSheet())), D.models.getting ? h("p", { class: "small" }, "Another one is still coming in. One at a time.") : null);
}
function gettingBar(G) {
  const t = document.querySelector("[data-getting]"), b = document.querySelector("[data-bar]");
  if (!t || !G) return;
  t.textContent = `${G.text}: ${(G.got / 1e9).toFixed(1)} of ${(G.total / 1e9).toFixed(1)} GB` + (G.left ? `, about ${left(G.left)} left` : "");
  if (!b.firstChild) b.replaceChildren(bar(0, true));
  b.querySelector("i").style.width = G.pct + "%";
}

// ── the morning news ──
MORE.news = {
  of: () => D.news && { ...D.news, stations: 0, found: 0, last: D.news.last && { ...D.news.last, at: ago(D.news.last.at) } },
  draw: (N) => {
    if (!N) return null;
    const model = N.model || N.best, r = N.last;
    return [h("h2", {}, "Morning news"), h("div", { class: "list" }, h("div", { class: "row" }, h("div", { class: "fill" }, h("b", {}, N.on ? `Every morning at ${N.at}` : "Switched off"), h("div", { class: "small" }, `In ${N.lang}, by ${model || "no model yet: download one under AI models"}` + (N.voice.on ? `. Voice message in ${N.voice.speak}` : ""))), btn("Change", newsSheet)),
      N.topics.map((t) => h("div", { class: "row" }, h("div", { class: "fill" }, h("b", {}, t.title), h("div", { class: "small" }, t.on ? t.feeds.map((f) => f.name).join(", ") : "off")), btn("Change", () => topicSheet(t)))), h("div", { class: "row" }, btn("+ Add a topic", addTopic)),
      r && r.bad ? h("div", { class: "row small bad" }, r.bad) : null, r && r.voice && (r.voice.bad || r.voice.note) ? h("div", { class: "row small warn" }, r.voice.bad || r.voice.note) : null,
      N.voice.getting ? h("div", { class: "row small" }, gettingVoice(N.voice)) : N.voice.on && N.voice.bad ? h("div", { class: "row small bad" }, N.voice.bad) : null,
      h("div", { class: "row" }, h("span", { class: "fill small", role: "status" }, N.now ? N.now + "…" : r ? `Last one made ${r.at}` + (r.took ? `, in ${left(r.took)}` : "") : "None made yet."), h("div", { class: "btns" }, r && r.took ? btn("Read it", () => page("", "news")) : null, r && r.voice && r.voice.secs && !N.now ? btn("🔊 Listen", () => listen("The news", "")) : null, btn(N.now ? "Busy…" : "Make one now", () => change("news-now", "", {}, shut), "", !!N.now))))];
  },
};
function newsSheet() {
  const N = D.news, set = (o) => change("news-set", "", o, () => keep(newsSheet)), at = h("input", { type: "time", value: N.at, "aria-label": "When" });
  at.addEventListener("change", () => at.value && set({ at: at.value }));
  sheet(h("h3", {}, "Morning news"), sw(N.on, "Make it every morning", (on) => set({ on })), h("label", { class: "field" }, h("span", { class: "small" }, "When"), at), pickOne("Language", N.lang, N.langs.map((x) => [x, x]), (lang) => set({ lang })),
    pickOne("AI model", N.model, [["", "The best one that's here" + (N.best ? ` (${N.best})` : "")], ...N.models.map((x) => [x, x])], (model) => set({ model })),
    voicePart(N), h("p", { class: "small" }, "It's made half an hour early. Which bot brings it is chosen under Telegram bots; without a bot it's only here."), h("div", { class: "btns" }, btn("Close", shut)));
}
const gettingVoice = (V) => `Getting the voice. ${V.getting.text}` + (V.getting.got ? `: ${Math.round(V.getting.got / 1e6)} of ${Math.round(V.getting.total / 1e6)} MB` : "…");
function listen(title, which) {
  sheet(h("h3", {}, "🔊 " + title), h("audio", { controls: "", preload: "auto", src: "/api/voice?a=" + which + "&t=" + Date.now() }), h("p", { class: "small" }, "No sound? An older iPhone or Mac can't play this kind of file here. In Telegram it works."), h("div", { class: "btns" }, btn("Close", shut)));
}
function voicePart(N) {
  const V = N.voice, set = (o) => change("news-voice", "", o, () => keep(newsSheet)), L = V.langs.find((x) => x.lang === V.speak), other = N.topics.some((t) => t.on && (t.lang || N.lang) !== V.speak);
  return [h("h2", {}, "Voice message"),
    sw(V.on, "Also as a voice message", (on) => (on && V.mb ? sure("Voice message", [`This downloads about ${V.mb} MB: a program that reads out loud, and a voice. It runs on this computer, without internet.`, `The voice comes from ${V.speak === "English" ? "Kokoro" : "Piper"} (licence: ${L.licence}).`], "Download", () => set({ on })) : set({ on }))),
    pickOne("Spoken language", V.speak, V.langs.map((x) => [x.lang, x.lang + (x.here ? "" : ` (${x.mb} MB to download)`)]), (speak) => set({ speak })),
    V.speak === "English" ? pickOne("English voice", V.who, V.english, (who) => set({ who })) : null,
    V.getting ? h("p", { class: "small" }, gettingVoice(V)) : V.on && V.bad ? h("p", { class: "small bad" }, V.bad) : null,
    other ? h("p", { class: "small" }, `Some of your text isn't in ${V.speak}. For the voice the AI translates it. A small AI makes mistakes in that, also in numbers and places: believe the text, not the voice. It's best when both are in the same language.`) : null,
    h("p", { class: "small" }, "The text always comes first, and also when the voice fails. " + V.credit),
    h("div", { class: "btns" }, V.ready ? btn("Let me hear it", (e) => { e.target.disabled = true; e.target.textContent = "One moment…"; change("news-voice-try", "", null, (r) => (r.ok ? listen(V.speak, "sample") : newsSheet())); }) : null,
      V.here ? btn("Remove the voice", () => sure("Remove the voice?", "The news stays, as text. You can download the voice again any time.", "Remove", () => change("news-voice-remove", "", null, shut), "danger")) : null)];
}
function addTopic() {
  sheet(h("h3", {}, "Add a topic"), D.news.ready.map((t) => h("button", { class: "row hit", onclick: () => change("news-topic", t.id, { ...t, on: true }, (r) => r.ok && jump("news")) }, h("span", { class: "fill" }, h("b", {}, t.title), h("span", { class: "small line" }, t.feeds.map((f) => f.name).join(", "))), "+")),
    h("div", { class: "btns" }, btn("Make my own", () => topicSheet({ id: "", title: "", on: true, lang: "", feeds: [], words: [], skip: [] }), "main"), btn("Close", shut)));
}
function topicSheet(t, err = "") {
  const N = D.news, isNew = !N.topics.some((x) => x.id === t.id), field = (label, value, ph, k) => { const i = h("input", { placeholder: ph, spellcheck: "false" }); i.value = value; i.addEventListener("input", () => (k(i.value))); return h("label", { class: "field" }, h("span", { class: "small" }, label), i); };
  const has = (u) => t.feeds.some((f) => f.url === u), own = t.feeds.filter((f) => !N.stations.some(([, u]) => u === f.url)).map((f) => [f.name, f.url]), site = h("input", { placeholder: "www.example.com", "aria-label": "Address of a news site", autocapitalize: "off", spellcheck: "false" });
  const again = (e = "") => keep(() => topicSheet(t, e)), flip = (n, u) => sw(has(u), n, (on) => { t = { ...t, feeds: on ? [...t.feeds, { name: n, url: u }] : t.feeds.filter((f) => f.url !== u) }; again(); });
  sheet(h("h3", {}, isNew ? "New topic" : t.title), isNew ? null : sw(t.on, "In the report", (on) => { t = { ...t, on }; again(); }), field("Name", t.title, "🚲 Cycling", (v) => (t = { ...t, title: v })), pickOne("Language", t.lang, [["", `The usual one (${N.lang})`], ...N.langs.map((x) => [x, x])], (v) => (t = { ...t, lang: v })),
    field("Only headlines with one of these words (empty = everything)", [].concat(t.words).join(", "), "tour, race, \"bike\"", (v) => (t = { ...t, words: v })), field("Never with these words", [].concat(t.skip).join(", "), "", (v) => (t = { ...t, skip: v })),
    h("h2", {}, "Stations"), [...own, ...N.stations.filter(([, u]) => has(u)), ...N.stations.filter(([, u]) => !has(u))].map(([n, u]) => flip(n, u)),
    h("h2", {}, "Another news site"), h("form", { onsubmit: (e) => { e.preventDefault(); change("news-find", site.value, null, (r) => { const f = D.news.found; if (r.ok && f && !has(f.url)) t = { ...t, feeds: [...t.feeds, { name: f.name, url: f.url }] }; again(r.ok ? "" : r.text); if (r.ok && f) toast(`Added ${f.name}: “${f.headlines[0]}”`, 8000); }); } }, site, h("div", { class: "btns" }, h("button", { class: "btn" }, "Find its headlines"))),
    err ? h("p", { class: "small bad", role: "alert" }, err) : null, h("div", { class: "btns" }, btn("Save", () => change("news-topic", t.id, t, (r) => (r.ok ? shut() : again(r.text))), "main"), isNew ? null : btn("Remove", () => change("news-remove", t.id, null, shut), "danger"), btn("Cancel", shut)));
}
