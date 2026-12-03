import io
import json

import pytest
from PIL import Image, ImageDraw

from memelib import plan as planner
from memelib import render as rendering
from memelib import validate
from memelib.fonts import BUNDLED, BUNDLED_DIR, Fonts


def run(cfg, entry, plan):
    assert validate.plan_errors(plan) == []
    image, report = rendering.Renderer(cfg, Fonts(cfg)).render(plan, entry["path"])
    return image, report, validate.check_layout(report, cfg)


def codes(findings, bucket="errors"):
    return {item["code"] for item in findings[bucket]}


def generic(entry, layout, texts, **kwargs):
    spec = dict(planner.GENERIC_LAYOUTS[layout], id=layout)
    return planner.build_plan(entry, texts, spec, **kwargs)


def test_single_caption_extends_canvas_and_keeps_image(cfg, cached):
    entry = cached(width=900, height=600)
    plan = generic(entry, "caption-above", {"caption": "A caption placed above the picture"})
    image, report, findings = run(cfg, entry, plan)
    assert findings["errors"] == []
    top = report["canvas"]["extend_px"]["top"]
    assert top > 0 and image.height == 600 + top and image.width == 900
    source = Image.open(entry["path"]).convert("RGB")
    assert image.crop((0, top, 900, top + 600)).tobytes() == source.tobytes()
    ink = report["layers"][0]["ink_bbox"]
    assert ink[3] <= top  # the caption sits wholly in the added band


def test_top_and_bottom_macro(cfg, cached):
    entry = cached()
    plan = generic(entry, "macro", {"top": "when the build passes", "bottom": "on the first try"})
    _, report, findings = run(cfg, entry, plan)
    assert findings["errors"] == []
    top, bottom = report["layers"]
    assert top["text"] == "WHEN THE BUILD PASSES"  # macro convention, presentation only
    assert plan["layers"][0]["text"] == "when the build passes"
    assert top["ink_bbox"][3] < bottom["ink_bbox"][1]
    assert top["stroke_px"] >= 1 and top["font"] in {"impact", "anton"}


def test_multi_panel_regions_keep_order_and_stay_apart(cfg, cached):
    entry = cached(width=800, height=1200)
    layout = {"id": "rows", "order": ["a", "b", "c", "d"], "regions": {
        name: {"x": 0.02, "y": 0.01 + i * 0.25, "w": 0.45, "h": 0.23, "style": "caption"}
        for i, name in enumerate("abcd")}}
    texts = {"d": "fourth", "b": "second", "a": "first", "c": "third"}
    plan = planner.build_plan(entry, texts, layout)
    _, report, findings = run(cfg, entry, plan)
    assert [layer["id"] for layer in report["layers"]] == ["a", "b", "c", "d"]
    assert findings["errors"] == []
    tops = [layer["ink_bbox"][1] for layer in report["layers"]]
    assert tops == sorted(tops)


def test_object_labels_and_protected_regions(cfg, cached):
    entry = cached()
    face = {"id": "face", "x": 0.55, "y": 0.25, "w": 0.35, "h": 0.5}
    layer = {"id": "who", "text": "The intern", "style": "label",
             "region": {"x": 0.5, "y": 0.3, "w": 0.45, "h": 0.4}}
    plan = {"schema_version": 1, "source": {"sha256": entry["sha256"]},
            "layers": [layer], "protected": [face]}
    _, _, findings = run(cfg, entry, plan)
    assert "protected_overlap" in codes(findings)
    layer["region"] = {"x": 0.05, "y": 0.82, "w": 0.4, "h": 0.15}
    _, _, findings = run(cfg, entry, plan)
    assert findings["errors"] == []


def test_overlapping_captions_are_reported(cfg, cached):
    entry = cached()
    region = {"x": 0.1, "y": 0.4, "w": 0.8, "h": 0.2}
    plan = {"schema_version": 1, "source": {"sha256": entry["sha256"]}, "layers": [
        {"id": "one", "text": "first caption", "region": region},
        {"id": "two", "text": "second caption", "region": region}]}
    _, _, findings = run(cfg, entry, plan)
    assert "layers_overlap" in codes(findings)


