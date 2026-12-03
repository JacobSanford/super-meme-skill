"""Output files, sidecars and per-session history."""
from __future__ import annotations

import datetime as dt
import hashlib
from pathlib import Path

import PIL

from . import ENGINE_VERSION, PLAN_SCHEMA_VERSION, paths
from .fsutil import atomic_write_bytes, read_json, reserve_exact, reserve_unique, slugify, write_json

_EXT = {"png": ".png", "jpeg": ".jpg", "jpg": ".jpg", "gif": ".gif", "webp": ".webp",
        "mp4": ".mp4"}
_FORMAT_OF_EXT = {".png": "png", ".jpg": "jpeg", ".jpeg": "jpeg", ".gif": "gif", ".webp": "webp",
                  ".mp4": "mp4"}
ANIMATED_FORMATS = ("gif", "webp", "mp4")


class OutputError(Exception):
    pass


def choose_format(cfg: dict, plan: dict, override: str | None, output: str | None) -> str:
    spec = plan.get("output") or {}
    animated = bool(spec.get("animated"))
    if override:
        fmt = override.lower()
    elif output and Path(output).suffix.lower() in _FORMAT_OF_EXT:
        fmt = _FORMAT_OF_EXT[Path(output).suffix.lower()]
    else:
        fmt = str(spec.get("format")
                  or (cfg["animation"]["format"] if animated else cfg["output"]["format"])).lower()
    fmt = "jpeg" if fmt == "jpg" else fmt
    if fmt not in _EXT:
        raise OutputError(f"unsupported output format {fmt!r}; use png, jpeg, gif, webp or mp4")
    if animated and fmt not in ANIMATED_FORMATS:
        raise OutputError(f"animated output is written as gif, webp or mp4; {fmt} holds one frame")
    if not animated and fmt in ANIMATED_FORMATS:
        raise OutputError(f"{fmt} is written for animated output only; pass --animated with an "
                          "animated source, or use png or jpeg")
    return fmt


def default_stem(plan: dict) -> str:
    template = slugify(plan.get("template_id") or "custom", 32, "custom")
    words = " ".join(str(layer.get("text", "")) for layer in plan.get("layers") or [])
    return f"{dt.datetime.now():%Y%m%d-%H%M%S}-{template}-{slugify(words, 40, 'meme')}"


def reserve(cfg: dict, plan: dict, fmt: str, output: str | None, replace: str | None) -> Path:
    """Decide where the image goes and claim the name.

    replace: an existing file to overwrite on the user's explicit request.
    output: a directory, or a file path that must be free.
    """
    ext = _EXT[fmt]
    if replace:
        target = Path(replace).expanduser()
        if target.suffix.lower() not in _FORMAT_OF_EXT:
            raise OutputError("--replace needs a .png, .jpg, .gif, .webp or .mp4 path")
        if _FORMAT_OF_EXT[target.suffix.lower()] != fmt:
            raise OutputError(f"--replace points at a {target.suffix} file and the result is "
                              f"{fmt}; pass a matching --format or another path")
        return target
    if output:
        target = Path(output).expanduser()
        if target.suffix.lower() in _FORMAT_OF_EXT:
            try:
                return reserve_exact(target)
            except FileExistsError:
                raise OutputError(f"{target} exists; choose another name or pass --replace "
                                  "when the user asked for replacement") from None
        directory = target
    else:
        directory = Path(cfg["output"]["directory"]).expanduser()
    return reserve_unique(directory, default_stem(plan), ext)


def sidecar_path(cfg: dict, image_path: Path) -> Path:
    if cfg["metadata"]["location"] == "data":
        return paths.data_dir() / "sidecars" / (image_path.name + ".json")
    return image_path.with_suffix(image_path.suffix + ".json")


