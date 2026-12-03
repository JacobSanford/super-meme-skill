"""Validated image cache, addressed by content hash."""
from __future__ import annotations

import datetime as dt
import hashlib
import io
import warnings
from pathlib import Path

from PIL import Image, ImageOps, UnidentifiedImageError

from . import media, paths
from .download import FetchError, OfflineError, Policy, fetch
from .fsutil import atomic_write_bytes, read_json, write_json

# Raster formats only. SVG and other active or scriptable formats are refused.
FORMATS = {"JPEG": ".jpg", "PNG": ".png", "WEBP": ".webp", "GIF": ".gif"}


class InvalidImage(Exception):
    """The bytes are not an acceptable image."""


def sniff(data: bytes) -> str | None:
    """Format from the file signature, independent of any name or header."""
    if data[:3] == b"\xff\xd8\xff":
        return "JPEG"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "PNG"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return "GIF"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "WEBP"
    return None


def open_image(data: bytes, max_pixels: int, max_dimension: int) -> Image.Image:
    """Decode data fully under pixel limits. Raises InvalidImage."""
    fmt = sniff(data)
    if fmt is None:
        raise InvalidImage("file signature is not JPEG, PNG, GIF or WebP")
    previous = Image.MAX_IMAGE_PIXELS
    Image.MAX_IMAGE_PIXELS = max_pixels
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            probe = Image.open(io.BytesIO(data), formats=[fmt])
            width, height = probe.size
            if width < 1 or height < 1:
                raise InvalidImage("image has no pixels")
            if width > max_dimension or height > max_dimension or width * height > max_pixels:
                raise InvalidImage(f"image is {width}x{height}; the limits are "
                                   f"{max_dimension}px per side and {max_pixels} pixels")
            probe.verify()
            img = Image.open(io.BytesIO(data), formats=[fmt])
            img.load()
            return img
    except InvalidImage:
        raise
    except (Image.DecompressionBombError, Image.DecompressionBombWarning) as exc:
        raise InvalidImage(f"image exceeds the decoded-size limit: {exc}") from exc
    except (UnidentifiedImageError, OSError, SyntaxError, ValueError, EOFError) as exc:
        raise InvalidImage(f"image cannot be decoded: {exc}") from exc
    finally:
        Image.MAX_IMAGE_PIXELS = previous


def dhash(img: Image.Image) -> str:
    """64-bit difference hash; similar images differ in few bits."""
    small = ImageOps.exif_transpose(img).convert("L").resize((9, 8), Image.LANCZOS)
    px = small.tobytes()
    bits = 0
    for row in range(8):
        for col in range(8):
            bits = (bits << 1) | (px[row * 9 + col] > px[row * 9 + col + 1])
    return f"{bits:016x}"


def hamming(a: str, b: str) -> int:
    return bin(int(a, 16) ^ int(b, 16)).count("1")


def _today() -> str:
    return dt.date.today().isoformat()


