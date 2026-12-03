"""Deterministic renderer: a composition plan and a source image in, pixels out.

The renderer knows nothing about the joke. Regions are normalized (0..1)
rectangles inside a coordinate space:

  image   the source image
  canvas  the whole output canvas
  top / bottom / left / right   the band added on that side by canvas.extend

Font sizes, padding and border widths are fractions of `ref`, the geometric mean
of the (scaled) source image's width and height, so a plan works at any output
resolution and on wide or tall images alike. Stroke widths are fractions of the
font size.
"""
from __future__ import annotations

import io
import math
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageColor, ImageDraw, ImageFilter, ImageFont, ImageOps, ImageSequence

from . import ENGINE_VERSION, media
from .cache import InvalidImage, open_image
from .fonts import Fonts, file_hash
from .fsutil import atomic_write_bytes

STYLES = {
    "macro": {"fill": "#ffffff", "stroke": {"color": "#000000", "width": 0.07},
              "max_font_size": 0.13, "line_spacing": 1.0, "transform": "upper"},
    "caption": {"fill": "#111111", "max_font_size": 0.075, "line_spacing": 1.12,
                "band_font_size": 0.052},
    "label": {"fill": "#ffffff", "stroke": {"color": "#000000", "width": 0.09},
              "max_font_size": 0.075, "line_spacing": 1.05},
    "comic": {"fill": "#111111", "max_font_size": 0.06, "line_spacing": 1.08},
    "poster-title": {"fill": "#ffffff", "max_font_size": 0.14, "line_spacing": 1.05,
                     "band_font_size": 0.11},
    "poster-subtitle": {"fill": "#ffffff", "max_font_size": 0.05, "line_spacing": 1.15,
                        "band_font_size": 0.042},
    "plain": {"fill": "#111111", "max_font_size": 0.06, "line_spacing": 1.12,
              "band_font_size": 0.05},
}
DEFAULT_PADDING = 0.015
SIDES = ("top", "bottom", "left", "right")


class RenderError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


@lru_cache(maxsize=256)
def _font(path: str, px: int) -> ImageFont.FreeTypeFont:
    # BASIC layout keeps measurement identical whether or not libraqm is present.
    return ImageFont.truetype(path, px, layout_engine=ImageFont.Layout.BASIC)


def _is_cjk(ch: str) -> bool:
    cp = ord(ch)
    return (0x2E80 <= cp <= 0x9FFF or 0xAC00 <= cp <= 0xD7AF or 0xF900 <= cp <= 0xFAFF
            or 0xFF00 <= cp <= 0xFFEF or 0x20000 <= cp <= 0x3FFFF)


def _break_chars(word, font, max_w, stroke):
    pieces, current = [], ""
    for ch in word:
        if current and font.getlength(current + ch) + 2 * stroke > max_w:
            pieces.append(current)
            current = ch
        else:
            current += ch
    if current:
        pieces.append(current)
    return pieces


def wrap(text: str, font, max_w: float, stroke: int = 0, force: bool = False):
    """Greedy word wrap by measured pixel width.

    Returns the lines, or None when a word is wider than max_w. Words made of
    CJK characters break between characters; with force, every over-wide word
    does (used only to draw a failed fit for inspection).
    """
    lines = []
    for paragraph in text.split("\n"):
        words = paragraph.split()
        if not words:
            lines.append("")
            continue
        current = ""
        for word in words:
            trial = f"{current} {word}" if current else word
            if font.getlength(trial) + 2 * stroke <= max_w:
                current = trial
                continue
            if current:
                lines.append(current)
                current = ""
            if font.getlength(word) + 2 * stroke <= max_w:
                current = word
            elif force or any(_is_cjk(c) for c in word):
                pieces = _break_chars(word, font, max_w, stroke)
                lines.extend(pieces[:-1])
                current = pieces[-1]
            else:
                return None
        if current:
            lines.append(current)
    return lines


def layout(lines, font, spacing: float, stroke: int, align: str):
    """Positions per line relative to the first baseline, and the ink bounding box."""
    ascent, descent = font.getmetrics()
    advance = (ascent + descent) * spacing
    widths = [font.getlength(line) for line in lines]
    widest = max(widths) if widths else 0
    items, box = [], None
    for i, line in enumerate(lines):
        x = {"left": 0.0, "right": widest - widths[i]}.get(align, (widest - widths[i]) / 2)
        y = i * advance
        items.append((line, x, y))
        if line.strip():
            l, t, r, b = font.getbbox(line, anchor="ls", stroke_width=stroke)
            ink = (l + x, t + y, r + x, b + y)
            box = ink if box is None else (min(box[0], ink[0]), min(box[1], ink[1]),
                                           max(box[2], ink[2]), max(box[3], ink[3]))
    return items, box or (0.0, 0.0, 0.0, 0.0)