def test_long_caption_shrinks_to_fit(cfg, cached):
    entry = cached()
    short = generic(entry, "macro", {"top": "Short"})
    long_text = " ".join(["a considerably longer caption that needs several lines"] * 3)
    _, short_report, _ = run(cfg, entry, short)
    _, long_report, findings = run(cfg, entry, generic(entry, "macro", {"top": long_text}))
    assert findings["errors"] == []
    layer = long_report["layers"][0]
    assert layer["font_px"] < short_report["layers"][0]["font_px"]
    assert len(layer["lines"]) > 1
    assert " ".join(layer["lines"]) == long_text.upper()  # nothing dropped


def test_overflow_is_detected_never_truncated(cfg, cached):
    entry = cached()
    text = " ".join(["this caption cannot possibly fit into such a tiny region"] * 6)
    plan = {"schema_version": 1, "source": {"sha256": entry["sha256"]}, "layers": [
        {"id": "tiny", "text": text, "region": {"x": 0.1, "y": 0.1, "w": 0.2, "h": 0.06}}]}
    _, report, findings = run(cfg, entry, plan)
    assert "text_overflow" in codes(findings)
    assert " ".join(report["layers"][0]["lines"]) == text


def test_auto_band_grows_with_text(cfg, cached):
    entry = cached()
    short = run(cfg, entry, generic(entry, "caption-below", {"caption": "Short"}))[1]
    long = run(cfg, entry, generic(entry, "caption-below", {"caption": "word " * 60}))[1]
    assert long["canvas"]["extend_px"]["bottom"] > short["canvas"]["extend_px"]["bottom"]


def test_unicode_captions_render_with_all_glyphs(cfg, cached):
    entry = cached()
    text = "Café déjà vu — naïve coöperation, ¿qué? “Zażółć gęślą jaźń”"
    plan = generic(entry, "caption-above", {"caption": text})
    _, report, findings = run(cfg, entry, plan)
    assert report["layers"][0]["missing_glyphs"] == []
    assert findings["errors"] == []
    assert "".join(report["layers"][0]["lines"]).replace(" ", "") == text.replace(" ", "")


def test_missing_glyphs_are_reported(cfg, cached):
    cfg["fonts"]["fallback"] = ["lato-bold"]
    entry = cached()
    plan = generic(entry, "caption-above", {"caption": "日本語 text"})
    _, report, findings = run(cfg, entry, plan)
    assert set(report["layers"][0]["missing_glyphs"]) == set("日本語")
    assert "missing_glyphs" in codes(findings)


def test_font_fallback_for_unknown_font_and_for_coverage(cfg, cached):
    fonts = Fonts(cfg)
    unknown = fonts.resolve("caption", "plain text", explicit="no-such-font-anywhere")
    assert unknown["name"] == "lato-bold" and unknown["fallback"]
    # Anton lacks Cyrillic; the chain moves on to a font that has it.
    cyrillic = fonts.resolve("macro", "ПРИВЕТ", explicit="anton")
    assert cyrillic["missing"] == [] and cyrillic["name"] != "anton" and cyrillic["fallback"]
    entry = cached()
    plan = generic(entry, "caption-above", {"caption": "plain text"})
    plan["layers"][0]["font"] = "no-such-font-anywhere"
    _, _, findings = run(cfg, entry, plan)
    assert findings["errors"] == [] and "font_fallback" in codes(findings, "warnings")


def test_wrap_measures_pixels():
    font = rendering._font(str(BUNDLED_DIR / BUNDLED["lato-bold"]), 40)
    text = "the quick brown fox jumps over the lazy dog again and again"
    lines = rendering.wrap(text, font, 400)
    assert len(lines) > 1 and " ".join(lines) == text
    assert all(font.getlength(line) <= 400 for line in lines)
    assert rendering.wrap("Donaudampfschifffahrtsgesellschaft", font, 100) is None
    assert rendering.wrap("first\nsecond", font, 400) == ["first", "second"]
    cjk_font = rendering._font(str(BUNDLED_DIR / BUNDLED["lato-bold"]), 40)
    pieces = rendering.wrap("日本語日本語日本語日本語", cjk_font, 120)
    assert pieces is not None and len(pieces) > 1


def test_fit_uses_ink_boxes_including_stroke():
    path = str(BUNDLED_DIR / BUNDLED["anton"])
    plain = rendering.fit_text("Outline", path, 300, 80, 200, 10, 1.0, 0, "center")
    stroked = rendering.fit_text("Outline", path, 300, 80, 200, 10, 1.0, 0.1, "center")
    assert stroked["px"] < plain["px"]
    for fit in (plain, stroked):
        assert fit["box"][2] - fit["box"][0] <= 300.5 and fit["box"][3] - fit["box"][1] <= 80.5


