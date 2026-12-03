"""Build composition plans from a layout and a set of texts."""
from __future__ import annotations

import copy

from . import PLAN_SCHEMA_VERSION

_REGION_KEYS = {"x", "y", "w", "h"}

# Layouts that work on any image. Templates carry their own in the registry.
GENERIC_LAYOUTS = {
    "macro": {
        "type": "macro",
        "regions": {
            "top": {"x": 0.03, "y": 0.015, "w": 0.94, "h": 0.27, "style": "macro", "valign": "top"},
            "bottom": {"x": 0.03, "y": 0.715, "w": 0.94, "h": 0.27, "style": "macro",
                       "valign": "bottom"},
        },
    },
    "overlay-top": {
        "type": "reaction",
        "regions": {"caption": {"x": 0.04, "y": 0.025, "w": 0.92, "h": 0.24, "style": "label",
                                "valign": "top"}},
    },
    "overlay-bottom": {
        "type": "reaction",
        "regions": {"caption": {"x": 0.04, "y": 0.735, "w": 0.92, "h": 0.24, "style": "label",
                                "valign": "bottom"}},
    },
    "caption-above": {
        "type": "reaction",
        "canvas": {"extend": {"top": "auto"}, "background": "#ffffff"},
        "regions": {"caption": {"space": "top", "x": 0.03, "y": 0, "w": 0.94, "h": 1,
                                "style": "caption", "padding": 0.025}},
    },
    "caption-below": {
        "type": "reaction",
        "canvas": {"extend": {"bottom": "auto"}, "background": "#ffffff"},
        "regions": {"caption": {"space": "bottom", "x": 0.03, "y": 0, "w": 0.94, "h": 1,
                                "style": "caption", "padding": 0.025}},
    },
    "demotivational": {
        "type": "poster",
        "canvas": {"extend": {"top": 0.09, "left": 0.12, "right": 0.12, "bottom": 0.40},
                   "background": "#000000",
                   "image_border": {"color": "#ffffff", "width": 0.004, "gap": 0.012}},
        "regions": {
            "title": {"space": "bottom", "x": 0.04, "y": 0.13, "w": 0.92, "h": 0.42,
                      "style": "poster-title"},
            "subtitle": {"space": "bottom", "x": 0.08, "y": 0.58, "w": 0.84, "h": 0.28,
                         "style": "poster-subtitle"},
        },
    },
    "free": {"type": "other", "regions": {}},
}


class PlanError(Exception):
    pass


def build_plan(image: dict, texts: dict, layout: dict, *, template_id: str | None = None,
               output_format: str | None = None, extra_regions: dict | None = None) -> dict:
    """Plan that places texts into the layout's regions on this image.

    texts maps region names to caption text. Regions without text stay empty.
    The wording of each text is copied unchanged.
    """
    regions = copy.deepcopy(layout.get("regions") or {})
    regions.update(copy.deepcopy(extra_regions or {}))
    unknown = [name for name in texts if name not in regions]
    if unknown:
        raise PlanError(f"no region for text key(s) {unknown}; this layout has "
                        f"{sorted(regions) or 'no regions (supply them in the plan)'}")
    order = layout.get("order") or list(regions)
    layers = []
    for name in order:
        if name not in texts or name not in regions:
            continue
        spec = regions[name]
        layer = {"id": name, "text": texts[name],
                 "region": {k: spec[k] for k in ("x", "y", "w", "h")}}
        layer.update({k: v for k, v in spec.items() if k not in _REGION_KEYS and k != "hint"})
        layers.append(layer)
    plan = {
        "schema_version": PLAN_SCHEMA_VERSION,
        "template_id": template_id,
        "layout_id": layout.get("id"),
        "layout_status": layout.get("effective_status") or layout.get("status") or "provisional",
        "source": {"sha256": image["sha256"]},
        "canvas": copy.deepcopy(layout.get("canvas") or {}),
        "layers": layers,
        "protected": copy.deepcopy(layout.get("protected") or []),
    }
    if image.get("url"):
        plan["source"]["url"] = image["url"]
    if output_format:
        plan["output"] = {"format": output_format}
    return plan