def write_sidecar(cfg: dict, image_path: Path, image_bytes: bytes, plan: dict, report: dict,
                  findings: dict, source: dict, fmt: str) -> Path:
    body = {
        "sidecar_version": 1,
        "schema_version": PLAN_SCHEMA_VERSION,
        "created": dt.datetime.now().astimezone().isoformat(timespec="seconds"),
        "engine": {"meme_maker": ENGINE_VERSION, "pillow": PIL.__version__},
        "template_id": plan.get("template_id"),
        "source": {k: source.get(k) for k in (
            "sha256", "url", "source_page", "provider", "origin", "retrieved", "width", "height",
            "format", "creator", "license")},
        "plan": plan,
        "render": report,
        "validation": findings,
        "output": {"file": str(image_path), "format": fmt,
                   "width": report["canvas"]["width"], "height": report["canvas"]["height"],
                   "sha256": hashlib.sha256(image_bytes).hexdigest()},
    }
    if report.get("animation"):
        body["output"]["frames"] = report["animation"]["frames"]
    target = sidecar_path(cfg, image_path)
    write_json(target, body)
    return target


def _session_file(session: str | None) -> Path:
    return paths.state_dir() / "sessions" / (slugify(session or "default", 64, "default") + ".json")


def record(session: str | None, image_path: Path, sidecar: Path | None, plan: dict) -> None:
    file = _session_file(session)
    data = read_json(file, {"history": []})
    data["history"].append({
        "created": dt.datetime.now().astimezone().isoformat(timespec="seconds"),
        "output": str(image_path), "sidecar": str(sidecar) if sidecar else None,
        "template_id": plan.get("template_id"),
        "source_sha256": (plan.get("source") or {}).get("sha256")})
    data["history"] = data["history"][-500:]
    write_json(file, data)


def history(session: str | None) -> list[dict]:
    return read_json(_session_file(session), {"history": []})["history"]


def all_history() -> list[dict]:
    """Results of every session, newest first, one entry per existing output file."""
    entries = []
    for file in (paths.state_dir() / "sessions").glob("*.json"):
        entries.extend(read_json(file, {"history": []}).get("history", []))
    entries.sort(key=lambda e: e.get("created") or "", reverse=True)
    seen, out = set(), []
    for entry in entries:
        path = entry.get("output")
        if path and path not in seen and Path(path).is_file():
            seen.add(path)
            out.append(entry)
    return out


def usage(days: int, templates_by_image: dict[str, str] | None = None) -> list[dict]:
    """Renders per template over the last `days` days, most used first.

    Counts each output file once, across every session; a corrected render that
    replaced its file counts as one use. A render made from a bare image is
    counted under the template that owns that image hash in templates_by_image,
    or under `image:<hash prefix>` when the image belongs to no template.
    """
    owners = templates_by_image or {}

    def template_of(entry: dict) -> str | None:
        sha = entry.get("source_sha256")
        return entry.get("template_id") or owners.get(sha) or (f"image:{sha[:12]}" if sha else None)

    since = dt.datetime.now().astimezone() - dt.timedelta(days=days)

    def recent(entry: dict) -> bool:
        try:
            return dt.datetime.fromisoformat(entry["created"]) >= since
        except (KeyError, TypeError, ValueError):
            return False
    latest: dict[str, dict] = {}
    for file in (paths.state_dir() / "sessions").glob("*.json"):
        for entry in read_json(file, {"history": []}).get("history", []):
            if entry.get("output") and template_of(entry) and recent(entry):
                latest[entry["output"]] = entry
    counts: dict[str, dict] = {}
    for entry in latest.values():
        tid = template_of(entry)
        item = counts.setdefault(tid, {"template_id": tid, "uses": 0, "last_used": ""})
        item["uses"] += 1
        item["last_used"] = max(item["last_used"], entry["created"][:10])
    return sorted(counts.values(), key=lambda i: (-i["uses"], i["last_used"], i["template_id"]))


def draft_path(session: str | None, suffix: str = "draft") -> Path:
    return paths.state_dir() / "drafts" / f"{slugify(session or 'default', 64, 'default')}-{suffix}.png"


def work_dir(session: str | None) -> Path:
    path = paths.state_dir() / "work" / slugify(session or "default", 64, "default")
    path.mkdir(parents=True, exist_ok=True)
    return path


def write_image(path: Path, data: bytes) -> None:
    atomic_write_bytes(path, data)