class ImageCache:
    def __init__(self, cfg: dict, root: Path | None = None):
        self.cfg = cfg
        self.root = Path(root) if root else paths.cache_dir() / "images"
        self.index_file = self.root / "index.json"
        self._index = read_json(self.index_file, {"images": {}, "urls": {}})

    # -- lookups ---------------------------------------------------------
    def entry(self, sha: str) -> dict | None:
        item = self._index["images"].get(sha)
        if item and (self.root / item["file"]).is_file():
            return dict(item, path=str(self.root / item["file"]))
        return None

    def by_url(self, url: str) -> dict | None:
        sha = self._index["urls"].get(url)
        return self.entry(sha) if sha else None

    def entries(self) -> list[dict]:
        return [e for e in (self.entry(s) for s in list(self._index["images"])) if e]

    def similar(self, hash_hex: str, exclude: str, max_distance: int = 5) -> list[str]:
        return [sha for sha, item in self._index["images"].items()
                if sha != exclude and item.get("dhash")
                and hamming(item["dhash"], hash_hex) <= max_distance]

    def _save(self) -> None:
        write_json(self.index_file, self._index)

    # -- writes ----------------------------------------------------------
    def ingest(self, data: bytes, *, url: str | None = None, source_page: str | None = None,
               provider: str | None = None, origin: str | None = None,
               creator: str | None = None, license: str | None = None) -> dict:
        """Validate bytes and store them. Returns the cache entry."""
        limits = self.cfg["images"]
        sha = hashlib.sha256(data).hexdigest()
        video = media.sniff_video(data)
        extra = {}
        if video:
            facts, first = self._video_facts(data, sha, video)
            fmt, ext, width, height = video, media.VIDEO_FORMATS[video], facts["width"], facts["height"]
            frames, fingerprint = max(2, facts["frames"]), dhash(first)
            extra = {"video": True, "duration": facts["duration"], "fps": facts["fps"]}
        else:
            img = open_image(data, int(limits["max_pixels"]), int(limits["max_dimension"]))
            fmt, ext, width, height = img.format, FORMATS[img.format], img.width, img.height
            frames, fingerprint = getattr(img, "n_frames", 1), dhash(img)
        known = self._index["images"].get(sha, {})
        item = {
            "sha256": sha,
            "file": sha + ext,
            "format": fmt,
            "width": width,
            "height": height,
            "aspect_ratio": round(width / height, 4),
            "animated": frames > 1,
            "frames": frames,
            **extra,
            "bytes": len(data),
            "dhash": fingerprint,
            "retrieved": _today(),
            "url": url or known.get("url"),
            "source_page": source_page or known.get("source_page"),
            "provider": provider or known.get("provider"),
            "origin": origin or known.get("origin"),
            "creator": creator or known.get("creator"),
            "license": license or known.get("license") or "unknown",
        }
        target = self.root / item["file"]
        if not target.is_file():
            atomic_write_bytes(target, data)
        self._index["images"][sha] = item
        if url:
            self._index["urls"][url] = sha
        self._save()
        self.prune()
        out = dict(item, path=str(target))
        out["similar_to"] = self.similar(item["dhash"], sha)
        return out

    def _video_facts(self, data: bytes, sha: str, fmt: str):
        """Probe a video through ffmpeg. Returns (facts, first frame)."""
        limits = self.cfg["images"]
        target = self.root / (sha + media.VIDEO_FORMATS[fmt])
        existed = target.is_file()
        if not existed:
            atomic_write_bytes(target, data)
        try:
            facts = media.probe(self.cfg, target, fmt)
            side = int(limits["max_dimension"])
            if facts["width"] > side or facts["height"] > side:
                raise InvalidImage(f"video is {facts['width']}x{facts['height']}; the limit is "
                                   f"{side}px per side")
            if facts["duration"] <= 0:
                raise InvalidImage("video has no duration")
            first = media.decode(self.cfg, target, fmt, fps=1, max_dimension=256, max_frames=1,
                                 size=(facts["width"], facts["height"]))[0]
        except (media.MediaError, InvalidImage) as exc:
            if not existed:
                target.unlink(missing_ok=True)
            raise InvalidImage(f"{fmt} video: {exc}") from exc
        return facts, first

    def _expired(self, item: dict) -> bool:
        days = int(self.cfg["cache"]["expiry_days"])
        try:
            age = (dt.date.today() - dt.date.fromisoformat(item["retrieved"])).days
        except (KeyError, ValueError):
            return True
        return days > 0 and age > days

    def fetch(self, url: str, policy: Policy, *, refresh: bool = False, **meta) -> dict:
        """Return a cached copy of url, downloading only when needed."""
        cached = self.by_url(url)
        if cached and not refresh and (policy.offline or not self._expired(cached)):
            return dict(cached, cached=True, similar_to=[])
        if policy.offline:
            raise OfflineError(f"offline mode is on and {url} is absent from the cache")
        try:
            result = fetch(url, policy, accept="image/png,image/jpeg,image/webp,image/gif,video/mp4,video/webm")
        except FetchError:
            if cached and not refresh:  # an expired copy beats a failed refresh
                return dict(cached, cached=True, stale=True, similar_to=[])
            raise
        entry = self.ingest(result.body, url=url, **meta)
        entry["cached"] = False
        entry["final_url"] = result.final_url
        return entry

    def import_file(self, path: Path, **meta) -> dict:
        """Copy a local image into the cache; the original stays untouched."""
        path = Path(path).expanduser()
        if not path.is_file():
            raise InvalidImage(f"no such file: {path}")
        limit = int(float(self.cfg["network"]["max_download_mb"]) * 1024 * 1024) * 4
        if path.stat().st_size > limit:
            raise InvalidImage(f"{path} is larger than {limit} bytes")
        return self.ingest(path.read_bytes(), origin=str(path.resolve()),
                           provider=meta.pop("provider", "local"), **meta)

    def prune(self) -> list[str]:
        """Drop least recently stored files while the cache exceeds its size limit."""
        limit = float(self.cfg["cache"]["max_mb"]) * 1024 * 1024
        items = sorted(self._index["images"].values(), key=lambda i: i.get("retrieved", ""))
        total = sum(i.get("bytes", 0) for i in items)
        removed = []
        while total > limit and len(items) > 1:
            victim = items.pop(0)
            total -= victim.get("bytes", 0)
            (self.root / victim["file"]).unlink(missing_ok=True)
            self._index["images"].pop(victim["sha256"], None)
            removed.append(victim["sha256"])
        if removed:
            self._index["urls"] = {u: s for u, s in self._index["urls"].items()
                                   if s in self._index["images"]}
            self._save()
        return removed

    def clear(self) -> int:
        count = 0
        for item in list(self._index["images"].values()):
            (self.root / item["file"]).unlink(missing_ok=True)
            count += 1
        self._index = {"images": {}, "urls": {}}
        self._save()
        return count
