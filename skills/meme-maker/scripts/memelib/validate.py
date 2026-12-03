"""Deterministic checks on plans, measured layouts and written files."""
from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

import jsonschema
from PIL import Image

from . import paths

TOLERANCE = 1.5  # px


@lru_cache(maxsize=4)
def _schema(name: str) -> dict:
    return json.loads((paths.SCHEMAS / name).read_text(encoding="utf-8"))


def schema_errors(obj, schema_name: str) -> list[str]:
    validator = jsonschema.Draft202012Validator(_schema(schema_name))
    out = []
    for error in sorted(validator.iter_errors(obj), key=lambda e: list(e.absolute_path)):
        where = "/".join(str(p) for p in error.absolute_path) or "(root)"
        out.append(f"{where}: {error.message}")
    return out


def _intersection(a, b) -> float:
    w = min(a[2], b[2]) - max(a[0], b[0])
    h = min(a[3], b[3]) - max(a[1], b[1])
    return w * h if w > TOLERANCE and h > TOLERANCE else 0.0


def check_layout(report: dict, cfg: dict) -> dict:
    """Findings for a render report: {'errors': [...], 'warnings': [...]}."""
    errors, warnings = [], []

    def add(bucket, code, message, layer=None):
        bucket.append({"code": code, "layer": layer, "message": message})

    canvas = report["canvas"]
    width, height = canvas["width"], canvas["height"]
    if width < 16 or height < 16:
        add(errors, "invalid_dimensions", f"canvas is {width}x{height}")
    min_contrast = float(cfg["validation"]["min_contrast"])
    layers = report["layers"]
    for layer in layers:
        lid = layer["id"]
        ink, region = layer["ink_bbox"], layer["region_px"]
        if layer["missing_glyphs"]:
            shown = " ".join(f"{c!r} (U+{ord(c):04X})" for c in layer["missing_glyphs"][:8])
            add(errors, "missing_glyphs",
                f"no available font covers {shown}; install a font with these glyphs or "
                "list one under fonts.fallback", lid)
        if not layer["fits"]:
            add(errors, "text_overflow",
                f"text does not fit its region at the minimum size of {layer['min_font_px']}px; "
                "enlarge the region, move the caption to a canvas extension or choose "
                "another template", lid)
        elif (ink[0] < region[0] - TOLERANCE or ink[1] < region[1] - TOLERANCE
              or ink[2] > region[2] + TOLERANCE or ink[3] > region[3] + TOLERANCE):
            add(errors, "text_overflow", "rendered text extends beyond its region", lid)
        if ink[0] < -TOLERANCE or ink[1] < -TOLERANCE or ink[2] > width + TOLERANCE \
                or ink[3] > height + TOLERANCE:
            add(errors, "outside_canvas", "rendered text extends beyond the canvas", lid)
        if layer["font_px"] < layer["min_font_px"]:
            add(errors, "font_too_small",
                f"font size {layer['font_px']}px is below the {layer['min_font_px']}px minimum", lid)
        for area in report["protected"]:
            if _intersection(layer["footprint"], area["rect"]):
                add(errors, "protected_overlap",
                    f"caption covers protected region {area['id']!r}", lid)
        if layer["fits"]:
            fill_w = (ink[2] - ink[0]) / max(1.0, region[2] - region[0])
            fill_h = (ink[3] - ink[1]) / max(1.0, region[3] - region[1])
            if fill_w < 0.35 and fill_h < 0.35:
                add(warnings, "excess_margin",
                    f"text fills {fill_w:.0%} x {fill_h:.0%} of its region; a smaller region "
                    "or a larger max_font_size would balance it", lid)
        contrast = layer.get("contrast")
        if contrast and contrast["effective"] < min_contrast:
            add(warnings, "low_contrast",
                f"contrast {contrast['effective']}:1 against the pixels under the text is below "
                f"{min_contrast}:1; add a stroke, a background block or change the fill", lid)
        if layer["font_fallback"]:
            add(warnings, "font_fallback",
                f"font {layer['font_requested']!r} was unavailable or lacked glyphs; "
                f"used {layer['font']!r}", lid)
    for i, first in enumerate(layers):
        for second in layers[i + 1:]:
            if _intersection(first["footprint"], second["footprint"]):
                add(errors, "layers_overlap",
                    f"captions {first['id']!r} and {second['id']!r} overlap", first["id"])
    return {"errors": errors, "warnings": warnings}


def check_output(path: Path, width: int, height: int, frames: int = 1) -> list[dict]:
    """Reopen a written file and confirm it decodes at the expected size and length."""
    try:
        with Image.open(path) as probe:
            probe.verify()
        with Image.open(path) as img:
            img.load()
            if img.size != (width, height):
                return [{"code": "output_corrupt", "layer": None,
                         "message": f"{path} is {img.size}, expected {(width, height)}"}]
            found = getattr(img, "n_frames", 1)
            if found != frames:
                return [{"code": "output_corrupt", "layer": None,
                         "message": f"{path} has {found} frames, expected {frames}"}]
            for index in range(found):  # every frame must decode
                img.seek(index)
                img.load()
    except Exception as exc:  # Pillow raises several unrelated types here
        return [{"code": "output_corrupt", "layer": None,
                 "message": f"{path} cannot be decoded: {exc}"}]
    return []


def plan_errors(plan: dict) -> list[str]:
    """Schema problems plus regions that leave their coordinate space."""
    problems = schema_errors(plan, "composition.schema.json")
    if problems:
        return problems
    for kind in ("layers", "protected"):
        for item in plan.get(kind) or []:
            region = item.get("region", item) if kind == "layers" else item
            if not {"x", "y", "w", "h"} <= set(region):
                continue
            if region["x"] + region["w"] > 1.0001 or region["y"] + region["h"] > 1.0001:
                problems.append(f"{kind}/{item.get('id', '?')}: region extends beyond its "
                                "coordinate space (x + w and y + h must stay within 1)")
    return problems
