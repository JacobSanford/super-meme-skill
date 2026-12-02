"""Configuration: bundled defaults, overlaid by the user's file, then overrides."""
from __future__ import annotations

import copy
import os
from pathlib import Path

import yaml

from . import paths
from .fsutil import atomic_write_text

DEFAULTS_FILE = paths.ASSETS / "default-config.yaml"


def user_config_file() -> Path:
    return paths.config_dir() / "config.yaml"


def deep_merge(base: dict, extra: dict) -> dict:
    out = copy.deepcopy(base)
    for key, value in (extra or {}).items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = deep_merge(out[key], value)
        else:
            out[key] = copy.deepcopy(value)
    return out


def _read_yaml(path: Path) -> dict:
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    if data is None:
        return {}
    if not isinstance(data, dict):
        raise ValueError(f"{path}: expected a mapping at the top level")
    return data


def load(overrides: dict | None = None) -> dict:
    cfg = deep_merge(_read_yaml(DEFAULTS_FILE), _read_yaml(user_config_file()))
    if os.environ.get("MEME_MAKER_OFFLINE", "").lower() in {"1", "true", "yes"}:
        cfg["network"]["offline"] = True
    return deep_merge(cfg, overrides or {})


def get(cfg: dict, dotted: str, default=None):
    node = cfg
    for part in dotted.split("."):
        if not isinstance(node, dict) or part not in node:
            return default
        node = node[part]
    return node


def set_user(dotted: str, value) -> Path:
    """Persist one setting in the user's file. Keys must exist in the defaults."""
    defaults = _read_yaml(DEFAULTS_FILE)
    sentinel = object()
    if get(defaults, dotted, sentinel) is sentinel:
        raise KeyError(f"unknown setting: {dotted}")
    path = user_config_file()
    data = _read_yaml(path)
    node = data
    parts = dotted.split(".")
    for part in parts[:-1]:
        node = node.setdefault(part, {})
        if not isinstance(node, dict):
            raise ValueError(f"{dotted}: {part} holds a value, expected a section")
    node[parts[-1]] = value
    atomic_write_text(path, yaml.safe_dump(data, sort_keys=False, allow_unicode=True))
    return path
