"""Locations of mutable state. Standard library only: the bootstrap imports this."""
from __future__ import annotations

import os
import sys
from pathlib import Path

APP = "meme-maker"
SKILL_DIR = Path(__file__).resolve().parents[2]
ASSETS = SKILL_DIR / "assets"
SCHEMAS = SKILL_DIR / "schemas"


def _base(kind: str) -> Path:
    """Directory for kind in {config, data, cache, state}."""
    home = os.environ.get("MEME_MAKER_HOME")
    if home:  # one root for everything; used by tests and portable installs
        return Path(home).expanduser() / kind
    env = {"config": "XDG_CONFIG_HOME", "data": "XDG_DATA_HOME",
           "cache": "XDG_CACHE_HOME", "state": "XDG_STATE_HOME"}[kind]
    value = os.environ.get(env)
    if value and os.path.isabs(value):
        return Path(value) / APP
    user = Path.home()
    if os.name == "nt":
        roaming = Path(os.environ.get("APPDATA") or user / "AppData" / "Roaming")
        local = Path(os.environ.get("LOCALAPPDATA") or user / "AppData" / "Local")
        return {"config": roaming / APP / "config", "data": roaming / APP / "data",
                "cache": local / APP / "cache", "state": local / APP / "state"}[kind]
    if sys.platform == "darwin":
        support = user / "Library" / "Application Support" / APP
        return {"config": support / "config", "data": support / "data",
                "cache": user / "Library" / "Caches" / APP,
                "state": support / "state"}[kind]
    fallback = {"config": ".config", "data": ".local/share",
                "cache": ".cache", "state": ".local/state"}[kind]
    return user / fallback / APP


def config_dir() -> Path:
    return _base("config")


def data_dir() -> Path:
    return _base("data")


def cache_dir() -> Path:
    return _base("cache")


def state_dir() -> Path:
    return _base("state")