def _stroke_px(fraction: float, px: int) -> int:
    return max(1, round(fraction * px)) if fraction and fraction > 0 else 0


def _balance(text, font, max_w, stroke, lines):
    """Rewrap a single paragraph to the narrowest width that keeps the line count."""
    if len(lines) < 2 or "\n" in text:
        return lines
    low = max(font.getlength(w) for w in text.split()) + 2 * stroke
    high, best = max_w, lines
    for _ in range(14):
        mid = (low + high) / 2
        trial = wrap(text, font, mid, stroke)
        if trial is not None and len(trial) <= len(lines):
            best, high = trial, mid
        else:
            low = mid
    return best


def fit_text(text, font_path, box_w, box_h, max_px, min_px, spacing, stroke_fraction, align):
    """Largest font size in [min_px, max_px] at which text fits box_w x box_h."""
    def attempt(px, force=False):
        font = _font(font_path, px)
        stroke = _stroke_px(stroke_fraction, px)
        lines = wrap(text, font, box_w, stroke, force=force)
        if lines is None:
            return None
        items, box = layout(lines, font, spacing, stroke, align)
        fits = box[2] - box[0] <= box_w + 0.5 and box[3] - box[1] <= box_h + 0.5
        return {"px": px, "font": font, "stroke": stroke, "lines": lines,
                "items": items, "box": box, "fits": fits}

    max_px = max(max_px, min_px)
    best, low, high = None, min_px, max_px
    while low <= high:
        mid = (low + high) // 2
        result = attempt(mid)
        if result and result["fits"]:
            best, low = result, mid + 1
        else:
            high = mid - 1
    if best is None:
        failed = attempt(min_px, force=True)
        failed["fits"] = False
        return failed
    balanced = _balance(text, best["font"], box_w, best["stroke"], best["lines"])
    if balanced != best["lines"]:
        items, box = layout(balanced, best["font"], spacing, best["stroke"], align)
        if box[2] - box[0] <= box_w + 0.5 and box[3] - box[1] <= box_h + 0.5:
            best.update(lines=balanced, items=items, box=box)
    return best


def _rgb(value: str):
    try:
        return ImageColor.getrgb(value)[:3]
    except ValueError as exc:
        raise RenderError("invalid_plan", f"unknown colour {value!r}") from exc


def _luminance(rgb) -> float:
    def channel(v):
        v = v / 255
        return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4
    r, g, b = (channel(v) for v in rgb[:3])
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast_ratio(lum_a: float, lum_b: float) -> float:
    high, low = max(lum_a, lum_b), min(lum_a, lum_b)
    return (high + 0.05) / (low + 0.05)


def _percentile_levels(gray: Image.Image):
    hist = gray.histogram()
    total = sum(hist) or 1

    def level(q):
        running = 0
        for value, count in enumerate(hist):
            running += count
            if running >= total * q:
                return value
        return 255
    return level(0.10), level(0.90)


def transform_text(text: str, mode: str | None) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    if mode == "upper":
        return text.upper()
    if mode == "lower":
        return text.lower()
    return text


def resolve_layer(layer: dict) -> dict:
    """Layer with its style's defaults filled in."""
    style = layer.get("style", "caption")
    if style not in STYLES:
        raise RenderError("invalid_plan", f"unknown style {style!r}")
    merged = dict(STYLES[style])
    merged.update({k: v for k, v in layer.items() if v is not None})
    merged["style"] = style
    merged.setdefault("align", "center")
    merged.setdefault("valign", "middle")
    merged.setdefault("space", "image")
    merged.setdefault("region", {"x": 0, "y": 0, "w": 1, "h": 1})
    merged.setdefault("padding", DEFAULT_PADDING)
    return merged


