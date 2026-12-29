"use strict";
// The setup page. No outside code, no outside connections: it only talks to the wizard on this computer.
const $ = (s) => document.querySelector(s);
function h(tag, attrs, ...kids) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === false || v == null) continue;
    if (k.startsWith("on")) e.addEventListener(k.slice(2), v);
    else if (k in e && !["list", "for", "type", "form"].includes(k) && typeof v !== "string") e[k] = v;
    else e.setAttribute(k === "className" ? "class" : k, v === true ? "" : v);
  }
  for (const c of kids.flat(9)) if (c != null && c !== false) e.append(c.nodeType ? c : document.createTextNode(c));
  return e;
}
const GONE = () => (I && I.dash ? "The wizard doesn't answer. Wait a moment. Still nothing? Go back to the dashboard and open it again." : "The wizard doesn't answer. Is its terminal window still open?");
async function api(path, body) {
  const r = await fetch("api/" + path, body === undefined ? {} : { method: "POST", headers: { "Content-Type": "application/json", "X-Wizard": "1" }, body: JSON.stringify(body) });
  const j = await r.json().catch(() => ({ error: GONE() }));
  if (!r.ok) throw new Error(j.error || "Something went wrong.");
  return j;
}
const gb = (n) => (n == null ? "?" : n >= 1e12 ? (n / 1e12).toFixed(1) + " TB" : Math.round(n / 1e9) + " GB");
let I, A, S = {}, ERR = [], TODO = new Set(), step = 0, timer = null, SUM = null;   // info, answers, typed secrets (only in this page's memory)
const mod = (id) => I.modules.find((m) => m.id === id);
const on = (id) => ["install", "self"].includes((A.apps[id] || {}).mode);
const chosen = () => I.modules.filter((m) => on(m.id) || neededBy(m.id).length);
const installs = () => chosen().filter((m) => (A.apps[m.id] || {}).mode !== "self");
const neededBy = (id) => I.modules.filter((m) => on(m.id) && (A.apps[m.id].mode !== "self") && deps(m.id).includes(id));
function deps(id, seen = []) { for (const n of mod(id)?.needs || []) if (!seen.includes(n)) { seen.push(n); deps(n, seen); } return seen; }

const STEPS = [["Welcome", welcome], ["Apps", apps], ["Access", access], ["Storage", storage], ["Details", details], ["Check", review], ["Install", install]];

function defaults() { A = I.answers; }                              // the wizard already filled in what it could work out
// the build that fits this computer: the graphics card when there is one, also when its driver still has to be installed
function bestGpu(m) { const k = I.look.gpu.kind; return m.gpu && m.gpu[k] ? k : "cpu"; }
const defaultFolder = (k) => A.folders._main.replace(/\/$/, "") + "/" + I.folders[k].name;
const folderOf = (k) => A.folders[k] || (k === "appdata" ? appdataDefault() : defaultFolder(k));
function appdataDefault() {
  const others = I.look.drives.filter((x) => x.mount && !x.system && x.good && !A.folders._main.startsWith(x.mount));
  return others.length ? others[0].mount + "/Apps" : I.look.home + "/homelab/apps";
}
const usedFolders = () => Object.keys(I.folders).filter((k) => installs().some((m) => (m.dirs || []).includes(k)));
const save = () => api("save", { answers: A, secrets: S }).catch(() => {});

// ── frame ──
function draw(focus) {
  clearTimeout(timer);
  rail();
  $("#bar").replaceChildren();
  STEPS[step][1]();
  if (focus) { window.scrollTo(0, 0); $("#page").focus({ preventScroll: true }); }
}
function rail() {                                                  // a tick only for a step that's really finished
  const busy = I.job && I.job.state === "running";
  $("#rail").replaceChildren(I.dash ? h("a", { className: "btn small", href: "/" }, "← Dashboard") : "", h("div", { className: "rail-top" }, "Server setup", I.pack ? h("div", {}, h("span", { className: "badge" }, I.pack)) : null),
    h("ol", { className: "steps" }, STEPS.map(([t], i) => h("li", {}, h("button", { className: i >= step ? "" : TODO.has(i) ? "todo" : "past", title: i < step && TODO.has(i) ? "Something here needs fixing" : false, "aria-current": i === step ? "step" : false,
      disabled: i > step || busy, onclick: () => go(i) }, t)))));
}
function go(i) { step = i; ERR = []; save(); draw(true); }
function page(...kids) {
  $("#page").replaceChildren(...kids.flat(9).filter(Boolean));
  document.querySelectorAll("#page .field > label:not([for])").forEach((l, i) => {        // tapping the name goes to its box
    const c = l.control ? null : l.parentNode.querySelector("input, select, textarea");
    if (c) { c.id = c.id || "f" + i; l.htmlFor = c.id; }
  });
}
function bar(next, { back = true, main, text = "" } = {}) {
  $("#bar").replaceChildren(...[back && step > 0 ? h("button", { className: "btn", onclick: typeof back === "function" ? back : () => go(step - 1) }, "Back") : null,
    h("div", { className: "grow" }, text), next ? h("button", { className: "btn main", onclick: main || (() => go(step + 1)) }, next) : null].filter(Boolean));
}
const errFor = (app, key) => ERR.filter((e) => e.app === app && e.key === key).map((e) => h("div", { className: "err", role: "alert" }, e.text));

