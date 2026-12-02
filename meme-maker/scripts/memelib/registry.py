"""Template registry: a read-only seed file under a writable user layer.

The user layer lives in $XDG_DATA_HOME/meme-maker/registry.yaml. Every field
written there carries a provenance tag: `user` for explicit corrections,
`auto` for values recorded by discovery. Automatic updates leave `user`
fields untouched unless forced.
"""
from __future__ import annotations

import copy
import datetime as dt
import re
from pathlib import Path

import yaml

from . import paths
from .fsutil import atomic_write_text, slugify
from .validate import schema_errors

SEED_FILE = paths.ASSETS / "seed-registry.yaml"
_SEARCH_WEIGHTS = (("name", 5), ("aliases", 5), ("use_cases", 3), ("humour", 3),
                   ("tone", 3), ("description", 2), ("composition_type", 2), ("era", 1))
_STOP = {"a", "an", "the", "of", "to", "and", "or", "in", "on", "for", "is", "it", "that",
         "with", "when", "while", "meme", "about"}


class RegistryError(Exception):
    pass


def _tokens(text: str) -> list[str]:
    return [t for t in re.findall(r"[a-z0-9]+", str(text).lower()) if t not in _STOP]


def _flat(value) -> str:
    if isinstance(value, (list, tuple)):
        return " ".join(_flat(v) for v in value)
    return "" if value is None else str(value)


