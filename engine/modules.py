"""The apps. Each one is a folder in modules/ with a module.json; add-on packs can bring more, or change existing ones.

The engine knows no app by name: what an app needs, asks and does is in its own folder.
"""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path

from . import common as C

CATEGORIES = [("media", "Watch, listen and read"), ("photos", "Photos"), ("home", "Home and paperwork"),
              ("house", "Smart home and cameras"), ("tools", "Tools"), ("care", "Looking after the server")]


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class Module:
    def __init__(self, folder: Path):
        self.id = folder.name
        self.folders = [folder]                         # the app's own folder, then what packs put on top
        self.data = json.loads((folder / "module.json").read_text())

    def overlay(self, folder: Path):
        self.folders.append(folder)
        self.data = C.deep_merge(self.data, json.loads((folder / "overlay.json").read_text()))

    def get(self, key, default=None):
        return self.data.get(key, default)

    @property
    def title(self) -> str:
        return self.data["title"]

    @property
    def host(self) -> bool:
        """Runs on the computer itself instead of in Docker."""
        return self.data.get("kind") == "host"

    def file(self, name: str) -> Path | None:
        """The newest version of a file: an add-on pack's one wins over the app's own."""
        return next((f / name for f in reversed(self.folders) if (f / name).exists()), None)

    def hooks(self) -> list:
        """The app's hooks.py files (own first, then packs')."""
        out = []
        for i, f in enumerate(self.folders):
            if i == 0 and self.data.get("own_hooks") is False:      # a pack does this app's first start its own way
                continue
            if (f / "hooks.py").exists():
                out.append(_load(f"hooks_{C.slug(self.id)}_{i}", f / "hooks.py"))
        return out

    def public(self) -> dict:
        """What the web page gets to see."""
        keep = ("title", "tagline", "about", "category", "site", "ram_mb", "disk_gb", "needs", "goes_with", "dirs", "settings",
                "default", "private", "ports", "self", "only_you", "note", "order", "account", "locked")
        d = {k: self.data[k] for k in keep if k in self.data}
        d["id"] = self.id
        d["gpu"] = {k: v.get("note", "") for k, v in (self.data.get("gpu") or {}).items()}
        d["gpu_need"] = self.data.get("gpu_need", "")
        return d


class Catalog:
    def __init__(self, root: Path = C.ROOT, packs: bool = True):
        self.modules: dict[str, Module] = {}
        self.folders: dict = json.loads((root / "modules" / "folders.json").read_text())
        self.defaults: dict = {}
        self.pack = ""
        self.packs: list[Path] = []
        self.ways: dict = {}                            # other ways to begin than picking apps, like a restore
        for f in sorted((root / "modules").iterdir()):
            if (f / "module.json").exists():
                self.modules[f.name] = Module(f)
        for p in sorted(root.glob("*/pack.json")) if packs else []:
            info = json.loads(p.read_text())
            self.pack = info.get("title", "")
            self.packs.append(p.parent)
            self.folders = C.deep_merge(self.folders, info.get("folders") or {})
            self.defaults = C.deep_merge(self.defaults, info.get("defaults") or {})
            for i in info.get("hide") or []:              # it has something of its own for that
                self.modules.pop(i, None)
            for w in sorted((p.parent / "ways").glob("*.py")):
                self.ways[w.stem] = _load(f"way_{w.stem}", w)
            mods = p.parent / "modules"
            for f in sorted(mods.iterdir()) if mods.exists() else []:
                if (f / "module.json").exists():
                    self.modules[f.name] = Module(f)
                elif (f / "overlay.json").exists() and f.name in self.modules:
                    self.modules[f.name].overlay(f)

    def order(self, ids) -> list[str]:
        """The picked apps plus everything they need, in the order they have to start."""
        out: list[str] = []
        seen: set[str] = set()

        def visit(i):
            if i in seen or i not in self.modules:
                return
            seen.add(i)
            for n in self.modules[i].get("needs") or []:
                visit(n)
            # not needed, but if it's there it has to come first
            for n in self.modules[i].get("after") or []:
                if n in ids:
                    visit(n)
            out.append(i)
        for i in sorted(ids, key=lambda x: (self.modules[x].get("order", 50), x) if x in self.modules else (99, x)):
            visit(i)
        return out

    def problems(self) -> list[str]:
        """Mistakes in the module files themselves (for the tests)."""
        bad = []
        cats = {c for c, _ in CATEGORIES}
        ports: dict[int, str] = {}
        for i, m in self.modules.items():
            for k in ("title", "tagline", "about", "category", "site", "ram_mb"):
                if k not in m.data:
                    bad.append(f"{i}: '{k}' is missing")
            if m.get("category") not in cats:
                bad.append(f"{i}: unknown category {m.get('category')}")
            for n in m.get("needs") or []:
                if n not in self.modules:
                    bad.append(f"{i}: needs unknown app {n}")
            for d in m.get("dirs") or []:
                if d not in self.folders:
                    bad.append(f"{i}: unknown folder {d}")
            if not m.host and not m.file("compose.yml"):
                bad.append(f"{i}: no compose.yml")
            if not m.host:
                for g, v in (m.get("gpu") or {}).items():
                    if v.get("compose") and not m.file(v["compose"]):
                        bad.append(f"{i}: {v['compose']} is missing")
            for p in m.get("ports") or []:
                for n in (p["default"], p.get("https")):
                    if n and n in ports and ports[n] != i:
                        bad.append(f"{i}: port {n} is also used by {ports[n]}")
                    if n:
                        ports[n] = i
        return bad