// ── 1 welcome ──
function welcome() {
  const L = I.look, g = L.gpu, fact = (t, v, s) => h("div", { className: "fact" }, h("small", {}, t), h("b", {}, v), s ? h("small", {}, s) : null);
  const big = L.drives.filter((d) => d.mount && !d.system);
  page(h("h1", {}, "Let's set up your server"),
    I.ways.map((w) => h("div", { className: "card" }, h("h2", { className: "first" }, w.title), h("p", {}, w.text), h("button", { className: "btn main", onclick: () => way(w) }, w.button))),
    h("p", { className: "lead" }, "Pick what you want, say where your files go, and the rest is done for you. Nothing changes until you press Install on the last page."),
    A.from_backup ? h("div", { className: "note ok" }, h("p", {}, h("b", {}, `Filled in from your backup of ${A.from_backup.made}. `), "Go through the pages; Storage is the one that matters if this computer has other drives. Every app comes up with its old data and its old passwords."),
      h("button", { className: "btn small", onclick: () => { delete A.from_backup; save(); draw(); } }, "Start without the backup")) : null,
    I.can_come_back && !A.from_backup ? h("p", {}, "Had a server like this before? ", h("button", { className: "btn small", onclick: () => comeback() }, "I have a backup")) : null,
    h("div", { className: "note ok" }, h("p", {}, h("b", {}, "Private by design. "), "Everything you type stays on this computer, in files only you can read. There is no tracking and nothing is sent to whoever made this wizard. The only internet traffic is downloading the apps you pick, and what those apps need themselves.")),
    h("h2", {}, "This computer"),
    h("div", { className: "facts" },
      fact("System", L.os.name, L.os.apt ? "" : "This wizard is made for Ubuntu and Debian. Docker has to be installed by you."),
      fact("Memory", Math.round(L.ram_mb / 1024) + " GB", L.ram_mb < 7000 ? "Enough for a few light apps." : ""),
      fact("Graphics card", g.cards.length ? g.name : "None", g.kind === "cpu" ? "Everything runs on the processor. That's fine." : g.ready ? "Ready to use." : g.missing.includes("driver") ? "Its driver isn't installed yet. The wizard can do that." : "Almost ready; the wizard adds the last part."),
      fact("Storage drives", big.length ? big.map((d) => `${d.label || d.mount.split("/").pop()} (${gb(d.size)})`).join(", ") : "Only the system drive", big.length ? "" : "You can add a drive on the Storage page."),
      fact("Docker", { missing: "Not here yet", stopped: "Here, but not running", group: "Here" }[L.docker.problem] || "Docker Engine " + L.docker.version, { missing: "The wizard installs it for you.", stopped: "The wizard starts it. Apps that are already in it are only seen once it runs: start it first if you have any.", group: "The wizard gives you the right to use it." }[L.docker.problem] || "")),
    I.sudo ? null : h("div", { className: "note" }, h("p", {}, "The wizard doesn't have administrator rights, so it can't install Docker or change system settings. Stop it in the terminal (Ctrl+C), start it again and type your password there.")),
    L.containers.some((c) => !c.ours) ? h("div", { className: "note" }, h("p", {}, h("b", {}, "This computer already runs apps that this wizard didn't make: "), L.containers.filter((c) => !c.ours).map((c) => c.name).slice(0, 12).join(", ") + (L.containers.filter((c) => !c.ours).length > 12 ? " and more" : "") + ". They are left alone, and the wizard won't install a second one of the same app next to them. Is this a server you already use every day? Then a spare computer is a better place for this.")) : null);
  bar("Choose apps");
}

async function comeback(err = "", file = null) {
  if (file === null) { try { file = (await api("backup", {})).found || ""; } catch (x) { file = ""; err = x.message; } }
  const inp = h("input", { type: "text", value: file, spellcheck: "false", "aria-label": "Backup file" });
  page(h("h1", {}, "Bring your server back"), h("p", { className: "lead" }, "From the file the nightly backup made: homelab- with a date, ending in .tar.zst. It fills in all your answers, and then every app comes back with its data."),
    h("div", { className: "card" }, h("div", { className: "field" + (err ? " bad" : "") }, h("label", {}, "Backup file"), h("small", {}, file ? "The newest one I found. Another one? Put its place here." : "I didn't find one. Connect the drive or USB stick it's on and try again, or put its place here."), inp, err ? h("div", { className: "err", role: "alert" }, err) : null)),
    h("div", { className: "note" }, h("p", {}, "Connect the drives with your photos, movies and documents first. Those big files are not in the backup file; what's still on the drives is used as it is.")));
  $("#bar").replaceChildren(h("button", { className: "btn", onclick: () => go(0) }, "Back"), h("div", { className: "grow" }), h("button", { className: "btn main", onclick: async (e) => {
    e.target.disabled = true;
    try { await api("backup", { file: inp.value.trim() }); I = await api("info"); defaults(); step = 0; draw(true); } catch (x) { comeback(x.message, inp.value.trim()); } } }, "Read it"));
}

// ── another way to begin (an add-on pack can bring one, like a restore) ──
async function redo(id) {                                            // back to its questions, with the answers of last time
  await api("look", {}); I = await api("info"); step = 0; way(I.ways.find((w) => w.id === id));
}
function way(w, errs = {}) {
  const v = (w.values = w.values || Object.fromEntries(w.fields.map((f) => [f.key, f.default ?? ""])));
  page(h("h1", {}, w.title), h("p", { className: "lead" }, w.text), h("div", { className: "card" }, w.fields.map((f) => {
    const er = errs[f.key] ? h("div", { className: "err", role: "alert" }, errs[f.key]) : null;
    if (f.type === "bool") return h("div", { className: "field" }, h("label", { className: "choice" }, h("input", { type: "checkbox", checked: !!v[f.key], onchange: (e) => { v[f.key] = e.target.checked; } }), h("span", {}, f.label), f.help ? h("small", {}, f.help) : null), er);
    const ctl = f.type === "choice" ? h("select", { "aria-label": f.label, onchange: (e) => { v[f.key] = e.target.value; } }, f.choices.map(([x, t]) => h("option", { value: x, selected: x === v[f.key] }, t)))
      : h("input", { type: "text", "aria-label": f.label, value: v[f.key], spellcheck: "false", onchange: (e) => { v[f.key] = e.target.value.trim(); } });
    return h("div", { className: "field" + (er ? " bad" : "") }, h("label", {}, f.label), f.help ? h("small", {}, f.help) : null, ctl, er);
  })), errs[""] ? h("div", { className: "note bad" }, h("p", {}, errs[""])) : null);
  $("#bar").replaceChildren(h("button", { className: "btn", onclick: () => go(0) }, "Back"), h("div", { className: "grow" }), h("button", { className: "btn main", onclick: async (e) => {
    e.target.disabled = true;
    try { const r = await api("way", { id: w.id, values: v }); if (!r.ok) return way(w, Object.fromEntries(r.errors.map((x) => [x.key, x.text]))); step = 6; await poll(); draw(true); } catch (x) { way(w, { "": x.message }); } } }, w.button));
}

