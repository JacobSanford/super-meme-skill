"""Font lookup, glyph coverage and fallback."""
from __future__ import annotations

import hashlib
import os
import re
import sys
import unicodedata
from functools import lru_cache
from pathlib import Path

from fontTools.ttLib import TTFont, TTLibError

from . import paths

BUNDLED_DIR = paths.ASSETS / "fonts"
BUNDLED = {
    "anton": "Anton-Regular.ttf",
    "lato-bold": "Lato-Bold.ttf",
    "lato-regular": "Lato-Regular.ttf",
    "comic-neue-bold": "ComicNeue-Bold.ttf",
    "pt-serif": "PT_Serif-Web-Regular.ttf",
}
_EXTENSIONS = {".ttf", ".otf", ".ttc"}


def _norm(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", name.lower())


def system_font_dirs(extra=()) -> list[Path]:
    home = Path.home()
    if os.name == "nt":
        dirs = [Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts",
                Path(os.environ.get("LOCALAPPDATA", home)) / "Microsoft" / "Windows" / "Fonts"]
    elif sys.platform == "darwin":
        dirs = [Path("/System/Library/Fonts"), Path("/Library/Fonts"), home / "Library" / "Fonts"]
    else:
        dirs = [Path("/usr/share/fonts"), Path("/usr/local/share/fonts"),
                home / ".local" / "share" / "fonts", home / ".fonts"]
    return [Path(p).expanduser() for p in extra] + dirs


@lru_cache(maxsize=4)
def _system_index(extra: tuple) -> dict:
    index: dict[str, str] = {}
    for root in system_font_dirs(extra):
        if not root.is_dir():
            continue
        for dirpath, _dirs, files in os.walk(root):
            for name in files:
                if Path(name).suffix.lower() in _EXTENSIONS:
                    index.setdefault(_norm(Path(name).stem), os.path.join(dirpath, name))
    return index


@lru_cache(maxsize=64)
def _cmap(path: str) -> frozenset:
    try:
        font = TTFont(path, lazy=True, fontNumber=0)
        return frozenset(font.getBestCmap() or {})
    except (TTLibError, OSError, KeyError):
        return frozenset()


@lru_cache(maxsize=64)
def file_hash(path: str) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _needs_glyph(ch: str) -> bool:
    cat = unicodedata.category(ch)
    if cat.startswith("Z") or cat.startswith("C"):
        return False  # spaces, controls, format characters
    return not 0xFE00 <= ord(ch) <= 0xFE0F  # variation selectors


class Fonts:
    def __init__(self, cfg: dict):
        self.cfg = cfg["fonts"]
        self._extra = tuple(self.cfg.get("search_paths") or ())

    def locate(self, name: str) -> str | None:
        """Path for a bundled alias, an installed font's file stem, or a path."""
        if not name:
            return None
        if name in BUNDLED:
            return str(BUNDLED_DIR / BUNDLED[name])
        candidate = Path(name).expanduser()
        if candidate.suffix.lower() in _EXTENSIONS and candidate.is_file():
            return str(candidate)
        return _system_index(self._extra).get(_norm(name))

    def chain(self, style: str, explicit: str | None = None) -> list[tuple[str, str]]:
        names = ([explicit] if explicit else []) + list(self.cfg.get(style) or []) \
            + list(self.cfg.get("fallback") or [])
        seen, out = set(), []
        for name in names:
            path = self.locate(name)
            if path and path not in seen:
                seen.add(path)
                out.append((name, path))
        return out

    def resolve(self, style: str, text: str, explicit: str | None = None) -> dict:
        """Pick the first font in the chain that covers every character of text.

        Returns name, path, missing (characters no font in the chain covers
        when the best font is used) and fallback (true when the first choice
        was passed over).
        """
        chain = self.chain(style, explicit)
        if not chain:
            raise RuntimeError("no usable font found; the bundled fonts are missing")
        needed = {ord(c) for c in text if _needs_glyph(c)}
        best = None
        for position, (name, path) in enumerate(chain):
            missing = needed - _cmap(path)
            if not missing:
                return {"name": name, "path": path, "missing": [],
                        "fallback": position > 0 or bool(explicit and name != explicit),
                        "requested": explicit or chain[0][0]}
            if best is None or len(missing) < len(best[2]):
                best = (name, path, missing, position)
        name, path, missing, position = best
        return {"name": name, "path": path, "missing": sorted(chr(c) for c in missing),
                "fallback": position > 0 or bool(explicit and name != explicit),
                "requested": explicit or chain[0][0]}

    def available(self) -> dict:
        index = _system_index(self._extra)
        report = {"bundled": sorted(BUNDLED), "styles": {}}
        for style, names in self.cfg.items():
            if style in {"search_paths"} or not isinstance(names, list):
                continue
            report["styles"][style] = [n for n in names if self.locate(n)]
        report["impact_installed"] = "impact" in index
        return report
