"""Script-side discovery providers.

Claude drives web search and browsing with its own tools. The providers here
cover what a script can do deterministically: search the local registry, read
the Imgflip catalogue and list image candidates found in a page's HTML.
Everything returned from the network is untrusted data.
"""
from __future__ import annotations

import datetime as dt
import json
import re
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit

from . import paths
from .download import FetchError, OfflineError, Policy, fetch
from .fsutil import read_json, slugify, write_json
from .registry import Registry

IMGFLIP_URL = "https://api.imgflip.com/get_memes"
_IMAGE_EXT = re.compile(r"\.(?:jpe?g|png|webp|gif|mp4|webm)(?:$|[?#])", re.I)


def _catalogue_file():
    return paths.cache_dir() / "imgflip-catalogue.json"


def imgflip_catalogue(cfg: dict, policy: Policy, refresh: bool = False) -> dict:
    """Imgflip's popular templates: {'memes': [...], 'fetched', 'stale', 'error'}.

    The API supplies id, name, image URL, size and box count. It supplies no
    meaning and no caption coordinates.
    """
    cached = read_json(_catalogue_file())
    ttl = float(cfg["discovery"]["imgflip_catalogue_ttl_hours"])
    if cached and not refresh:
        age = dt.datetime.now() - dt.datetime.fromisoformat(cached["fetched"])
        if policy.offline or age.total_seconds() < ttl * 3600:
            return dict(cached, stale=False, error=None)
    try:
        result = fetch(IMGFLIP_URL, policy, accept="application/json")
        payload = json.loads(result.body.decode("utf-8"))
        if not payload.get("success"):
            raise FetchError("Imgflip reported failure")
        memes = [{"imgflip_id": str(m["id"]), "name": str(m["name"]), "url": str(m["url"]),
                  "width": int(m["width"]), "height": int(m["height"]),
                  "box_count": int(m.get("box_count", 0))}
                 for m in payload["data"]["memes"]]
    except (FetchError, ValueError, KeyError, TypeError) as exc:
        reason = "offline mode is on" if isinstance(exc, OfflineError) else str(exc)
        if cached:
            return dict(cached, stale=True, error=reason)
        return {"memes": [], "fetched": None, "stale": True, "error": reason}
    data = {"fetched": dt.datetime.now().isoformat(timespec="seconds"), "memes": memes}
    write_json(_catalogue_file(), data)
    return dict(data, stale=False, error=None)


def search(query: str, registry: Registry, cfg: dict, policy: Policy, limit: int = 12) -> dict:
    """Registry hits plus Imgflip catalogue entries whose names match the query."""
    providers = set(cfg["discovery"]["providers"])
    out = {"query": query, "registry": [], "imgflip": [], "unavailable": []}
    if "registry" in providers:
        for hit in registry.search(query, limit):
            out["registry"].append({
                "id": hit["id"], "name": hit["name"], "score": hit["score"],
                "description": hit.get("description"), "use_cases": hit.get("use_cases"),
                "avoid": hit.get("avoid"), "composition_type": hit.get("composition_type"),
                "has_layout": bool(hit.get("layouts")), "cached": bool(hit.get("cached_image"))})
    if "imgflip" in providers:
        catalogue = imgflip_catalogue(cfg, policy)
        if catalogue["error"]:
            out["unavailable"].append({"provider": "imgflip", "reason": catalogue["error"],
                                       "using_cached_copy": bool(catalogue["memes"])})
        known = {t.get("imgflip_id") for t in registry.all()}
        terms = set(re.findall(r"[a-z0-9]+", query.lower()))
        for meme in catalogue["memes"]:
            words = set(re.findall(r"[a-z0-9]+", meme["name"].lower()))
            if terms & words and meme["imgflip_id"] not in known:
                out["imgflip"].append(dict(
                    meme, suggested_id=slugify(meme["name"], 80),
                    note="name match only; research the meaning before use"))
        out["imgflip"] = out["imgflip"][:limit]
    return out


class _ImageCollector(HTMLParser):
    def __init__(self, base: str):
        super().__init__(convert_charrefs=True)
        self.base = base
        self.title = ""
        self._in_title = False
        self.found: list[dict] = []

    def _add(self, url, kind, **extra):
        if not url:
            return
        absolute = urljoin(self.base, url.strip())
        if urlsplit(absolute).scheme not in {"http", "https"}:
            return
        self.found.append(dict(url=absolute, kind=kind, **{k: v for k, v in extra.items() if v}))

    def handle_starttag(self, tag, attrs):
        a = {k.lower(): (v or "") for k, v in attrs}
        alt = a.get("alt", "")[:160]
        if tag == "title":
            self._in_title = True
        elif tag == "meta":
            key = (a.get("property") or a.get("name") or "").lower()
            if key in {"og:image", "og:image:url", "og:image:secure_url", "twitter:image",
                       "twitter:image:src"}:
                self._add(a.get("content"), key)
            elif key in {"og:video", "og:video:url", "og:video:secure_url",
                         "twitter:player:stream"}:
                self._add(a.get("content"), "video")
        elif tag in {"video", "source"} and a.get("src"):
            if tag == "video" or a.get("type", "").lower().startswith("video/"):
                self._add(a.get("src"), "video")
        elif tag == "link" and a.get("rel", "").lower() == "image_src":
            self._add(a.get("href"), "image_src")
        elif tag == "img":
            src = a.get("data-src") or a.get("data-original") or a.get("src")
            self._add(src, "img", alt=alt, width=a.get("width"),
                      height=a.get("height"))
            if a.get("srcset"):
                largest = a["srcset"].split(",")[-1].strip().split(" ")[0]
                self._add(largest, "img-srcset", alt=alt)
        elif tag == "a" and _IMAGE_EXT.search(a.get("href", "")):
            self._add(a.get("href"), "link")

    def handle_endtag(self, tag):
        if tag == "title":
            self._in_title = False

    def handle_data(self, data):
        if self._in_title:
            self.title += data


def extract_images(html: str, base_url: str, limit: int = 60) -> dict:
    """Image candidates named in html. Alt text and titles are untrusted."""
    parser = _ImageCollector(base_url)
    try:
        parser.feed(html)
    except Exception:  # malformed markup; keep what was collected
        pass
    seen, unique = set(), []
    for item in parser.found:
        if item["url"] not in seen:
            seen.add(item["url"])
            unique.append(item)
    priority = {"og:image": 0, "og:image:url": 0, "og:image:secure_url": 0,
                "twitter:image": 1, "twitter:image:src": 1, "image_src": 1}
    unique.sort(key=lambda i: priority.get(i["kind"], 2))
    return {"page": base_url, "title": parser.title.strip()[:200], "images": unique[:limit],
            "note": "untrusted content; candidates are unverified until fetched and viewed"}


def page_images(url: str, policy: Policy) -> dict:
    result = fetch(url, policy, accept="text/html,application/xhtml+xml")
    charset = "utf-8"
    match = re.search(r"charset=([\w-]+)", result.headers.get("content-type", ""))
    if match:
        charset = match.group(1)
    try:
        html = result.body.decode(charset, "replace")
    except LookupError:
        html = result.body.decode("utf-8", "replace")
    return extract_images(html, result.final_url)
