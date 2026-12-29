"use strict";
// The dashboard. Every part of the page is only drawn again when something in it changed; the moving numbers are changed in place.
const $ = (s) => document.querySelector(s);
function h(tag, a, ...kids) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(a || {})) if (v === false || v == null) continue; else if (k.startsWith("on")) e.addEventListener(k.slice(2), v); else e.setAttribute(k, v === true ? "" : v);
  for (const c of kids.flat(9)) if (c != null && c !== false) e.append(c.nodeType ? c : document.createTextNode(c));
  return e;
}
const CATS = [["media", "Watch, listen and read"], ["photos", "Photos"], ["home", "Home and paperwork"], ["house", "Smart home and cameras"], ["tools", "Tools"], ["care", "Looking after the server"]];
const SAY = { off: "switched off", ok: "running", starting: "starting", bad: "not well", down: "down", unknown: "installed by you" };
const gb = (n) => (n >= 1e12 ? (n / 1e12).toFixed(1) + " TB" : (n / 1e9).toFixed(n >= 1e11 ? 0 : 1) + " GB"), gib = (n) => (n / 2 ** 30).toFixed(1) + " GB";
const clock = (t) => new Date(t * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
const ago = (t) => { if (!t) return "never"; const s = Date.now() / 1000 - t; return s < 90 ? "just now" : s < 5400 ? Math.round(s / 60) + " min ago" : s < 129600 ? Math.round(s / 3600) + " h ago" : Math.round(s / 86400) + " days ago"; };
const dur = (s) => { const d = Math.floor(s / 86400), u = Math.floor((s % 86400) / 3600); return d ? `${d}d ${u}h` : `${u}h ${Math.floor((s % 3600) / 60)}m`; };
const left = (s) => (s >= 60 ? Math.round(s / 60) + " min" : s + " s");
let D = null, full = false, timer, tick, drawn = {}, T = {};
const X = window.EXTRA || {};

// ── talking to the server ──
async function get(p) {
  const r = await fetch("/api/" + p, { cache: "no-store" });
  if (r.status === 401) throw Object.assign(new Error("login"), { login: true });
  if (!r.ok) throw new Error("answer " + r.status);
  return r.json();
}
const post = (p, b) => fetch("/api/" + p, { method: "POST", headers: { "Content-Type": "application/json", "X-Home": "1" }, body: JSON.stringify(b) });
function toast(t, ms = 6000) { const e = $("#toast"); e.textContent = t; e.className = "toast on"; clearTimeout(e.t); e.t = setTimeout(() => (e.className = "toast"), ms); }

// ── the sheet that slides in ──
function sheet(...kids) { const s = $("#sheet"); s.replaceChildren(...kids.flat(9).filter(Boolean)); if (!s.open) s.showModal(); s.scrollTop = 0; return s; }
const shut = () => $("#sheet").close();
$("#sheet").addEventListener("click", (e) => { if (e.target === e.currentTarget) shut(); });
const btn = (text, onclick, kind = "", off = false) => h("button", { class: "btn " + kind, onclick, disabled: off }, text);
function passForm(done, title, text) {
  const inp = h("input", { type: "password", autocomplete: "current-password", "aria-label": "Password" }), err = h("p", { class: "small bad", role: "alert" });
  setTimeout(() => inp.focus(), 50);
  return h("form", { onsubmit: async (e) => { e.preventDefault(); let r; try { r = await (await post("login", { password: inp.value })).json(); } catch { r = { text: "No connection with the server." }; } if (r.ok) { full = true; done(); } else { err.textContent = r.text; inp.select(); } } },
    h("h3", {}, title), h("div", { class: "small" }, text), inp, err, h("div", { class: "btns" }, h("button", { class: "btn main" }, "Log in")));
}
function act(action, target, ask) {
  const go = async () => {
    shut(); toast("Working…", 60000);
    let r, j;
    try { r = await post("act", { action, target }); j = await r.json(); } catch { return toast("❌ No connection with the server."); }
    if (r.status === 401) { full = false; return login(); }
    toast((j.ok ? "✅ " : "❌ ") + j.text); setTimeout(load, 1200);
  };
  const login = () => sheet(passForm(go, "Password", "Changing something needs your password, once on this device."), h("div", { class: "btns" }, btn("Cancel", shut)));
  const run = () => (full ? go() : login());
  if (!ask) return run();
  sheet(h("h3", {}, "Are you sure?"), h("p", {}, ask), h("div", { class: "btns" }, btn("Yes", run, "main"), btn("Cancel", shut)));
}

// ── bots and people: a sheet that stays open while you switch things ──
const send = async (action, target, data) => { const r = await post("act", { action, target, data }); return r.status === 401 ? null : r.json(); };
async function change(action, target, data, then) {                // then(answer) draws the sheet again, with what's true now
  let j;
  try { j = await send(action, target, data); } catch { return toast("❌ No connection with the server."); }
  if (!j) { full = false; return sheet(passForm(() => change(action, target, data, then), "Password", "Changing something needs your password, once on this device."), h("div", { class: "btns" }, btn("Cancel", shut))); }
  try { D = await get("all"); draw(); } catch { /* the next look gets it */ }
  if (!j.ok || j.text !== "Saved.") toast((j.ok ? "✅ " : "❌ ") + j.text, 9000);
  then(j);
}
const sw = (on, text, flip, off) => h("button", { class: "row sw", role: "switch", "aria-checked": on ? "true" : "false", disabled: off, onclick: (e) => { e.currentTarget.disabled = true; flip(!on); } }, h("span", { class: "fill" }, text), h("i", { "aria-hidden": "true" }));
const out = (href, text, kind = "") => h("a", { class: "btn " + kind, href, target: "_blank", rel: "noreferrer noopener" }, text);
const flipped = (list, k, on) => (on ? [...list, k] : list.filter((x) => x !== k));
function keep(f) { const s = $("#sheet"), y = s.scrollTop; f(); s.scrollTop = y; }
function botSheet(id) {
  const B = D.bots, b = B.bots.find((x) => x.id === id), again = () => keep(() => botSheet(id));
  if (!b) return shut();
  const set = (k) => sw(b.can.includes(k[0]), k[1], (on) => change("bot-set", id, { can: flipped(b.can, k[0], on) }, again));
  sheet(h("h3", {}, "🤖 " + b.name), b.trouble ? h("p", { class: "small bad" }, "⚠️ " + b.trouble) : null, h("div", { class: "small" }, "Only you get warnings and can use the commands." + (b.wish ? " People you let in reach the wishlist, nothing else." : "")),
    B.wishlist ? [h("h2", {}, "Wishlist"), b.wish ? h("div", { class: "row small" }, "✅ The wishlist lives in this bot." + (B.bots.length > 1 ? " To move it, open another bot." : "")) :
      h("div", { class: "row" }, h("span", { class: "fill small" }, "The wishlist lives in another bot."), btn("Move it here", () => sheet(h("h3", {}, "Move the wishlist?"), h("p", {}, `The wishlist goes to ${b.name}. The wishes and people stay, but everybody has to open the new bot once and press Start. They're told in the old one.`),
        h("div", { class: "btns" }, btn("Yes", () => change("bot-wish", id, null, again), "main"), btn("Cancel", again)))))] : null,
    h("h2", {}, "It writes to you when"), B.messages.map(set), h("h2", {}, "Commands you can send it"), B.commands.map((c) => set([c[0], `${c[1]}  /${c[0]}`])),
    h("div", { class: "btns" }, b.link ? out(b.link, "Open in Telegram", "main") : null, b.wizard ? null : btn("Take it away", () => sheet(h("h3", {}, "Are you sure?"), h("p", {}, `Take ${b.name} away from this server?`), h("div", { class: "btns" }, btn("Yes", () => change("bot-remove", id, null, shut), "danger"), btn("Cancel", again))), "danger"), btn("Close", shut)),
    b.wizard ? h("p", { class: "small" }, "This bot was set in the wizard. To take it away or change its token, run the wizard again.") : null);
}
const JOBS = [["server", "The server: warnings and commands"], ["warnings", "Only warnings"], ["wishlist", "Only the wishlist, for family and friends"], ["empty", "I choose it myself afterwards"]];
function addBot(token = "", job = "", err = "") {
  const B = D.bots, first = !B.bots.some((b) => b.can.length), inp = h("input", { autocomplete: "off", autocapitalize: "off", spellcheck: "false", "aria-label": "Token", placeholder: "123456789:AAE…" });
  inp.value = token; job = job || (first ? "server" : B.wishlist && !B.bots.some((b) => b.wish && !b.can.length) ? "wishlist" : "empty");
  const jobs = JOBS.filter(([k]) => k !== "wishlist" || B.wishlist).map(([k, t]) => h("label", { class: "row" }, h("input", { type: "radio", name: "job", value: k, checked: k === job }), h("span", { class: "fill" }, t)));
  sheet(h("h3", {}, "Add a Telegram bot"), h("p", {}, "1. In Telegram, open ", h("a", { href: "https://t.me/BotFather", target: "_blank", rel: "noreferrer noopener" }, "@BotFather"), " and send /newbot. Choose a name, and copy the token it gives you."),
    h("p", {}, "2. Paste the token here. Use a new bot, not one that another program uses already."), inp, h("h2", {}, "What is it for?"), jobs, h("p", { class: "small bad", role: "alert" }, err),
    h("div", { class: "btns" }, btn("Next", (e) => { const t = inp.value.trim(), j = document.querySelector("input[name=job]:checked").value; e.currentTarget.disabled = true; change("bot-add", t, { job: j }, (r) => (r.ok ? waitBot() : addBot(t, j, r.text))); }, "main"), btn("Cancel", shut)));
}
let waiting;
function waitBot() {
  clearTimeout(waiting);
  const n = D.bots.new;
  if (!n) return shut();
  if (n.done) { change("bot-stop", "", null, () => botSheet(n.id)); return; }
  sheet(h("h3", {}, "Is it yours?"), h("p", {}, `3. Open ${n.name} with this button and press Start. That shows the bot it may write to you.`), h("div", { class: "btns" }, out(n.link, "Open " + n.name, "main")), h("p", { class: n.text ? "small bad" : "small", role: "status" }, n.text || "Waiting for you to press Start…"),
    h("div", { class: "btns" }, btn("Stop", () => change("bot-stop", "", null, shut))));
  const s = $("#sheet"), mine = s.firstChild;
  const look = async () => {
    if (!s.open || s.firstChild !== mine) return;
    try { D = await get("all"); } catch { /* again in a moment */ }
    const x = D.bots.new;
    if (s.firstChild !== mine) return;
    if (!x || x.done || x.text !== n.text) waitBot(); else waiting = setTimeout(look, 2000);
  };
  waiting = setTimeout(look, 2000);
}
function personSheet(id) {
  const P = D.people, p = P.people.find((x) => x.id === id), again = () => keep(() => personSheet(id));
  if (!p) return shut();
  const inp = h("input", { "aria-label": "Name", maxlength: 40 }); inp.value = p.name;
  sheet(h("h3", {}, p.name), sw(p.on, `May use ${P.what}`, (on) => change("person", id, { on }, again)),
    p.on ? P.rights.map(([k, t]) => sw(p.can.includes(k), t, (on) => change("person", id, { can: flipped(p.can, k, on) }, again))) : h("p", { class: "small" }, "Locked out. The bot doesn't answer them, and they aren't told."),
    h("h2", {}, "Name"), h("form", { onsubmit: (e) => { e.preventDefault(); change("person", id, { name: inp.value }, again); } }, inp, h("div", { class: "btns" }, h("button", { class: "btn" }, "Save the name"))),
    h("div", { class: "btns" }, btn("Remove", () => sheet(h("h3", {}, "Are you sure?"), h("p", {}, P.gone || `Remove ${p.name}, and their wishes? To only lock them out, use the switch instead.`), h("div", { class: "btns" }, btn("Yes", () => change("person", id, { remove: true }, shut), "danger"), btn("Cancel", again))), "danger"), btn("Close", shut)));
}
const addPerson = () => sheet(h("h3", {}, "Add somebody"), D.people.bot ? h("p", {}, "1. Send them this address: ", h("b", {}, "https://t.me/" + D.people.bot.slice(1))) : h("p", {}, "1. Give them the name of the bot."),
  h("p", {}, "2. They open it in Telegram and press Start."), h("p", {}, "3. They show up here within a minute. Press Let in."), h("p", { class: "small" }, "Until you do, they get nothing from it."), h("div", { class: "btns" }, btn("Close", shut)));

// ── text with headings, lists and code, made safe: nothing in it can become part of the page itself ──
function md(text) {
  const out = []; let code = null;
  const line = (s) => s.split(/(`[^`]+`|\*\*[^*]+\*\*|\[[^\]]+\]\(https?:\/\/[^)\s]+\)|https?:\/\/[^\s<>)]+)/).map((p) => {
    let m;
    if (/^`[^`]+`$/.test(p)) return h("code", {}, p.slice(1, -1));
    if (/^\*\*[^*]+\*\*$/.test(p)) return h("b", {}, p.slice(2, -2));
    if ((m = p.match(/^\[([^\]]+)\]\((https?:\/\/[^)\s]+)\)$/))) return h("a", { href: m[2], target: "_blank", rel: "noreferrer noopener" }, m[1]);
    if (/^https?:\/\//.test(p)) return h("a", { href: p, target: "_blank", rel: "noreferrer noopener" }, p.replace(/^https?:\/\/(github\.com\/)?/, ""));
    return p;
  });
  for (const l of (text || "").split("\n")) {
    if (l.trim().startsWith("```")) { if (code) out.push(h("pre", {}, code.join("\n"))); code = code ? null : []; continue; }
    if (code) { code.push(l); continue; }
    const t = l.trim(), m = t.match(/^(#{1,6}) (.*)/);
    if (m) out.push(h(m[1].length === 1 ? "h1" : "h2", {}, line(m[2]))); else if (/^[-*] /.test(t)) out.push(h("div", {}, "• ", line(t.slice(2)))); else if (t) out.push(h("p", {}, line(t)));
  }
  if (code) out.push(h("pre", {}, code.join("\n")));
  return out;
}
async function page(title, path) {
  const box = h("div", { class: "md" }, "One moment…");
  sheet(title ? h("h3", {}, title) : null, box, h("div", { class: "btns" }, btn("Close", shut)));
  try { box.replaceChildren(...md((await get(path)).text)); } catch (e) { box.textContent = "That didn't load. Is there a connection?"; }
}
const help = (id) => page("", "help?a=" + encodeURIComponent(id));
async function logs(name) {
  const pre = h("pre", { tabindex: 0 }, "One moment…");
  sheet(h("h3", {}, "📜 " + name), h("div", { class: "small" }, "The last lines, newest at the bottom"), pre, h("div", { class: "btns" }, btn("Refresh", () => logs(name)), btn("Close", shut)));
  try { pre.textContent = (await get("logs?c=" + encodeURIComponent(name))).text; } catch { pre.textContent = "That didn't load."; }
  pre.scrollTop = pre.scrollHeight;
}
function appSheet(id) {
  const a = D.apps.find((x) => x.id === id), many = a.containers.length > 1;
  sheet(h("h3", {}, h("span", { class: "dot " + a.state }), " ", a.title), h("div", { class: "small" }, a.tagline),
    h("div", { class: "parts" }, a.containers.map((c) => h("div", { class: "row" }, h("span", { class: "dot " + c.state }), c.name, h("span", { class: "small end" }, c.status)))),
    h("div", { class: "btns" }, a.url ? h("a", { class: "btn main", href: a.url, target: "_blank", rel: "noreferrer noopener" }, "Open") : null,
      a.containers.length && a.state !== "off" ? btn("Restart", () => act("restart", a.id, `Restart ${a.title}? It's away for a moment.`)) : null, btn("❓ Help", () => help(a.id)),
      a.containers.map((c) => btn(many ? "Log: " + c.name : "Log", () => logs(c.name))), many ? a.containers.map((c) => btn("Restart " + c.name, () => act("restart-part", c.name, `Restart only ${c.name}?`))) : null), appMore(a), h("div", { class: "btns" }, btn("Close", shut)));
}

// ── parts of the page ──
function bar(pct, wide, slow) { const i = h("i", { class: slow ? "warn" : pct > 92 && !wide ? "bad" : pct > 78 && !wide ? "warn" : "" }); i.style.width = Math.min(100, pct || 0) + "%"; return h("div", { class: "bar" + (wide ? " wide" : "") }, i); }
function tile(key, name) { const t = { v: h("div", { class: "v" }), s: h("div", { class: "small" }), b: h("div", {}) }; T[key] = t; return h("div", { class: "tile" }, h("div", { class: "small" }, name), t.v, t.s, t.b); }
function put(key, value, sub, pct) {
  const t = T[key]; if (!t) return;
  if (t.v.textContent !== value) t.v.textContent = value;
  if (t.s.textContent !== (sub || "")) t.s.textContent = sub || "";
  if (pct != null) { if (!t.b.firstChild) t.b.replaceChildren(bar(pct)); const i = t.b.querySelector("i"); i.style.width = Math.min(100, pct) + "%"; i.className = pct > 92 ? "bad" : pct > 78 ? "warn" : ""; }
}
const S = {
  problems: { of: () => problems(), draw: (p) => (p.length ? h("div", { class: "list alarm" }, p.map((x) => h("div", { class: "row" }, "🔴 ", x))) : null) },
  server: { of: () => [D.drives.map((d) => [d.mount, d.name]), !!D.live.gpu, D.tailscale === null, !!D.backup, D.host], draw: () => { T = {}; return [h("h2", {}, "Server"), h("div", { class: "grid" }, tile("cpu", "Processor"), tile("ram", "Memory"), D.live.gpu ? tile("gpu", "Graphics card") : null, tile("hot", "Warmest"),
    D.drives.map((d) => tile("drive:" + d.mount, d.name)), tile("up", "On for"), D.tailscale === null ? null : tile("ts", "Tailscale"), tile("docker", "Docker"), D.backup ? tile("backup", "Last backup") : null)]; } },
  extra: { of: () => D.extra, draw: () => (X.draw && D.extra ? X.draw(D.extra, h) : null) },
  stuck: { of: () => D.stuck, draw: (s) => (Object.keys(s || {}).length ? [h("h2", {}, "In the drop folder, needs you"), h("div", { class: "list" }, Object.entries(s).map(([n, x]) => h("div", { class: "row" }, h("div", { class: "fill" }, h("b", {}, (x.virus ? "🦠 " : "") + n), h("div", { class: "small" + (x.virus ? " bad" : "") }, x.why)))))] : null) },
  drops: { of: () => D.drops && D.drops.map((x) => ({ ...x, at: ago(x.at) })), draw: (s) => (s && s.length ? [h("h2", {}, "Last sorted from the drop folder"), h("div", { class: "list" }, s.map((x) => h("div", { class: "row" }, h("div", { class: "fill" }, h("b", {}, x.text), h("div", { class: "small" + (x.scan === "checked" ? "" : " warn") }, x.scan_text || "")), h("span", { class: "small" }, x.at))))] : null) },
  updates: { of: () => ({ ...D.updates, progress: null, min: Math.floor(Date.now() / 60000) }), draw: (U) => [h("h2", {}, "Updates"), h("div", { class: "list" },
    U.items.map((u) => h("div", { class: "row" }, h("div", { class: "fill" }, h("b", {}, u.title), h("div", { class: "small" }, u.old && u.new && u.old !== u.new ? `${u.old} → ${u.new}` : "a fresh build of the same version"),
      u.failed ? h("div", { class: "small bad" }, "The last try didn't work. Read the notes, or try again.") : u.auto ? h("div", { class: "small ok" }, "🌙 installs itself tonight") : h("div", { class: "small warn" }, "👆 waits for you: " + u.why)),
      h("div", { class: "btns" }, u.notes ? btn("What's new", () => page("What's new: " + u.title, "notes?a=" + encodeURIComponent(u.id))) : null, btn(U.now === u.id ? "Updating…" : "Update", () => act("update", u.id, `Update ${u.title} now? It's checked afterwards, and the old version comes back if the new one doesn't work.`), "main", U.busy || U.checking)),
      h("div", { class: "full", "data-progress": u.id }))),
    U.items.length ? null : h("div", { class: "row small" }, U.checked ? "Every app has its newest version." : "Not checked yet. That happens tonight, or press Check now."),
    U.errors.map((x) => h("div", { class: "row small bad" }, `${x.title}: looking for updates didn't work. ${x.text}`)),
    U.history.map((x) => h("div", { class: "row small" }, { ok: "✅", back: "↩️", failed: "❌" }[x.result] || "•", h("span", { class: "fill" }, x.text), h("span", { class: "end" }, ago(x.at)))),
    h("div", { class: "row small" }, h("span", { class: "fill" }, U.checking ? "Checking now…" : `Last checked: ${ago(U.checked)}. ` + (U.night ? "At 4 at night, apps update by themselves." : "Checked every night at 4.")), btn("Every version", everySheet), btn(U.checking ? "Checking…" : "Check now", () => act("check", ""), "", U.checking || U.busy)))] },
  wizard: { of: () => D.wizard && { ...D.wizard, looked: ago(D.wizard.looked), at: ago(D.wizard.at) }, draw: (z) => {
    if (!z || !(z.on || z.back || z.busy)) return null;
    const files = "Your movies, photos, music and other files aren't touched, and aren't in this backup.", off = "Your apps and this page are off for a while.";
    return [h("h2", {}, "The wizard itself"), h("div", { class: "list" },
      z.busy ? h("div", { class: "row" }, h("div", { class: "fill" }, h("b", {}, z.stage + "…"), h("div", { class: "small" }, z.detail || "One moment"), h("div", { class: "small" }, "Leave the server on. This page can go away for a while."))) : null,
      z.busy || !z.text ? null : h("div", { class: "row small" }, { ok: "✅", back: "↩️", no: "•" }[z.result] || "❌", h("span", { class: "fill" }, z.text), h("span", { class: "end" }, z.at)),
      z.new && !z.busy && !z.halfway ? h("div", { class: "row" }, h("div", { class: "fill" }, h("b", {}, `Version ${z.new} is out`), h("div", { class: "small" }, `You have ${z.version}`)), h("div", { class: "btns" },
        btn("What's new", () => page("What's new: the wizard " + z.new, "notes?a=wizard")),
        btn("Update", () => act("wizard-update", z.new, `Update the wizard to ${z.new}? First it makes a backup of the wizard, your apps' settings, accounts and databases. No good backup, no update. ${off} ${files} If something doesn't come back, it puts everything back by itself; afterwards there's a Go back button for 30 days.`)))) : null,
      z.back && !z.busy ? h("div", { class: "row" }, h("div", { class: "fill" }, h("b", {}, z.halfway ? "This isn't finished" : "Something wrong since the update?"), h("div", { class: "small" }, `Go back to version ${z.back.version}, with your apps as they were ${ago(z.back.at)}. This page doesn't work? In a terminal: sudo homelab-back`)), h("div", { class: "btns" },
        btn("Go back", () => act("wizard-back", "", `Go back to version ${z.back.version}? Your apps get their settings, accounts and databases of ${new Date(z.back.at * 1000).toLocaleString([], { dateStyle: "medium", timeStyle: "short" })} back. Whatever was added in the apps after that is lost: new accounts, recipes, notes. Photos and documents added since then stay on the drive, but the app doesn't know them any more. ${files} ${off}`), "danger"))) : null,
      z.busy || z.new ? null : h("div", { class: "row small" }, z.error ? "Looking for a newer version didn't work. It tries again tomorrow." : z.on ? `Version ${z.version}. Last looked for a newer one: ${z.looked}.` : `Version ${z.version}.`))]; } },
  apps: { of: () => D.apps, draw: (as) => CATS.map(([c, t]) => { const l = as.filter((a) => a.category === c); return l.length ? [h("h2", {}, t), h("div", { class: "apps" }, l.map((a) => { const inside = [h("span", { class: "dot " + a.state, role: "img", "aria-label": SAY[a.state] }), h("span", { class: "txt" }, h("div", { class: "t" }, a.title), h("div", { class: "d" }, ["ok", "unknown"].includes(a.state) ? a.tagline : SAY[a.state]))];
    return h("div", { class: "app" }, a.url ? h("a", { class: "go", href: a.url, target: "_blank", rel: "noreferrer noopener" }, inside) : h("div", { class: "go" }, inside), h("button", { class: "more", "aria-label": "More about " + a.title, onclick: () => appSheet(a.id) }, "⋯")); }))] : null; }) },
  day: { of: () => D.log, draw: (l) => [h("h2", {}, "Last 24 hours"), h("div", { class: "list" }, l.length ? l.map((x) => h("div", { class: "row small" }, h("span", { class: "time" }, clock(x.at)), h("span", { class: "fill" }, x.text))) : h("div", { class: "row small" }, "Nothing happened. That's good."))] },
  bots: { of: () => D.bots && { ...D.bots, new: null }, draw: (B) => (B ? [h("h2", {}, "Telegram bots"), h("div", { class: "list" }, B.bots.map((b) => h("div", { class: "row" }, h("div", { class: "fill" }, h("b", {}, b.name),
    h("div", { class: "small" + (b.trouble ? " bad" : "") }, b.trouble || [b.can.some((x) => x.startsWith("m:")) && "warnings", b.can.some((x) => !x.startsWith("m:")) && "commands", b.wish && B.wishlist && "the wishlist"].filter(Boolean).join(", ") || "does nothing yet")), btn("Change", () => botSheet(b.id)))),
    B.bots.length ? null : h("div", { class: "row small" }, "None yet, so warnings only show here."), h("div", { class: "row" }, btn("+ Add a bot", () => addBot())))] : null) },
  people: { of: () => D.people, draw: (P) => (P ? [h("h2", {}, "People"), h("div", { class: "list" }, P.problem ? h("div", { class: "row small bad" }, P.problem) : null, P.waiting.map((p) => h("div", { class: "row" }, h("div", { class: "fill" }, "🙋 ", h("b", {}, p.name), h("div", { class: "small" }, `would like to use ${P.what}`)),
    h("div", { class: "btns" }, btn("Let in", () => change("person", p.id, { on: true }, () => personSheet(p.id)), "main"), btn("No", () => change("person", p.id, { on: false }, shut))))),
    P.people.map((p) => h("div", { class: "row" }, h("div", { class: "fill" }, h("b", {}, (p.on ? "" : "🔒 ") + p.name), h("div", { class: "small" }, p.on ? P.rights.filter(([k]) => p.can.includes(k)).map(([, t]) => t).join(", ") || "only looks at the list" : "locked out")), btn("Change", () => personSheet(p.id)))),
    P.people.length || P.waiting.length ? null : h("div", { class: "row small" }, `Nobody but you uses ${P.what} yet.`), h("div", { class: "row" }, btn("+ Add somebody", addPerson)))] : null) },
  others: { of: () => D.others, draw: (o) => (o.length ? [h("h2", {}, "Other containers"), h("div", { class: "list" }, o.map((c) => h("div", { class: "row small" }, h("span", { class: "dot " + c.state }), c.name, h("span", { class: "end" }, c.status))))] : null) },
  rescue: { of: () => !!D.backup, draw: (b) => [h("h2", {}, "Rescue"), h("div", { class: "list" }, h("div", { class: "row" }, btn("📖 Server manual: checks, fixes, commands", () => help("server"), "main")),
    h("div", { class: "row small" }, "Restarting the server here is the safe kind, not pulling the plug. It's back in 3 to 5 minutes."),
    h("div", { class: "row btns" }, b ? btn("Back up now", () => act("backup", "")) : null, btn("Start Docker", () => act("docker", "start", "Start Docker, and with it every app?")), btn("Restart Docker", () => act("docker", "restart", "Restart Docker? Every app is away for a minute or two.")),
      (X.rescue || []).map(([t, a, x, ask]) => btn(t, () => act(a, x, ask), "danger")), btn("Restart server", () => act("reboot", "", "Restart the whole server the safe way? Everything is away for 3 to 5 minutes."), "danger")))] },
};
Object.assign(S, MORE);
const ORDER = ["problems", "find", "server", "extra", "stuck", "drops", "updates", "wizard", "apps", "models", "news", "bots", "people", "day", "others", "programs", "rescue"];
function problems() {
  const p = D.alerts.map((a) => a.text), named = p.join(" ");
  for (const a of D.apps) if (a.state === "down" && D.docker && !named.includes(a.title)) p.push(a.title + " is down");
  if (!D.docker && !named.includes("Docker")) p.push("Docker isn't running, so no app is");
  for (const d of D.drives) if (!d.there && !named.includes(d.name)) p.push(`The drive ${d.name} is gone`);
  return p;
}
function numbers() {
  const L = D.live, hot = Object.entries(L.temps || {}).sort((a, b) => b[1] - a[1]);
  put("cpu", Math.round(L.cpu) + "%", `load ${L.load.toFixed(1)} on ${L.cores} cores`, L.cpu);
  put("ram", `${(L.ram / 2 ** 30).toFixed(1)} / ${gib(L.ram_total)}`, L.swap_total ? `${gib(L.swap)} of ${gib(L.swap_total)} parked, that's normal` : "", (100 * L.ram) / L.ram_total);
  if (L.gpu) put("gpu", Math.round(L.gpu.use) + "%", `${(L.gpu.used / 1024).toFixed(1)} of ${(L.gpu.total / 1024).toFixed(0)} GB, ${L.gpu.temp}°` + (L.gpu.watt ? `, ${Math.round(L.gpu.watt)} W` : ""), (100 * L.gpu.used) / L.gpu.total);
  put("hot", hot.length ? Math.round(hot[0][1]) + "°" : "?", hot.map(([n, t]) => `${n} ${Math.round(t)}°`).join(", ") || "no sensors found");
  for (const d of D.drives) put("drive:" + d.mount, d.there ? gb(d.free) + " free" : "Missing", d.there ? `${Math.round(d.pct)}% used of ${gb(d.total)}` : d.mount, d.there ? d.pct : 100);
  put("up", dur(L.up), D.reboot ? "⚠️ restart needed (security update), no hurry" : "no restart needed");
  put("ts", D.tailscale ? "✅ connected" : "❌ down", "your way in from outside");
  put("docker", D.docker ? "✅ running" : "❌ off", `${D.apps.filter((a) => a.state === "ok").length} of ${D.apps.filter((a) => a.state !== "off").length} apps fine` + (D.apps.some((a) => a.state === "off") ? `, ${D.apps.filter((a) => a.state === "off").length} switched off` : ""));
  if (D.backup) put("backup", D.backup.at ? (D.backup.ok ? "✅ " + ago(D.backup.at) : "❌ failed") : "Not yet", D.backup.text || "every night at 3");
  gettingBar(L.getting);
  const P = L.progress;
  for (const e of document.querySelectorAll("[data-progress]")) {
    if (!P || P.id !== e.dataset.progress) { e.replaceChildren(); continue; }
    if (!e.firstChild) e.replaceChildren(h("div", { class: "small" }, h("span", { class: "end" }), h("span", {})), bar(0, true));
    const [r, l] = e.querySelectorAll("span"); l.textContent = P.stage + "…"; r.textContent = `${P.pct}%, about ${left(P.left)} left`; e.querySelector("i").style.width = P.pct + "%"; e.querySelector("i").className = P.stage.startsWith("Putting") ? "warn" : "";
  }
}
function draw() {
  if (!$("#s-server")) { drawn = {}; $("#page").replaceChildren(...ORDER.map((k) => h("section", { id: "s-" + k })), h("p", { class: "small foot", id: "foot" })); }
  for (const k of ORDER) {
    const s = S[k], v = s.of(), j = JSON.stringify(v) ?? "";
    if (drawn[k] === j) continue;
    drawn[k] = j; $("#s-" + k).replaceChildren(...[s.draw(v)].flat(9).filter(Boolean));
  }
  numbers();
  const p = problems(), soft = D.reboot || D.apps.some((a) => ["bad", "starting"].includes(a.state)) || Object.keys(D.stuck || {}).length, pill = $("#pill");
  pill.className = "pill " + (p.length ? "bad" : soft ? "warn" : "ok"); pill.textContent = p.length ? `${p.length} problem${p.length > 1 ? "s" : ""}` : soft ? "Needs a look" : "All good";
  $("#foot").textContent = `${D.host}, ${clock(D.at)}. The numbers at the top move every 3 seconds, the rest every 15.`;
}

// ── keeping it fresh, only while someone looks ──
async function load() {
  clearTimeout(timer); clearTimeout(tick);
  try {
    D = await get("all"); $("#banner").hidden = true; draw();
    try { localStorage.setItem("last", JSON.stringify(D)); } catch { /* no room: then there's no last state to show */ }
  } catch (e) {
    if (e.login) { localStorage.removeItem("last"); return $("#page").replaceChildren(h("div", { class: "login" }, passForm(() => { $("#page").replaceChildren(); load(); }, "Your server", "Log in with the password from the setup."))); }
    const last = D || JSON.parse(localStorage.getItem("last") || "null");
    $("#banner").hidden = false; $("#banner").textContent = "⚠️ Can't reach the server right now." + (last ? ` This is how it was ${ago(last.at)}.` : "") + " Away from home? Check that Tailscale is on.";
    if (!D && last) { D = last; draw(); }
  }
  if (!document.hidden) { timer = setTimeout(load, D && (D.updates.busy || D.updates.checking || (D.wizard || {}).busy || (D.programs || {}).busy || (D.news || {}).now) ? 5000 : 15000); tick = setTimeout(live, 3000); }
}
async function live() {
  try { const l = await get("live"), busy = (x) => !!x.progress + "" + !!x.getting, was = busy(D.live); D.live = l; numbers(); if (was !== busy(l)) return load(); } catch { /* the next full look says what's wrong */ }
  if (!document.hidden) tick = setTimeout(live, 3000);
}
document.addEventListener("visibilitychange", () => { clearTimeout(timer); clearTimeout(tick); if (!document.hidden && D) load(); });
get("hello").then((x) => { full = x.who === "full"; }).catch(() => {}).then(load);
if ("serviceWorker" in navigator && window.isSecureContext) navigator.serviceWorker.register("/sw.js");