// ── 2 apps ──
function apps() {
  const card = (m) => {
    const need = neededBy(m.id), forced = need.length > 0, a = A.apps[m.id] || {}, is = on(m.id) || forced;
    const box = h("input", { type: "checkbox", checked: is, disabled: forced || m.locked, onchange: (e) => {
      if (e.target.checked) A.apps[m.id] = { ...a, mode: "install", gpu: a.gpu || bestGpu(m) }; else A.apps[m.id] = { ...a, mode: "none" };
      const y = window.scrollY; save(); draw(); window.scrollTo(0, y); document.getElementById("app-" + m.id)?.focus(); }, id: "app-" + m.id });
    return h("div", { className: "app" + (is ? " on" : "") }, h("label", {}, h("h3", {}, m.title), box, h("small", {}, m.tagline)),
      h("div", { className: "more" }, h("p", { className: "about" }, m.about), m.note ? h("p", { className: "about muted" }, m.note) : null,
        h("div", { className: "meta" }, `about ${m.ram_mb >= 1000 ? (m.ram_mb / 1000).toFixed(1) + " GB" : m.ram_mb + " MB"} memory, ${m.disk_gb || 1} GB download`),
        forced ? h("div", { className: "meta" }, "Needed by " + need.map((x) => x.title).join(", ")) : null,
        is ? [who(m), a.mode === "self" ? selfBox(m) : gpuBox(m)] : null));
  };
  page(h("h1", {}, "What should it do?"), h("p", { className: "lead" }, "Tick what you want. You can run this wizard again later to add or change things."),
    I.categories.map(([c, title]) => { const ms = I.modules.filter((m) => m.category === c).sort((a, b) => (a.order || 50) - (b.order || 50)); return ms.length ? [h("h2", {}, title), h("div", { className: "apps" }, ms.map(card))] : null; }));
  const n = installs(), ram = n.reduce((s, m) => s + m.ram_mb, 0) / 1024;
  bar("Next: access", { text: n.length ? `${n.length} apps, up to ${ram.toFixed(1)} GB of your ${Math.round(I.look.ram_mb / 1024)} GB memory` : "Nothing picked yet" });
}
function radio(name, value, cur, label, help, onpick) {
  return h("label", { className: "choice" }, h("input", { type: "radio", name, value, checked: cur === value, onchange: () => onpick(value) }), h("span", {}, label), help ? h("small", {}, help) : null);
}
function who(m) {
  const a = (A.apps[m.id] = A.apps[m.id] || { mode: "install", gpu: bestGpu(m) });
  if (!["install", "self"].includes(a.mode)) a.mode = "install";
  if (!m.self || m.locked) return null;
  const pick = (v) => { a.mode = v; const y = window.scrollY; save(); draw(); window.scrollTo(0, y); };
  return h("fieldset", {}, h("legend", {}, "Who installs it?"), h("div", { className: "choices" },
    radio("who-" + m.id, "install", a.mode, "Install it for me", "", pick), radio("who-" + m.id, "self", a.mode, "I'll do it myself", "", pick)));
}
function selfBox(m) {
  const a = A.apps[m.id], out = h("div", {}), hasPage = (m.ports || []).length > 0;
  const inp = h("input", { type: "text", value: a.self_url || "", placeholder: "http://localhost:" + ((m.self.ports || [80])[0]), "aria-label": "Address of " + m.title, oninput: (e) => { a.self_url = e.target.value.trim(); }, onchange: save });
  return h("div", { className: "field" }, h("p", { className: "about" }, m.self.note || ["Install it from the official page: ", h("a", { href: m.site, target: "_blank", rel: "noreferrer noopener" }, new URL(m.site).host), "."]),
    hasPage || m.self.images || m.self.units ? h("div", { className: "inline" }, hasPage ? inp : null, h("button", { className: "btn small", onclick: async (e) => {
      e.target.disabled = true;
      try { const r = await api("find", { app: m.id }); if (r.url) { inp.value = a.self_url = r.url; save(); } out.replaceChildren(h("div", { className: r.found ? "good" : "err", role: "status" }, r.text)); }
      catch (x) { out.replaceChildren(h("div", { className: "err" }, x.message)); }
      e.target.disabled = false; } }, "Find it")) : null, out, errFor(m.id, "self_url"));
}
function gpuBox(m) {
  const a = A.apps[m.id], G = I.look.gpu, kinds = Object.keys(m.gpu || {});
  if (!kinds.length || G.kind === "cpu" || !m.gpu[G.kind]) return m.gpu_need && G.kind === "cpu" ? h("p", { className: "about muted" }, m.gpu_need) : null;
  const pick = (v) => { a.gpu = v; save(); };
  const late = G.missing.includes("driver") ? " The driver isn't installed yet: the wizard installs it, and the computer has to restart once." : "";
  return h("fieldset", {}, h("legend", {}, "Runs on"), h("div", { className: "choices" },
    radio("gpu-" + m.id, G.kind, a.gpu, G.name + " (recommended)", m.gpu[G.kind] + late, pick), radio("gpu-" + m.id, "cpu", a.gpu, "Processor", "Always works, no driver needed.", pick)));
}