@pytest.mark.parametrize("size", [(2400, 120), (120, 1800), (64, 64)])
def test_unusual_aspect_ratios(cfg, cached, size):
    entry = cached(width=size[0], height=size[1])
    plan = generic(entry, "caption-above", {"caption": "Still readable on an odd shape"})
    image, report, findings = run(cfg, entry, plan)
    assert findings["errors"] == []
    assert max(image.size) <= cfg["output"]["max_dimension"]
    source_ratio = size[0] / size[1]
    _, _, w, h = report["canvas"]["image_rect"]
    assert abs(w / h - source_ratio) / source_ratio < 0.05  # aspect ratio preserved


def test_demotivational_layout(cfg, cached):
    entry = cached()
    plan = generic(entry, "demotivational", {"title": "DEADLINES", "subtitle": "They pass."})
    image, report, findings = run(cfg, entry, plan)
    assert findings["errors"] == []
    assert image.getpixel((2, 2)) == (0, 0, 0)
    assert report["layers"][0]["font_px"] > report["layers"][1]["font_px"]


def test_low_contrast_warning_and_fix(cfg, cached):
    entry = cached(colour=(250, 250, 250))
    layer = {"id": "c", "text": "pale", "fill": "#ffffff", "style": "plain",
             "region": {"x": 0.02, "y": 0.02, "w": 0.06, "h": 0.1}}
    plan = {"schema_version": 1, "source": {"sha256": entry["sha256"]}, "layers": [layer]}
    assert "low_contrast" in codes(run(cfg, entry, plan)[2], "warnings")
    layer["stroke"] = {"color": "#000000", "width": 0.08}
    assert "low_contrast" not in codes(run(cfg, entry, plan)[2], "warnings")


def test_rendering_is_deterministic_and_carries_no_metadata(cfg, cached):
    entry = cached()
    plan = generic(entry, "macro", {"top": "same", "bottom": "bytes"})
    first = rendering.encode(run(cfg, entry, plan)[0], "png")
    second = rendering.encode(run(cfg, entry, plan)[0], "png")
    assert first == second
    jpeg = Image.open(io.BytesIO(rendering.encode(run(cfg, entry, plan)[0], "jpeg")))
    assert jpeg.format == "JPEG" and not jpeg.getexif()


def test_plan_schema_rejects_bad_plans(cached):
    entry = cached()
    base = {"schema_version": 1, "source": {"sha256": entry["sha256"]}}
    assert validate.plan_errors(dict(base, layers=[{"id": "a"}]))
    assert validate.plan_errors(dict(base, layers=[{"id": "a", "text": "x", "colour": "red"}]))
    assert validate.plan_errors(dict(base, layers=[
        {"id": "a", "text": "x", "region": {"x": 0.8, "y": 0, "w": 0.5, "h": 0.5}}]))
    assert validate.plan_errors({"schema_version": 2, "source": {"path": "x"}, "layers": []})


def test_animated_source_needs_explicit_frame(cfg, tmp_path):
    from memelib.cache import ImageCache
    frames = [Image.new("RGB", (300, 200), c) for c in ("red", "green", "blue")]
    path = tmp_path / "anim.gif"
    frames[0].save(path, save_all=True, append_images=frames[1:], duration=80)
    entry = ImageCache(cfg).import_file(path)
    assert entry["animated"] and entry["frames"] == 3
    plan = generic(entry, "caption-above", {"caption": "moving"})
    with pytest.raises(rendering.RenderError) as caught:
        rendering.Renderer(cfg).render(plan, entry["path"])
    assert caught.value.code == "animated_source"
    plan["source"]["frame"] = 1
    image, _ = rendering.Renderer(cfg).render(plan, entry["path"])
    assert image.width >= 300


def animated_entry(cfg, tmp_path, count=5, size=(320, 200), fmt="GIF", durations=(80, 120)):
    from memelib.cache import ImageCache
    frames = []
    for i in range(count):
        img = Image.new("RGB", size, (40 + 30 * i, 90, 200 - 30 * i))
        ImageDraw.Draw(img).rectangle((20 + 40 * i, 40, 80 + 40 * i, 160), fill=(240, 220, 90))
        frames.append(img)
    path = tmp_path / f"anim.{fmt.lower()}"
    frames[0].save(path, fmt, save_all=True, append_images=frames[1:], loop=0,
                   duration=[durations[i % len(durations)] for i in range(count)])
    return ImageCache(cfg).import_file(path)