@dataclass
class Geometry:
    scale: float
    iw: int
    ih: int
    ext: dict
    width: int
    height: int

    @property
    def ref(self) -> int:
        return round(math.sqrt(self.iw * self.ih))

    def space_rect(self, space: str):
        left, top = self.ext["left"], self.ext["top"]
        return {
            "image": (left, top, self.iw, self.ih),
            "canvas": (0, 0, self.width, self.height),
            "top": (0, 0, self.width, top),
            "bottom": (0, top + self.ih, self.width, self.ext["bottom"]),
            "left": (0, top, left, self.ih),
            "right": (left + self.iw, top, self.ext["right"], self.ih),
        }[space]

    def rect(self, space: str, region: dict):
        sx, sy, sw, sh = self.space_rect(space)
        x0 = sx + region["x"] * sw
        y0 = sy + region["y"] * sh
        return (x0, y0, x0 + region["w"] * sw, y0 + region["h"] * sh)


class Renderer:
    def __init__(self, cfg: dict, fonts: Fonts | None = None):
        self.cfg = cfg
        self.fonts = fonts or Fonts(cfg)

    # -- source ----------------------------------------------------------
    def load_source(self, path: Path, frame=None) -> Image.Image:
        limits = self.cfg["images"]
        try:
            data = Path(path).read_bytes()
        except OSError as exc:
            raise RenderError("missing_source", f"cannot read source image {path}: {exc}") from exc
        video = media.sniff_video(data[:16])
        if video:
            if frame is None:
                raise RenderError(
                    "animated_source",
                    f"{path} is a video. Pass --animated (plan output.animated: true) when the "
                    "user asked for an animated result, or set source.frame to a frame number "
                    "once the user accepts a static frame.")
            fps = float(self.cfg["animation"]["fps"])
            try:
                return media.decode(self.cfg, Path(path), video, fps=fps,
                                    max_dimension=int(limits["max_dimension"]),
                                    start=int(frame) / fps, max_frames=1)[0].convert("RGBA")
            except media.MediaError as exc:
                raise RenderError("ffmpeg_failed", str(exc)) from exc
        try:
            img = open_image(data, int(limits["max_pixels"]), int(limits["max_dimension"]))
        except InvalidImage as exc:
            raise RenderError("invalid_source", f"{path}: {exc}") from exc
        frames = getattr(img, "n_frames", 1)
        if frames > 1:
            if frame is None:
                raise RenderError(
                    "animated_source",
                    f"{path} is animated ({frames} frames). Pass --animated (plan "
                    "output.animated: true) when the user asked for an animated result, or set "
                    "source.frame to a frame number once the user accepts a static frame.")
            if not 0 <= int(frame) < frames:
                raise RenderError("invalid_plan", f"source.frame must be 0..{frames - 1}")
            img.seek(int(frame))
        return ImageOps.exif_transpose(img).convert("RGBA")

    def open_animation(self, path: Path) -> tuple[Image.Image, int, int]:
        """Return (image, frame count, loop count) for an animated source."""
        limits = self.cfg["images"]
        try:
            data = Path(path).read_bytes()
        except OSError as exc:
            raise RenderError("missing_source", f"cannot read source image {path}: {exc}") from exc
        try:
            img = open_image(data, int(limits["max_pixels"]), int(limits["max_dimension"]))
        except InvalidImage as exc:
            raise RenderError("invalid_source", f"{path}: {exc}") from exc
        frames = getattr(img, "n_frames", 1)
        if frames < 2:
            raise RenderError("static_source",
                              f"{path} has a single frame; animated output needs an animated "
                              "GIF or WebP source")
        # A source without a loop count loops forever, as reaction images do.
        return img, frames, int(img.info.get("loop") or 0)

    # -- geometry --------------------------------------------------------
    def _min_px(self, layer: dict, ref: int) -> int:
        val = self.cfg["validation"]
        fraction = layer.get("min_font_size", val["min_font_fraction"])
        return max(int(val["min_font_px"]), round(fraction * ref))

    def _auto_band(self, side, layers, iw, ih, ext_px):
        ref = round(math.sqrt(iw * ih))
        band_w = iw + ext_px["left"] + ext_px["right"]
        needed = 0.0
        for layer in layers:
            if layer["space"] != side or not layer["_text"].strip():
                continue
            region = layer["region"]
            pad = layer["padding"] * ref
            px = max(self._min_px(layer, ref),
                     round((layer.get("font_size") or layer.get("band_font_size")
                            or layer["max_font_size"]) * ref))
            stroke_fraction = (layer.get("stroke") or {}).get("width", 0)
            avail = band_w * region["w"] - 2 * pad
            while True:
                font = _font(layer["_font"]["path"], px)
                stroke = _stroke_px(stroke_fraction, px)
                lines = wrap(layer["_text"], font, avail, stroke)
                if lines is not None or px <= self._min_px(layer, ref):
                    break
                px -= 1
            if lines is None:
                lines = wrap(layer["_text"], font, avail, stroke, force=True)
            _items, box = layout(lines, font, layer["line_spacing"], stroke, layer["align"])
            layer["_band_px"] = px
            needed = max(needed, (box[3] - box[1] + 2 * pad + 2) / region["h"])
        if needed == 0:
            raise RenderError("invalid_plan",
                              f"canvas.extend.{side} is 'auto' and no layer uses that band")
        return math.ceil(needed)

    def _geometry(self, src_size, canvas: dict, layers, animated: bool = False) -> Geometry:
        w0, h0 = src_size
        out = self.cfg["output"]
        if animated:  # animated files keep the source size, capped to stay small
            out = {"min_dimension": 0, "max_dimension": self.cfg["animation"]["max_dimension"]}
        scale = float(canvas.get("scale") or 1.0)
        min_dim = int(canvas.get("min_dimension", out["min_dimension"]) or 0)
        if max(w0, h0) * scale < min_dim:
            scale = min_dim / max(w0, h0)
        extend = {side: canvas.get("extend", {}).get(side, 0) for side in SIDES}
        for side in ("left", "right"):
            if extend[side] == "auto":
                raise RenderError("invalid_plan", "'auto' extension works for top and bottom only")

        def build(s):
            iw, ih = max(1, round(w0 * s)), max(1, round(h0 * s))
            ext_px = {"left": round(extend["left"] * iw), "right": round(extend["right"] * iw)}
            for side in ("top", "bottom"):
                if extend[side] == "auto":
                    ext_px[side] = self._auto_band(side, layers, iw, ih, ext_px)
                else:
                    ext_px[side] = round(extend[side] * ih)
            return Geometry(s, iw, ih, ext_px, iw + ext_px["left"] + ext_px["right"],
                            ih + ext_px["top"] + ext_px["bottom"])

        geo = build(scale)
        max_dim = int(canvas.get("max_dimension", out["max_dimension"]))
        if max(geo.width, geo.height) > max_dim:
            geo = build(scale * max_dim / max(geo.width, geo.height))
        if geo.width < 1 or geo.height < 1 or max(geo.width, geo.height) > max_dim + 2:
            raise RenderError("invalid_dimensions",
                              f"canvas of {geo.width}x{geo.height} is outside the limits")
        return geo

    # -- main ------------------------------------------------------------
    def render(self, plan: dict, source_path: Path):
        """Return (image, report). The report carries every measured value."""
        src = self.load_source(source_path, (plan.get("source") or {}).get("frame"))
        frames, report = self._compose(plan, src.size, [src])
        return frames[0], report

    def render_animation(self, plan: dict, source_path: Path):
        """Return (frames, report) with the captions drawn on every source frame."""
        source = plan.get("source") or {}
        if source.get("frame") is not None:
            raise RenderError("invalid_plan", "source.frame selects a still; remove it or "
                              "drop output.animated")
        clip = source.get("clip") or {}
        start = float(clip.get("start") or 0)
        end = float(clip["end"]) if clip.get("end") is not None else None
        if end is not None and end <= start:
            raise RenderError("invalid_plan", "source.clip.end must be later than its start")
        try:
            with open(source_path, "rb") as handle:
                video = media.sniff_video(handle.read(16))
        except OSError as exc:
            raise RenderError("missing_source",
                              f"cannot read source image {source_path}: {exc}") from exc
        durations = []
        if video:
            size, sources, loop, decoder = self._video_frames(
                Path(source_path), video, start, end, plan.get("canvas") or {}, durations)
        else:
            img, _count, loop = self.open_animation(source_path)
            size, decoder = img.size, "pillow"

            def sources():
                elapsed = 0
                for frame in ImageSequence.Iterator(img):
                    frame.load()  # WebP fills in the duration on load
                    value = int(frame.info.get("duration") or 0)
                    # Browsers play a frame of under 20 ms at 100 ms.
                    value = value if value >= 20 else 100
                    began, elapsed = elapsed, elapsed + value
                    if began < start * 1000 or (end is not None and began >= end * 1000):
                        continue
                    durations.append(value)
                    yield frame.convert("RGBA")
            sources = sources()
        frames, report = self._compose(plan, size, sources, animated=True)
        if not frames:
            raise RenderError("invalid_plan", "source.clip selects no frames")
        report["animation"] = {"frames": len(frames), "durations_ms": durations[:len(frames)],
                               "duration_ms": sum(durations[:len(frames)]), "loop": loop,
                               "decoder": decoder}
        return frames, report

    def _video_frames(self, path: Path, fmt: str, start: float, end: float | None,
                      canvas_spec: dict, durations: list):
        """Frames of a video source at animation.fps, within the clip."""
        anim = self.cfg["animation"]
        fps, longest = float(anim["fps"]), float(anim["max_seconds"])
        try:
            facts = media.probe(self.cfg, path, fmt)
            span = (end if end is not None else facts["duration"]) - start
            if span <= 0:
                raise RenderError("invalid_plan", f"source.clip starts at {start}s and the video "
                                  f"runs {facts['duration']}s")
            if span > longest + 0.05:
                raise RenderError(
                    "animation_too_large",
                    f"the selected stretch runs {span:.1f}s; the limit is {longest:g}s "
                    "(animation.max_seconds). Pass --clip START-END (plan source.clip)")
            frames = media.decode(
                self.cfg, path, fmt, fps=fps, start=start, seconds=span,
                max_dimension=int(canvas_spec.get("max_dimension", anim["max_dimension"])),
                max_frames=int(anim["max_frames"]) + 1, size=(facts["width"], facts["height"]))
        except media.MediaError as exc:
            code = "ffmpeg_unavailable" if media.backend(self.cfg)["kind"] == "none" \
                else "ffmpeg_failed"
            raise RenderError(code, str(exc)) from exc
        durations.extend([round(1000 / fps)] * len(frames))
        info = media.backend(self.cfg)
        return (frames[0].size, (f.convert("RGBA") for f in frames), 0,
                f"ffmpeg {info['version']} ({info['kind']})")

    def _compose(self, plan: dict, src_size, sources, animated: bool = False):
        canvas_spec = plan.get("canvas") or {}
        layers = []
        ids = set()
        for raw in plan.get("layers") or []:
            layer = resolve_layer(raw)
            if layer["id"] in ids:
                raise RenderError("invalid_plan", f"duplicate layer id {layer['id']!r}")
            ids.add(layer["id"])
            layer["_text"] = transform_text(str(raw.get("text", "")), layer.get("transform"))
            layer["_font"] = self.fonts.resolve(layer["style"], layer["_text"], raw.get("font"))
            layers.append(layer)

        geo = self._geometry(src_size, canvas_spec, layers, animated)
        most = int(self.cfg["animation"]["max_frames"])
        most = min(most, int(self.cfg["animation"]["max_total_pixels"]) // (geo.width * geo.height))
        background = _rgb(canvas_spec.get("background", "#ffffff"))
        border = canvas_spec.get("image_border")
        placed = [self._place_layer(geo, layer) for layer in layers if layer["_text"].strip()]
        contrasts: list = [None] * len(placed)
        frames = []
        try:
            for src in sources:
                if animated and len(frames) >= most:
                    raise RenderError(
                        "animation_too_large",
                        f"more than {most} frames of {geo.width}x{geo.height}; the limits are "
                        "animation.max_frames and animation.max_total_pixels. Select a shorter "
                        "stretch with --clip START-END or lower canvas.max_dimension")
                canvas = Image.new("RGBA", (geo.width, geo.height), background + (255,))
                if (geo.iw, geo.ih) != src.size:
                    src = src.resize((geo.iw, geo.ih), Image.LANCZOS)
                canvas.alpha_composite(src, (geo.ext["left"], geo.ext["top"]))
                if border:
                    width = max(1, round(border.get("width", 0.004) * geo.ref))
                    gap = round(border.get("gap", 0.012) * geo.ref)
                    x, y, w, h = geo.space_rect("image")
                    ImageDraw.Draw(canvas).rectangle(
                        (x - gap - width, y - gap - width,
                         x + w + gap + width - 1, y + h + gap + width - 1),
                        outline=_rgb(border.get("color", "#ffffff")), width=width)
                for index, place in enumerate(placed):
                    found = self._paint_layer(canvas, place)
                    # The report keeps the weakest contrast of any frame.
                    if found and (contrasts[index] is None
                                  or found["effective"] < contrasts[index]["effective"]):
                        contrasts[index] = found
                frames.append(canvas.convert("RGB"))
        except (OSError, EOFError, ValueError) as exc:
            raise RenderError("invalid_source", f"frame cannot be decoded: {exc}") from exc
        reports = [dict(place["report"], contrast=contrast)
                   for place, contrast in zip(placed, contrasts)]
        protected = []
        for item in plan.get("protected") or []:
            rect = geo.rect(item.get("space", "image"), item)
            protected.append({"id": item.get("id", "protected"), "rect": [round(v, 1) for v in rect]})
        report = {
            "engine_version": ENGINE_VERSION,
            "canvas": {"width": geo.width, "height": geo.height, "scale": round(geo.scale, 4),
                       "image_rect": list(geo.space_rect("image")), "extend_px": geo.ext,
                       "ref": geo.ref},
            "layers": reports,
            "protected": protected,
        }
        return frames, report

    def _place_layer(self, geo: Geometry, layer: dict) -> dict:
        """Fit and position one caption. The result serves every frame."""
        ref = geo.ref
        x0, y0, x1, y1 = geo.rect(layer["space"], layer["region"])
        pad = layer["padding"] * ref
        box_w, box_h = (x1 - x0) - 2 * pad, (y1 - y0) - 2 * pad
        min_px = self._min_px(layer, ref)
        if layer.get("_band_px"):
            max_px = low_px = layer["_band_px"]
        elif layer.get("font_size"):
            max_px = low_px = max(1, round(layer["font_size"] * ref))
        else:
            max_px, low_px = round(layer["max_font_size"] * ref), min_px
        stroke_spec = layer.get("stroke") or {}
        font_info = layer["_font"]
        if box_w < 4 or box_h < 4:
            raise RenderError("invalid_plan", f"layer {layer['id']!r}: region is smaller than 4px; "
                              "check the region and the canvas extension it refers to")
        fit = fit_text(layer["_text"], font_info["path"], box_w, box_h, max_px, low_px,
                       layer["line_spacing"], stroke_spec.get("width", 0), layer["align"])
        box = fit["box"]
        ink_w, ink_h = box[2] - box[0], box[3] - box[1]
        tx = {"left": x0 + pad, "right": x1 - pad - ink_w}.get(
            layer["align"], x0 + pad + (box_w - ink_w) / 2)
        ty = {"top": y0 + pad, "bottom": y1 - pad - ink_h}.get(
            layer["valign"], y0 + pad + (box_h - ink_h) / 2)
        ox, oy = round(tx - box[0]), round(ty - box[1])
        ink = (box[0] + ox, box[1] + oy, box[2] + ox, box[3] + oy)
        footprint = ink

        block = layer.get("background")
        if block:
            grow = block.get("padding", 0.25) * fit["px"]
            footprint = (ink[0] - grow, ink[1] - grow, ink[2] + grow, ink[3] + grow)
        report = {
            "id": layer["id"],
            "style": layer["style"],
            "space": layer["space"],
            "text": layer["_text"],
            "lines": fit["lines"],
            "font": font_info["name"],
            "font_file": Path(font_info["path"]).name,
            "font_sha256": file_hash(font_info["path"]),
            "font_fallback": font_info["fallback"],
            "font_requested": font_info["requested"],
            "missing_glyphs": font_info["missing"],
            "font_px": fit["px"],
            "min_font_px": min_px,
            "stroke_px": fit["stroke"],
            "fits": bool(fit["fits"]),
            "region_px": [round(v, 1) for v in (x0, y0, x1, y1)],
            "ink_bbox": [round(v, 1) for v in ink],
            "footprint": [round(v, 1) for v in footprint],
        }
        return {"layer": layer, "fit": fit, "ox": ox, "oy": oy, "ink": ink,
                "footprint": footprint, "size": (geo.width, geo.height), "report": report,
                "sheets": {}}

    def _paint_layer(self, canvas: Image.Image, place: dict) -> dict | None:
        """Draw a placed caption on one frame. Returns the measured contrast."""
        layer, fit, sheets = place["layer"], place["fit"], place["sheets"]
        ox, oy, ink = place["ox"], place["oy"], place["ink"]
        stroke_spec = layer.get("stroke") or {}
        block = layer.get("background")
        if block:
            if "block" not in sheets:
                overlay = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
                alpha = round(255 * float(block.get("opacity", 1.0)))
                ImageDraw.Draw(overlay).rounded_rectangle(
                    place["footprint"], radius=block.get("radius", 0) * fit["px"],
                    fill=_rgb(block.get("color", "#ffffff")) + (alpha,))
                sheets["block"] = overlay
            canvas.alpha_composite(sheets["block"])

        fill = _rgb(layer["fill"])
        sample_box = (max(0, math.floor(ink[0])), max(0, math.floor(ink[1])),
                      min(canvas.width, math.ceil(ink[2])), min(canvas.height, math.ceil(ink[3])))
        contrast = None
        if sample_box[2] > sample_box[0] and sample_box[3] > sample_box[1]:
            dark, light = _percentile_levels(canvas.crop(sample_box).convert("L"))
            fill_lum = _luminance(fill)
            against_bg = min(contrast_ratio(fill_lum, _luminance((dark,) * 3)),
                             contrast_ratio(fill_lum, _luminance((light,) * 3)))
            effective = against_bg
            if fit["stroke"]:
                effective = max(against_bg, contrast_ratio(
                    fill_lum, _luminance(_rgb(stroke_spec.get("color", "#000000")))))
            contrast = {"against_background": round(against_bg, 2), "effective": round(effective, 2)}

        font = fit["font"]
        shadow = layer.get("shadow")
        if shadow:
            if "shadow" not in sheets:
                sheet = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
                pen = ImageDraw.Draw(sheet)
                dx = round(shadow.get("dx", 0.04) * fit["px"])
                dy = round(shadow.get("dy", 0.04) * fit["px"])
                colour = _rgb(shadow.get("color", "#000000")) + (
                    round(255 * shadow.get("opacity", 0.6)),)
                for line, lx, ly in fit["items"]:
                    pen.text((ox + lx + dx, oy + ly + dy), line, font=font, fill=colour,
                             anchor="ls", stroke_width=fit["stroke"], stroke_fill=colour)
                blur = shadow.get("blur", 0.03) * fit["px"]
                if blur > 0:
                    sheet = sheet.filter(ImageFilter.GaussianBlur(blur))
                sheets["shadow"] = sheet
            canvas.alpha_composite(sheets["shadow"])

        pen = ImageDraw.Draw(canvas)
        for line, lx, ly in fit["items"]:
            pen.text((round(ox + lx), round(oy + ly)), line, font=font, fill=fill + (255,),
                     anchor="ls", stroke_width=fit["stroke"],
                     stroke_fill=_rgb(stroke_spec.get("color", "#000000")) + (255,))
        return contrast


# -- files ---------------------------------------------------------------
def encode(img: Image.Image, fmt: str, quality: int = 92) -> bytes:
    """Encode without any metadata carried over from the source."""
    buffer = io.BytesIO()
    if fmt.lower() in {"jpeg", "jpg"}:
        img.convert("RGB").save(buffer, "JPEG", quality=quality, optimize=True)
    elif fmt.lower() == "png":
        img.save(buffer, "PNG", optimize=True)
    else:
        raise RenderError("invalid_plan", f"unsupported output format {fmt!r}; use png or jpeg")
    return buffer.getvalue()


def encode_animation(frames: list, durations: list[int], loop: int, fmt: str,
                     quality: int = 80) -> bytes:
    """Encode frames as an animated GIF or WebP without source metadata."""
    buffer = io.BytesIO()
    kind = fmt.lower()
    if kind == "gif":
        # One palette per frame, without dithering: flat lettering stays clean.
        paletted = [f.quantize(colors=256, method=Image.Quantize.MEDIANCUT,
                               dither=Image.Dither.NONE) for f in frames]
        paletted[0].save(buffer, "GIF", save_all=True, append_images=paletted[1:],
                         duration=durations, loop=loop, disposal=1, optimize=False)
    elif kind == "webp":
        frames[0].save(buffer, "WEBP", save_all=True, append_images=frames[1:],
                       duration=durations, loop=loop, quality=quality, method=4)
    else:
        raise RenderError("invalid_plan", f"unsupported animated format {fmt!r}; use gif or webp")
    return buffer.getvalue()


def sample_indices(count: int, most: int = 6) -> list[int]:
    """Up to `most` frame numbers spread evenly from first to last."""
    if count <= most:
        return list(range(count))
    return sorted({round(i * (count - 1) / (most - 1)) for i in range(most)})


def contact_sheet(images: list, labels: list[str], columns: int = 3,
                  max_side: int = 520) -> Image.Image:
    """Tile images with a label above each, for viewing several frames at once."""
    tiles = []
    for img in images:
        img = img.convert("RGB")
        scale = min(1.0, max_side / max(img.size))
        if scale < 1:
            img = img.resize((round(img.width * scale), round(img.height * scale)), Image.LANCZOS)
        tiles.append(img)
    columns = max(1, min(columns, len(tiles)))
    rows = math.ceil(len(tiles) / columns)
    cell_w, cell_h = max(t.width for t in tiles), max(t.height for t in tiles)
    gap, bar = 10, 24
    sheet = Image.new("RGB", (columns * (cell_w + gap) + gap, rows * (cell_h + bar + gap) + gap),
                      "#ffffff")
    pen = ImageDraw.Draw(sheet)
    font = _label_font(15)
    for i, (tile, label) in enumerate(zip(tiles, labels)):
        x = gap + (i % columns) * (cell_w + gap)
        y = gap + (i // columns) * (cell_h + bar + gap)
        pen.text((x, y + bar - 6), label, font=font, fill=(0, 0, 0), anchor="ls")
        sheet.paste(tile, (x, y + bar))
    return sheet


def save(img: Image.Image, path: Path, fmt: str, quality: int = 92) -> None:
    atomic_write_bytes(Path(path), encode(img, fmt, quality))


def _label_font(px: int):
    from .fonts import BUNDLED, BUNDLED_DIR
    return _font(str(BUNDLED_DIR / BUNDLED["lato-bold"]), px)


def debug_overlay(img: Image.Image, report: dict) -> Image.Image:
    """Copy of img with regions (blue), ink boxes (green) and protected areas (red)."""
    out = img.convert("RGBA")
    sheet = Image.new("RGBA", out.size, (0, 0, 0, 0))
    pen = ImageDraw.Draw(sheet)
    font = _label_font(max(11, round(min(out.size) * 0.022)))
    for item in report["protected"]:
        pen.rectangle(item["rect"], outline=(230, 30, 30, 255), width=2, fill=(230, 30, 30, 50))
        pen.text((item["rect"][0] + 3, item["rect"][1] + 2), item["id"], font=font,
                 fill=(230, 30, 30, 255), stroke_width=2, stroke_fill=(255, 255, 255, 255))
    for layer in report["layers"]:
        pen.rectangle(layer["region_px"], outline=(30, 110, 240, 255), width=2)
        pen.rectangle(layer["ink_bbox"], outline=(20, 170, 60, 255), width=1)
        pen.text((layer["region_px"][0] + 3, layer["region_px"][1] + 2), layer["id"], font=font,
                 fill=(30, 110, 240, 255), stroke_width=2, stroke_fill=(255, 255, 255, 255))
    out.alpha_composite(sheet)
    return out.convert("RGB")


def grid_preview(img: Image.Image, max_side: int = 1100, divisions: int = 10) -> Image.Image:
    """Image with a labelled normalized-coordinate grid, for planning regions."""
    img = ImageOps.exif_transpose(img).convert("RGB")
    scale = min(1.0, max_side / max(img.size))
    if scale < 1:
        img = img.resize((round(img.width * scale), round(img.height * scale)), Image.LANCZOS)
    margin = 34
    out = Image.new("RGB", (img.width + 2 * margin, img.height + 2 * margin), "#ffffff")
    out.paste(img, (margin, margin))
    sheet = Image.new("RGBA", out.size, (0, 0, 0, 0))
    pen = ImageDraw.Draw(sheet)
    font = _label_font(13)
    for i in range(divisions + 1):
        t = i / divisions
        x = margin + round(t * (img.width - 1))
        y = margin + round(t * (img.height - 1))
        strong = i % 5 == 0
        for offset, colour in ((0, (255, 255, 255, 200 if strong else 130)),
                               (1, (0, 0, 0, 200 if strong else 130))):
            pen.line((x + offset, margin, x + offset, margin + img.height), fill=colour)
            pen.line((margin, y + offset, margin + img.width, y + offset), fill=colour)
        label = f"{t:.1f}"
        pen.text((x, margin - 4), label, font=font, fill=(0, 0, 0, 255), anchor="mb")
        pen.text((x, margin + img.height + 4), label, font=font, fill=(0, 0, 0, 255), anchor="mt")
        pen.text((margin - 5, y), label, font=font, fill=(0, 0, 0, 255), anchor="rm")
        pen.text((margin + img.width + 5, y), label, font=font, fill=(0, 0, 0, 255), anchor="lm")
    result = out.convert("RGBA")
    result.alpha_composite(sheet)
    return result.convert("RGB")