// ── 3 access ──
function access() {
  const r = A.reach, tick = (key, title, help) => h("label", { className: "choice" }, h("input", { type: "checkbox", checked: !!r[key], onchange: (e) => { r[key] = e.target.checked; save(); draw(); } }), h("span", {}, h("b", {}, title)), h("small", {}, help));
  const priv = installs().filter((m) => m.private).map((m) => m.title);
  page(h("h1", {}, "Who can reach it?"), h("p", { className: "lead" }, "Nothing is ever opened to the internet. These are the two safe ways in."),
    h("div", { className: "card" }, h("div", { className: "choices" },
      tick("lan", "Devices on your home network", "TVs, phones and computers on your own Wi-Fi can open the apps."),
      tick("tailscale", "Your own devices, anywhere, with Tailscale", "A free app that makes a private tunnel between your phone, laptop and this server, wherever you are. It also gives every app a safe https address. You log in once during the installation."),
      r.tailscale ? tick("ssh", "Also let me control the server through Tailscale", "For people who use a terminal: ssh without keys or passwords, only for your own Tailscale account.") : null)),
    r.lan || r.tailscale ? null : h("div", { className: "note" }, h("p", {}, "With both off, the apps only open on this computer itself.")),
    priv.length ? h("p", { className: "muted" }, (r.tailscale ? "Only through Tailscale, because they hold private things or can control the server: " : "These stay on this computer only, because they hold private things or can control the server: ") + priv.join(", ") + ".") : null,
    h("h2", {}, "Looking after itself"), h("div", { className: "card" }, h("div", { className: "choices" },
      ...[["updates", "Install security updates for the system by itself", ""], ["memory", "Add compressed extra memory", "Makes busy moments slow instead of fatal."], ["watchdog", "Restart by itself when completely frozen", "Uses the computer's built-in watchdog."]].map(([k, t, s]) =>
        h("label", { className: "choice" }, h("input", { type: "checkbox", checked: A.system[k] !== false, onchange: (e) => { A.system[k] = e.target.checked; save(); } }), h("span", {}, t), s ? h("small", {}, s) : null)))));
  bar("Next: storage");
}

// ── 4 storage ──
function storage() {
  const D = I.look.drives, ready = D.filter((d) => d.mount), loose = D.filter((d) => !d.mount);
  const dname = (d) => (d.system ? "System drive" : d.label || d.mount.split("/").pop());
  const base = (d) => (d.system ? I.look.home + "/homelab/files" : d.mount);
  const driveOf = (p) => ready.filter((d) => p === d.mount || p.startsWith(d.mount === "/" ? "/" : d.mount + "/")).sort((a, b) => b.mount.length - a.mount.length)[0];
  const row = (k) => {
    const f = I.folders[k], p = folderOf(k), d = driveOf(p);
    const inp = h("input", { type: "text", value: p, "aria-label": "Folder for " + f.label, spellcheck: "false", onchange: (e) => { A.folders[k] = e.target.value.trim(); save(); storage(); } });
    const sel = h("select", { "aria-label": "Drive for " + f.label, onchange: (e) => { const t = ready[+e.target.value]; A.folders[k] = (k === "appdata" && t.system ? I.look.home + "/homelab/apps" : base(t) + "/" + f.name); save(); storage(); } },
      ready.map((x, i) => h("option", { value: String(i), selected: x === d }, `${dname(x)} (${gb(x.free)} free)`)));
    return h("div", { className: "folder" + (errFor("", "folder." + k).length ? " bad" : "") }, h("div", {}, h("b", {}, f.label), h("small", {}, f.help)), h("div", { className: "where" }, sel, inp), errFor("", "folder." + k));
  };
  page(h("h1", {}, "Where do your files go?"), h("p", { className: "lead" }, "Pick a drive for each kind of file. Existing folders are used as they are; nothing in them is changed or deleted."),
    h("div", { className: "card" }, h("table", {}, h("thead", {}, h("tr", {}, ["Drive", "Kind", "Size", "Free"].map((t) => h("th", {}, t)))),
      h("tbody", {}, ready.map((d) => h("tr", {}, h("td", {}, dname(d), h("small", {}, d.mount)), h("td", {}, d.kind), h("td", {}, gb(d.size)), h("td", {}, gb(d.free))))))),
    loose.map((d) => h("div", { className: "card inline" }, h("div", { className: "grow" }, h("b", {}, `${d.label || d.model || d.dev} (${gb(d.size)}, ${d.fs})`), h("small", {}, d.open ? `Open for now at ${d.open}, but gone after a restart. Connect it, and it's always there. Everything on it stays.` : "This drive isn't in use yet. Connecting it keeps everything on it.")),
      h("button", { className: "btn small", onclick: async (e) => { e.target.disabled = true; try { const r = await api("drive", { uuid: d.uuid }); I.look.drives = r.drives; storage(); } catch (x) { alert(x.message); e.target.disabled = false; } } }, "Connect it"))),
    ready.some((d) => !d.system && !d.good) ? h("div", { className: "note" }, h("p", {}, "One of the drives uses a Windows format. It works, but moving files is slower and app databases must not go on it.")) : null,
    h("h2", {}, "Folders"),
    h("div", { className: "card" }, h("div", { className: "folder" }, h("div", {}, h("b", {}, "Everything on"), h("small", {}, "Start with one drive for all of it, then change what you want below.")),
      h("select", { onchange: (e) => { const t = ready[+e.target.value]; const keep = A.folders.appdata; A.folders = { _main: base(t) }; if (keep) A.folders.appdata = keep; save(); storage(); } },
        ready.map((x, i) => h("option", { value: String(i), selected: x === driveOf(A.folders._main) }, `${dname(x)} (${gb(x.free)} free)`)))),
      usedFolders().map(row), row("appdata")),
    I.look.docker.problem || !I.look.containers.length ? dockerRoot(ready, dname) : null);
  bar("Next: details");
}
function dockerRoot(ready, dname) {
  const good = ready.filter((d) => d.good), cur = A.system.docker_root || "";
  if (good.length < 2) return null;
  return h("div", { className: "card" }, h("div", { className: "folder" }, h("div", {}, h("b", {}, "The apps themselves"), h("small", {}, "Docker's own storage. Can grow to 50 GB, so a big drive is better than a small SSD.")),
    h("select", { onchange: (e) => { A.system.docker_root = e.target.value; save(); } }, good.map((d) => { const v = d.system ? "" : d.mount + "/docker-engine"; return h("option", { value: v, selected: v === cur }, `${dname(d)} (${gb(d.free)} free)`); }))));
}