class Registry:
    def __init__(self, user_file: Path | None = None, seed_file: Path | None = None):
        self.user_file = Path(user_file) if user_file else paths.data_dir() / "registry.yaml"
        self.seed_file = Path(seed_file) if seed_file else SEED_FILE
        seed = self._read(self.seed_file)
        self.seed = {t["id"]: t for t in seed.get("templates", [])}
        user = self._read(self.user_file)
        self.user = user.get("templates") or {}
        self.removed = set(user.get("removed") or [])

    @staticmethod
    def _read(path: Path) -> dict:
        try:
            data = yaml.safe_load(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {}
        if data is None:
            return {}
        if not isinstance(data, dict):
            raise RegistryError(f"{path}: expected a mapping at the top level")
        return data

    def _save(self) -> None:
        body = {"version": 1, "templates": self.user, "removed": sorted(self.removed)}
        atomic_write_text(self.user_file,
                          yaml.safe_dump(body, sort_keys=False, allow_unicode=True, width=100))

    # -- reading ---------------------------------------------------------
    def _merged(self, tid: str) -> dict | None:
        if tid in self.removed:
            return None
        base = copy.deepcopy(self.seed.get(tid) or {})
        over = self.user.get(tid)
        if not base and over is None:
            return None
        provenance = {}
        if over:
            provenance = dict(over.get("_provenance") or {})
            for key, value in over.items():
                if key == "_provenance":
                    continue
                if key == "layouts":
                    layouts = {l["id"]: l for l in base.get("layouts") or []}
                    layouts.update({l["id"]: copy.deepcopy(l) for l in value or []})
                    base["layouts"] = list(layouts.values())
                else:
                    base[key] = copy.deepcopy(value)
        base["id"] = tid
        base["origin"] = "seed+user" if tid in self.seed and over else \
            ("seed" if tid in self.seed else "user")
        if provenance:
            base["_provenance"] = provenance
        return base

    def all(self) -> list[dict]:
        ids = list(self.seed) + [i for i in self.user if i not in self.seed]
        return [t for t in (self._merged(i) for i in ids) if t]

    def get(self, key: str) -> dict | None:
        """Template by id, name or alias."""
        if not key:
            return None
        found = self._merged(key) or self._merged(slugify(key, 80, ""))
        if found:
            return found
        wanted = re.sub(r"[^a-z0-9]", "", key.lower())
        for template in self.all():
            names = [template.get("name", "")] + list(template.get("aliases") or [])
            if any(re.sub(r"[^a-z0-9]", "", n.lower()) == wanted for n in names):
                return template
        return None

    def search(self, query: str, limit: int = 10) -> list[dict]:
        """Token-overlap ranking; a retrieval aid, with selection left to Claude."""
        terms = set(_tokens(query))
        if not terms:
            return []
        scored = []
        for template in self.all():
            score = 0.0
            for field, weight in _SEARCH_WEIGHTS:
                words = set(_tokens(_flat(template.get(field))))
                score += weight * len(terms & words)
                score += 0.5 * weight * sum(1 for t in terms for w in words
                                            if t != w and len(t) > 3 and (t in w or w in t))
            if score > 0:
                scored.append((score, template))
        scored.sort(key=lambda pair: (-pair[0], pair[1]["id"]))
        return [dict(t, score=round(s, 1)) for s, t in scored[:limit]]

    # -- writing ---------------------------------------------------------
    def upsert(self, entry: dict, origin: str = "auto", force: bool = False) -> dict:
        """Add or update a template. Returns {'id', 'skipped': [fields kept]}.

        origin 'auto' records discovered values and skips fields the user has
        corrected; origin 'user' always applies and marks the fields as user's.
        """
        if origin not in {"auto", "user"}:
            raise RegistryError("origin must be 'auto' or 'user'")
        entry = {k: v for k, v in copy.deepcopy(entry).items()
                 if k not in {"origin", "_provenance", "score"}}
        tid = entry.get("id") or slugify(entry.get("name", ""), 80, "")
        if not tid or slugify(tid, 80, "") != tid:
            raise RegistryError("template id must be a lowercase hyphenated slug")
        was_removed = tid in self.removed
        self.removed.discard(tid)  # writing to a removed seed entry restores it
        current = self._merged(tid) or {}
        candidate = {**current, **entry, "id": tid}
        candidate.pop("origin", None)
        candidate.pop("_provenance", None)
        problems = schema_errors(candidate, "template.schema.json")
        if problems:
            if was_removed:
                self.removed.add(tid)
            raise RegistryError("template is invalid: " + "; ".join(problems))
        record = self.user.setdefault(tid, {})
        provenance = record.setdefault("_provenance", {})
        skipped = []
        for field, value in entry.items():
            if field == "id":
                continue
            if field == "layouts":
                kept = {l["id"]: l for l in record.get("layouts") or []}
                for item in value or []:
                    key = f"layouts.{item['id']}"
                    if origin == "auto" and provenance.get(key) == "user" and not force:
                        skipped.append(key)
                        continue
                    kept[item["id"]] = item
                    provenance[key] = origin
                if kept:
                    record["layouts"] = list(kept.values())
                continue
            if origin == "auto" and provenance.get(field) == "user" and not force:
                skipped.append(field)
                continue
            if current.get(field) == value and field not in record:
                continue  # identical to the seed value; keep the user layer small
            record[field] = value
            provenance[field] = origin
        if not provenance:
            record.pop("_provenance", None)
        if not record:
            self.user.pop(tid, None)
        self._save()
        return {"id": tid, "skipped": skipped}

    def set_field(self, tid: str, field: str, value) -> dict:
        template = self.get(tid)
        if not template:
            raise RegistryError(f"no template {tid!r}")
        return self.upsert({"id": template["id"], field: value}, origin="user")

    def record_retrieval(self, tid: str, image: dict) -> None:
        """Note a successful download against a template (automatic fields)."""
        self.upsert({"id": tid, "cached_image": image["sha256"],
                     "last_retrieved": dt.date.today().isoformat(),
                     "dimensions": {"width": image["width"], "height": image["height"],
                                    "aspect_ratio": image["aspect_ratio"]}}, origin="auto")

    def remove(self, tid: str) -> str:
        template = self.get(tid)
        if not template:
            raise RegistryError(f"no template {tid!r}")
        tid = template["id"]
        self.user.pop(tid, None)
        if tid in self.seed:
            self.removed.add(tid)
        self._save()
        return tid


def pick_layout(template: dict, image: dict, layout_id: str | None = None) -> dict | None:
    """Layout usable for this exact image, with how it matched.

    A layout bound to the image's hash matches exactly. A layout with the same
    aspect ratio (within 2 %) matches by shape and is reported as provisional,
    because another crop of the same shape can still place things differently.
    """
    layouts = template.get("layouts") or []
    if layout_id:
        layouts = [l for l in layouts if l["id"] == layout_id]
    ratio = image["width"] / image["height"]
    by_shape = None
    for item in layouts:
        if item.get("image_sha256") and item["image_sha256"] == image["sha256"]:
            return dict(item, match="hash", effective_status=item.get("status", "provisional"))
        wanted = item.get("aspect_ratio")
        if by_shape is None and wanted and abs(wanted - ratio) / wanted <= 0.02:
            by_shape = dict(item, match="aspect_ratio", effective_status="provisional")
    return by_shape