@pytest.mark.parametrize("fmt", ["gif", "webp"])
def test_animated_render_keeps_frames_and_timing(cfg, tmp_path, fmt):
    entry = animated_entry(cfg, tmp_path)
    plan = generic(entry, "macro", {"top": "still here", "bottom": "every frame"})
    renderer = rendering.Renderer(cfg)
    frames, report = renderer.render_animation(plan, entry["path"])
    assert len(frames) == 5 and report["animation"]["durations_ms"] == [80, 120, 80, 120, 80]
    assert not validate.check_layout(report, cfg)["errors"]
    # The source size is kept: animated output is never scaled up.
    assert frames[0].size == (320, 200)
    # The frames differ where the subject moves and agree where the caption sits.
    assert frames[0].tobytes() != frames[4].tobytes()
    data = rendering.encode_animation(frames, report["animation"]["durations_ms"], 0, fmt)
    assert data == rendering.encode_animation(
        renderer.render_animation(plan, entry["path"])[0],
        report["animation"]["durations_ms"], 0, fmt)
    out = tmp_path / f"out.{fmt}"
    out.write_bytes(data)
    assert validate.check_output(out, 320, 200, 5) == []
    assert validate.check_output(out, 320, 200, 4)[0]["code"] == "output_corrupt"
    with Image.open(out) as img:
        assert img.n_frames == 5 and img.info.get("loop") == 0
        img.seek(1)
        img.load()
        assert img.info["duration"] == 120


def test_animation_limits_and_static_sources(cfg, tmp_path, cached):
    entry = animated_entry(cfg, tmp_path)
    plan = generic(entry, "caption-above", {"caption": "moving"})
    tight = dict(cfg, animation=dict(cfg["animation"], max_frames=4))
    with pytest.raises(rendering.RenderError) as caught:
        rendering.Renderer(tight).render_animation(plan, entry["path"])
    assert caught.value.code == "animation_too_large"
    tight = dict(cfg, animation=dict(cfg["animation"], max_total_pixels=1000))
    with pytest.raises(rendering.RenderError) as caught:
        rendering.Renderer(tight).render_animation(plan, entry["path"])
    assert caught.value.code == "animation_too_large"
    small = dict(cfg, animation=dict(cfg["animation"], max_dimension=160))
    frames, _ = rendering.Renderer(small).render_animation(plan, entry["path"])
    assert max(frames[0].size) <= 160
    still = cached()
    with pytest.raises(rendering.RenderError) as caught:
        rendering.Renderer(cfg).render_animation(
            generic(still, "macro", {"top": "x"}), still["path"])
    assert caught.value.code == "static_source"
    plan["source"]["frame"] = 1
    with pytest.raises(rendering.RenderError) as caught:
        rendering.Renderer(cfg).render_animation(plan, entry["path"])
    assert caught.value.code == "invalid_plan"


def test_contact_sheet_and_frame_sampling():
    assert rendering.sample_indices(4) == [0, 1, 2, 3]
    picked = rendering.sample_indices(100)
    assert picked[0] == 0 and picked[-1] == 99 and len(picked) == 6
    tiles = [Image.new("RGB", (300, 200), c) for c in ("red", "green", "blue", "white")]
    sheet = rendering.contact_sheet(tiles, [f"frame {i}" for i in range(4)])
    assert sheet.width > 900 and sheet.height > 400


def test_grid_and_debug_overlay(cfg, cached):
    entry = cached()
    grid = rendering.grid_preview(Image.open(entry["path"]))
    assert grid.width > 800 and grid.height > 600
    plan = generic(entry, "macro", {"top": "x"})
    image, report, _ = run(cfg, entry, plan)
    assert rendering.debug_overlay(image, report).size == image.size
    json.dumps(report)  # the report is plain data


@pytest.mark.parametrize("layout", ["overlay-top", "overlay-bottom"])
def test_overlay_layouts_keep_the_canvas_and_outline_the_text(cfg, cached, layout):
    entry = cached()
    result, report, findings = run(cfg, entry, generic(entry, layout, {"caption": "On the image"}))
    assert not findings["errors"]
    assert report["canvas"]["extend_px"] == {"top": 0, "bottom": 0, "left": 0, "right": 0}
    assert report["layers"][0]["style"] == "label"