// ── 5 details ──
function secretField(id, label, help, { check, min } = {}) {
  const has = I.saved[id] || S[id], out = h("div", {});
  const inp = h("input", { type: "password", autocomplete: "new-password", placeholder: has ? "Saved. Type to change it." : "", "aria-label": label, oninput: (e) => { S[id] = e.target.value; }, onchange: () => { save(); if (S[id]) { I.saved[id] = true; if (check) draw(); } } });
  const eye = h("button", { className: "btn small", type: "button", onclick: () => { inp.type = inp.type === "password" ? "text" : "password"; eye.textContent = inp.type === "password" ? "Show" : "Hide"; } }, "Show");
  const chk = check ? h("button", { className: "btn small", type: "button", onclick: async () => { chk.disabled = true; try { const r = await check(inp.value, id); out.replaceChildren(h("div", { className: r.ok ? "good" : "err", role: "status" }, r.text)); } catch (x) { out.replaceChildren(h("div", { className: "err" }, x.message)); } chk.disabled = false; } }, "Check it") : null;
  return h("div", { className: "field" }, h("label", {}, label), help ? h("small", {}, help) : null, h("div", { className: "inline" }, inp, eye, chk), out);
}
function linkify(t) { return String(t || "").split(/(https?:\/\/\S+|@BotFather|@userinfobot)/).map((x) => /^https?:/.test(x) ? h("a", { href: x, target: "_blank", rel: "noreferrer noopener" }, x) : x[0] === "@" ? h("a", { href: "https://t.me/" + x.slice(1), target: "_blank", rel: "noreferrer noopener" }, x) : x); }
function field(m, s) {
  const a = (A.apps[m.id] = A.apps[m.id] || { mode: "install", gpu: bestGpu(m) });         // it can be here only because another app needs it
  const st = (a.settings = a.settings || {}), id = m.id + "." + s.key, errs = errFor(m.id, s.key);
  if (["generated", "made"].includes(s.type)) return null;
  if (s.for_files && !s.for_files.some((k) => usedFolders().includes(k))) return null;       // nobody makes such files here
  if (s.when && !Object.entries(s.when).every(([k, v]) => String(st[k] ?? (m.settings.find((x) => x.key === k) || {}).default) === String(v))) return null;
  if (s.type === "model") return modelField(m, s, st, errs);
  if (s.type === "telegram_id") return telegramId(m, s, st, errs);
  if (s.type === "list") return listField(m, s, st, errs);
  if (s.type === "secret" || s.type === "telegram_token") return h("div", { className: errs.length ? "bad" : "" }, secretField(id, s.label, linkify(s.help), { check: s.type === "telegram_token" ? (v) => api("telegram", { token: v, saved: id }) : null }), errs);
  const cur = st[s.key] ?? s.default ?? "", set = (v) => { st[s.key] = v; save(); };
  let ctl;
  if (s.type === "choice") ctl = h("select", { "aria-label": s.label, onchange: (e) => { set(e.target.value); draw(); } }, s.choices.map(([v, t]) => h("option", { value: v, selected: v === cur }, t)));
  else if (s.type === "bool") return h("div", { className: "field" }, h("label", { className: "choice" }, h("input", { type: "checkbox", checked: [true, "true"].includes(cur), onchange: (e) => { set(e.target.checked ? "true" : "false"); draw(); } }), h("span", {}, s.label), s.help ? h("small", {}, linkify(s.help)) : null));
  else ctl = h("input", { type: "text", "aria-label": s.label, value: /\{/.test(cur) ? "" : cur, placeholder: /\{/.test(cur) ? "automatic" : s.placeholder || "", spellcheck: "false", onchange: (e) => { if (e.target.value.trim() === "" && /\{/.test(s.default || "")) { delete st[s.key]; save(); } else set(e.target.value.trim()); } });
  return h("div", { className: "field" + (errs.length ? " bad" : "") }, h("label", {}, s.label), s.help ? h("small", {}, linkify(s.help)) : null, ctl, errs);
}
// Which AI model fits: worked out by the wizard from this computer and the picked apps. Nothing is downloaded before you've seen what it needs.
const FIT = { good: ["✓", "good"], tight: ["△", "muted"], slow: ["△", "muted"], heavy: ["⚠️", "err"], no: ["⚠️", "err"] };
function modelField(m, s, st, errs) {
  const box = h("div", { className: "choices" }, h("p", { className: "muted" }, "Looking at what fits this computer…")), cur = () => st[s.key] ?? s.default, id = m.id + "-" + s.key;
  const pick = (v) => { st[s.key] = v; save(); }, says = (x) => [h("small", { className: FIT[x.fit][1] }, `${FIT[x.fit][0]} ${x.says}`), h("small", {}, `${x.gb} GB to download, needs about ${Math.round(x.need)} GB of memory`)];
  const way = (v, on, label, ...more) => h("label", { className: "choice" }, h("input", { type: "radio", name: id, value: v, checked: on, onchange: () => pick(v) }), h("span", {}, label), ...more);
  api("models", { answers: A }).then((r) => {
    const a = r.list.find((x) => x.name === r.auto), known = r.list.some((x) => x.name === cur());
    const inp = h("input", { type: "text", "aria-label": "Name of another model", placeholder: "qwen3:32b", spellcheck: "false" }), out = h("div", { role: "status" });
    const look = h("button", { className: "btn small", type: "button", onclick: async () => {
      look.disabled = true; out.replaceChildren(h("small", {}, "Looking it up…"));
      try {
        const x = await api("model", { name: inp.value, answers: A });
        out.replaceChildren(...(x.ok ? [h("p", {}, h("b", {}, x.name)), ...says(x), h("button", { className: "btn small", type: "button", onclick: () => { pick(x.name); draw(); } }, "Use this one")] : [h("div", { className: "err" }, x.text)]));
      } catch (e) { out.replaceChildren(h("div", { className: "err" }, e.message)); }
      look.disabled = false; } }, "What does it need?");
    box.replaceChildren(...[h("p", { className: "muted" }, r.why),
      way("auto", cur() === "auto", [h("b", {}, "The one that fits this computer (recommended)"), a ? `: ${a.label}, ${a.name}` : ""], a ? says(a) : h("small", {}, "There's too little memory left for even the smallest one, so none is downloaded now.")),
      cur() && cur() !== "auto" && !known ? way(cur(), true, [h("b", {}, "Your own choice: "), cur()]) : null,
      way("", cur() === "", "None now, I'll pick one later on the dashboard"),
      h("details", { open: known }, h("summary", {}, "Choose it myself"), h("p", { className: "muted" }, "It's your computer: every size can be downloaded, also the ones we don't recommend."),
        h("div", { className: "choices" }, r.list.map((x) => way(x.name, cur() === x.name, [h("b", {}, x.label), ` ${x.name}. ${x.text}`], says(x)))),
        h("p", {}, "Any other model from ", h("a", { href: "https://ollama.com/library", target: "_blank", rel: "noreferrer noopener" }, "ollama.com/library"), ":"), h("div", { className: "inline" }, inp, look), out)].filter(Boolean));
  }).catch((x) => box.replaceChildren(h("div", { className: "err" }, x.message)));
  return h("div", { className: "field" + (errs.length ? " bad" : "") }, h("p", {}, h("b", {}, s.label)), s.help ? h("small", {}, s.help) : null, box, errs);
}
// The owner opens their own bot once; that tells the wizard who they are.
function telegramId(m, s, st, errs) {
  const tid = m.id + "." + s.token, out = h("div", {}), cur = st[s.key];
  if (!S[tid] && !I.saved[tid]) return errs.length ? h("div", {}, errs) : null;
  const b = h("button", { className: "btn small", type: "button", onclick: async () => {
    b.disabled = true;
    try {
      const q = { token: S[tid] || "", saved: tid }, r = await api("telegram_id", q);
      out.replaceChildren(h("p", { className: "good" }, "Now ", h("a", { href: r.link, target: "_blank", rel: "noreferrer noopener" }, "open your bot in Telegram"), " and press Start. Waiting for you…"));
      for (let n = 0; n < 100; n++) {
        await new Promise((ok) => setTimeout(ok, 3000));
        if (!out.isConnected) return;
        const w = await api("telegram_id", { ...q, code: r.code });
        if (w.id) { st[s.key] = w.id; save(); return draw(); }
      }
      out.replaceChildren(h("div", { className: "err" }, "Nothing came in. Press the button to try again."));
    } catch (x) { out.replaceChildren(h("div", { className: "err" }, x.message)); }
    b.disabled = false;
  } }, cur ? "Connect again" : "Connect my Telegram");
  return h("div", { className: "field" }, h("label", {}, s.label), s.help ? h("small", {}, s.help) : null, cur ? h("p", { className: "good" }, "Connected ✓") : null, b, out, errs);
}
function listField(m, s, st, errs) {
  const rows = (st[s.key] = st[s.key] || []);
  const one = (r, i) => h("div", { className: "row" }, h("div", { className: "top" }, h("b", {}, r.name || `${s.one[0].toUpperCase() + s.one.slice(1)} ${i + 1}`), h("button", { className: "btn small", onclick: () => { rows.splice(i, 1); save(); draw(); } }, "Remove")),
    h("div", { className: "pair" }, s.fields.map((f) => {
      if (f.when && !Object.entries(f.when).every(([k, v]) => v.includes(r[k] ?? s.fields.find((x) => x.key === k).default))) return null;
      if (f.type === "secret") return secretField(`${m.id}.${s.key}.${r.id}.${f.key}`, f.label, f.help);
      const ctl = f.type === "choice" ? h("select", { "aria-label": f.label, onchange: (e) => { r[f.key] = e.target.value; save(); draw(); } }, f.choices.map(([v, t]) => h("option", { value: v, selected: v === (r[f.key] ?? f.default) }, t)))
        : h("input", { type: "text", "aria-label": f.label, value: r[f.key] || "", placeholder: f.placeholder || "", spellcheck: "false", onchange: (e) => { r[f.key] = e.target.value.trim(); save(); } });
      return h("div", { className: "field" }, h("label", {}, f.label), f.help ? h("small", {}, f.help) : null, ctl);
    })));
  return h("div", { className: errs.length ? "bad" : "" }, h("p", {}, h("b", {}, s.label), s.help ? h("small", {}, linkify(s.help)) : null), rows.map(one),
    h("button", { className: "btn small", onclick: () => { const r = { id: "r" + Date.now().toString(36) }; for (const f of s.fields) if (f.default) r[f.key] = f.default; rows.push(r); save(); draw(); } }, "Add a " + s.one), errs);
}
function details() {
  const acc = installs().filter((m) => m.account), o = A.owner;
  const text = (key, label, help, type = "text") => { const e = errFor("", "owner." + key); return h("div", { className: "field" + (e.length ? " bad" : "") }, h("label", {}, label), h("small", {}, help), h("input", { type, value: o[key] || "", "aria-label": label, autocomplete: "off", spellcheck: "false", onchange: (x) => { o[key] = x.target.value.trim(); save(); } }), e); };
  const secs = installs().map((m) => {
    const all = m.settings || [], norm = all.filter((s) => !s.advanced).map((s) => field(m, s)).filter(Boolean), adv = all.filter((s) => s.advanced).map((s) => field(m, s)).filter(Boolean);
    const general = ERR.filter((e) => e.app === m.id && !e.key).map((e) => h("div", { className: "err" }, e.text));
    return norm.length || adv.length || general.length ? h("div", { className: "card", id: "set-" + m.id }, h("h3", {}, m.title), h("p", {}), general, norm, adv.length ? h("details", { open: adv.some((x) => x.classList.contains("bad")) }, h("summary", {}, "More options"), adv) : null) : null;
  }).filter(Boolean);
  page(h("h1", {}, "A few details"), h("p", { className: "lead" }, "Passwords between the apps are made for you. You only fill in what only you know."),
    acc.length ? h("div", { className: "card" }, h("h3", {}, "Your login"), h("p", { className: "muted" }, "One login for you, set up in: " + acc.map((m) => m.title).join(", ") + ". You can change it per app later."),
      text("name", "Login name", "Letters and numbers, no spaces."), h("div", { className: errFor("", "owner.password").length ? "bad" : "" }, secretField("owner.password", "Password", I.again ? "The same one as last time. It isn't kept here, so the wizard needs it again. Apps you already have keep their own password." : "At least 12 characters. A short sentence works well."), errFor("", "owner.password")),
      text("email", "E-mail address (optional)", "Some apps use an e-mail address as login name. Nothing is ever sent to it.", "email")) : null, secs,
    acc.length || secs.length ? null : h("p", {}, "Nothing to fill in for the apps you picked."));
  bar("Next: check");
}

// ── 6 review ──
async function review() {
  page(h("h1", {}, "Check"), h("p", { className: "lead" }, "One moment, looking at everything…")); bar(null);
  try { SUM = await api("summary", { answers: A, secrets: S }); } catch (x) { page(h("h1", {}, "Check"), h("div", { className: "note bad" }, h("p", {}, x.message))); return bar(null); }
  if (step !== 5) return;
  ERR = SUM.errors;
  const where = (e) => (e.key === "apps" || e.key === "self_url" || e.key === "mode" ? 1 : e.key.startsWith("folder.") ? 3 : 4);
  const fix = (to) => h("button", { className: "btn small", onclick: () => { const keep = ERR; step = to; draw(true); ERR = keep; STEPS[step][1](); } }, "Fix it");
  const hard = SUM.warnings.filter((w) => w[0] === "!"), soft = SUM.warnings.filter((w) => w[0] !== "!");
  TODO = new Set([...ERR.map(where), ...(hard.length ? [1] : [])]); rail();
  page(h("h1", {}, ERR.length || hard.length ? "Almost there" : "Ready to install"),
    h("p", { className: "lead" }, ERR.length || hard.length ? "These need fixing first." : "This is what will happen. After you press Install you can leave it alone; it takes 10 minutes to an hour, depending on your internet."),
    ERR.length ? h("div", { className: "note bad" }, h("ul", {}, ERR.map((e) => h("li", {}, e.text, " ", fix(where(e)))))) : null,
    hard.length ? h("div", { className: "note bad" }, h("ul", {}, hard.map((w) => h("li", {}, w.slice(1), " ", fix(1))))) : null,
    soft.length ? h("div", { className: "note" }, h("ul", {}, soft.map((w) => h("li", {}, w)))) : null,
    h("h2", {}, "Apps"), h("div", { className: "card scroll" }, h("table", {}, h("tbody", {}, SUM.apps.map((a) => h("tr", {}, h("td", {}, h("b", {}, a.title)), h("td", { className: a.blocked ? "err" : "" }, a.blocked ? "Blocked: see above" : a.mode === "self" ? "You install it yourself" : "Installed for you" + (a.gpu !== "cpu" ? ", on the graphics card" : "") + (a.extra ? " (needed by another app)" : ""))))))),
    h("h2", {}, "Folders"), h("div", { className: "card scroll" }, h("table", {}, h("tbody", {}, SUM.folders.map((f) => h("tr", {}, h("td", {}, f.label), h("td", {}, h("code", {}, f.path)), h("td", {}, gb(f.free) + " free")))))),
    SUM.steps.length ? h("details", {}, h("summary", {}, "Every step, for the curious"), h("ol", {}, SUM.steps.map((s) => h("li", {}, s.title)))) : null);
  const ok = !ERR.length && !hard.length;
  bar(ok ? "Install" : null, { main: async () => { try { const r = await api("install", {}); if (!r.ok) { ERR = r.errors; return review(); } step = 6; await poll(); draw(true); } catch (x) { alert(x.message); } }, text: ok ? `About ${Math.round(SUM.disk_gb)} GB to download` : "" });
}

// ── 7 install ──
function command(c, open) {                                          // something to paste: what it does, the line itself, what you should see
  const b = h("button", { className: "btn small", type: "button", onclick: async () => { try { await navigator.clipboard.writeText(c.cmd); b.textContent = "Copied"; } catch (x) { getSelection().selectAllChildren(line); b.textContent = "Selected"; } } }, "Copy"), line = h("code", { className: "line" }, c.cmd);
  return h("details", { className: "cmd", open: !!open }, h("summary", {}, c.title), h("p", {}, c.does), h("div", { className: "paste" }, line, b), h("p", {}, h("b", {}, "You should see: "), c.see));
}
function lastCard(c) {                                               // what still deserves attention when all is done, like the first backup
  const busy = c.state === "busy", a = c.away;
  return h("div", { className: "card last" }, h("h2", {}, c.title), c.lines.map((l) => h("p", {}, l)),
    c.state === "ok" ? h("div", { className: "note ok", role: "status" }, h("p", {}, "✓ " + c.text)) : c.state === "fail" ? h("div", { className: "note bad", role: "alert" }, h("p", {}, c.text)) : null,
    busy ? h("p", { role: "status" }, h("span", { className: "spin", "aria-hidden": "true" }), " " + c.busy) : null,
    c.button && !busy ? h("button", { className: "btn" + (c.state === "ok" ? " small" : " main"), type: "button", onclick: async (e) => { e.target.disabled = true; await api("press", { id: c.id }).catch(() => {}); await poll(); const y = window.scrollY; draw(); window.scrollTo(0, y); } }, c.state ? "Make another one" : c.button) : null,
    c.command && !busy ? command(c.command, c.state === "fail") : null,
    a ? [h("h3", {}, a.title), h("p", {}, a.text), h("ol", {}, a.steps.map((s) => h("li", {}, s))), h("div", { className: "note" }, h("p", {}, a.warn)), a.command ? command(a.command) : null] : null);
}
async function poll() { try { I.job = await api("progress"); I.offline = false; } catch (x) { I.offline = true; } }
function install() {
  const j = I.job; if (!j || j.state === "none") { step = 5; return draw(); }
  const done = j.steps.filter((s) => ["ok", "skip"].includes(s.status)).length, mark = { ok: "✓", skip: "–", fail: "!", pause: "!", wait: "" };
  const run = j.state === "running", title = { running: "Installing", done: "Your server is ready", failed: "Not everything worked", paused: "Not finished yet" }[j.state] || "Installing";
  const notes = Object.entries(j.notes || {}).flatMap(([id, ns]) => ns.map((n) => [mod(id)?.title || id, n]));
  const list = h("ul", { className: "job" }, j.steps.map((s) => h("li", { className: s.status }, h("span", { className: "mark" }, s.status === "run" ? h("span", { className: "spin", role: "img", "aria-label": "busy" }) : mark[s.status]), h("b", {}, s.title), h("span", {}),
    s.text ? h("div", { className: "what" }, s.text) : null, s.link ? h("p", { className: "what" }, h("a", { className: "btn main", href: s.link.url, target: "_blank", rel: "noreferrer noopener" }, s.link.label)) : null, s.detail ? h("div", { className: "detail" }, s.detail) : null)));
  const bar2 = h("div", { className: "meter", role: "progressbar", "aria-valuenow": String(done), "aria-valuemax": String(j.steps.length) }, h("div", {}));
  bar2.firstChild.style.width = (100 * done / Math.max(1, j.steps.length)) + "%";
  page(h("h1", {}, title),
    h("p", { className: "lead" }, j.state === "done" ? "Everything is installed and running. Bookmark these addresses." : j.state === "paused" ? j.message : j.state === "failed" ? j.message : I.dash ? "You can close this page; the work goes on. The dashboard itself can be away for a moment." : "You can close this page; the work goes on as long as the terminal window stays open."),
    I.offline ? h("div", { className: "note bad" }, h("p", {}, GONE())) : null, j.state === "done" ? null : bar2,
    (j.links || []).length ? h("div", { className: "links" }, j.links.map((l) => h("a", { href: l.url, target: "_blank", rel: "noreferrer noopener" }, h("b", {}, l.title), h("small", {}, l.tagline), h("small", {}, l.url)))) : null,
    run ? null : (j.cards || []).map(lastCard),
    !run && notes.length ? [h("h2", {}, "Good to know"), h("div", { className: "card" }, h("ul", {}, notes.map(([t, n]) => h("li", {}, h("b", {}, t + ": "), n))))] : null,
    j.state === "done" && j.steps.some((s) => s.id === "handoff") ? h("p", {}, "A full description of this server is in ", h("code", {}, I.work + "/SERVER.md"), ". Give it to an AI helper if you ever need help.") : null,
    j.state === "done" ? h("details", {}, h("summary", {}, "What was done"), list) : list,
    h("p", {}, h("a", { href: "api/log", target: "_blank" }, "Technical log")));
  $("#bar").replaceChildren();
  if (run || (j.cards || []).some((c) => c.state === "busy")) timer = setTimeout(async () => { await poll(); if (step === 6) { const y = window.scrollY; draw(); window.scrollTo(0, y); } }, 1500);
  if (run) return;
  if (j.state === "done") bar(I.dash ? "Back to the dashboard" : "Close the wizard", { back: false, main: async () => { await api("quit", {}).catch(() => {}); if (I.dash) return location.assign("/"); page(h("h1", {}, "All done"), h("p", {}, "You can close this page. Start the wizard again whenever you want to change something.")); $("#bar").replaceChildren(); } });
  else if (j.state !== "ready") bar("Try again", { back: j.way ? () => redo(j.way).catch((x) => alert(x.message)) : true, main: async () => { await api("install", {}); await poll(); draw(true); }, text: "Only does what isn't finished yet" });
}

(async () => {
  try { I = await api("info"); } catch (x) { return page(h("h1", {}, "No connection"), h("p", {}, x.message)); }
  defaults();
  const [to, app] = location.hash.slice(1).split("/");                // a button on the dashboard opens it at the right page
  if (I.job && I.job.state !== "none" && (!I.dash || I.job.state !== "done")) step = 6;
  else if (I.dash) step = { apps: 1, add: 1, access: 2, storage: 3, details: 4 }[to] ?? 1;
  if (to === "add" && mod(app) && !on(app)) { A.apps[app] = { ...A.apps[app], mode: "install", gpu: bestGpu(mod(app)) }; save(); }
  draw();
  const at = app && document.getElementById((step === 1 ? "app-" : "set-") + app);
  if (at) { const c = at.closest(".app, .card") || at; c.classList.add("here"); c.scrollIntoView({ block: "center" }); }
})();
