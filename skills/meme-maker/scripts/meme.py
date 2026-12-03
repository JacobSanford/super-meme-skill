#!/usr/bin/env python3
"""meme-maker command line: the deterministic half of the skill.

Every command prints one JSON object on stdout. Exit status: 0 success,
1 operational failure (network, missing file, bad input), 2 validation failure.
"""
from __future__ import annotations

import sys

sys.dont_write_bytecode = True  # the skill directory holds no mutable state

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from memelib import paths  # noqa: E402  (standard library only)


# -- environment bootstrap -------------------------------------------------
def _dependencies() -> list[str]:
    text = (paths.SKILL_DIR / "pyproject.toml").read_text(encoding="utf-8")
    try:
        import tomllib
        return list(tomllib.loads(text)["project"]["dependencies"])
    except ImportError:
        block = re.search(r"^dependencies\s*=\s*\[(.*?)\]", text, re.S | re.M).group(1)
        return re.findall(r'"([^"]+)"', block)


def _venv_python() -> Path:
    venv = paths.cache_dir() / "venv"
    return venv / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def _bootstrap() -> None:
    """Re-run inside the skill's private environment, creating it on first use."""
    try:
        import fontTools  # noqa: F401
        import jsonschema  # noqa: F401
        import PIL  # noqa: F401
        import yaml  # noqa: F401
        return
    except ImportError:
        pass
    if os.environ.get("MEME_MAKER_BOOTSTRAPPED"):
        sys.exit("meme-maker: dependencies are missing from the private environment at "
                 f"{_venv_python().parent.parent}; delete that directory and run again")
    python = _venv_python()
    venv = python.parent.parent
    deps = _dependencies()
    stamp = venv / ".meme-maker-deps"
    wanted = hashlib.sha256("\n".join(deps).encode()).hexdigest()
    if not python.exists() or not stamp.exists() or stamp.read_text().strip() != wanted:
        print(f"meme-maker: preparing private environment in {venv} (first run)", file=sys.stderr)
        venv.parent.mkdir(parents=True, exist_ok=True)
        uv = shutil.which("uv")
        try:
            if uv:
                subprocess.run([uv, "venv", "--quiet", "--allow-existing", str(venv)],
                               check=True, stdout=sys.stderr)
                subprocess.run([uv, "pip", "install", "--quiet", "--python", str(python), *deps],
                               check=True, stdout=sys.stderr)
            else:
                subprocess.run([sys.executable, "-m", "venv", str(venv)], check=True,
                               stdout=sys.stderr)
                subprocess.run([str(python), "-m", "pip", "install", "--quiet", *deps],
                               check=True, stdout=sys.stderr)
        except (subprocess.CalledProcessError, OSError) as exc:
            sys.exit(f"meme-maker: could not prepare the environment ({exc}). The first run "
                     "needs network access to install Pillow, PyYAML, jsonschema and fontTools.")
        stamp.write_text(wanted)
    env = dict(os.environ, MEME_MAKER_BOOTSTRAPPED="1", PYTHONDONTWRITEBYTECODE="1")
    argv = [str(python), str(Path(__file__).resolve()), *sys.argv[1:]]
    if os.name == "nt":
        sys.exit(subprocess.call(argv, env=env))
    os.execve(str(python), argv, env)


_bootstrap()

import yaml  # noqa: E402

from memelib import ENGINE_VERSION, browser, config, discover, gallery, media, output  # noqa: E402
from memelib import plan as planner  # noqa: E402
from memelib import render as rendering  # noqa: E402
from memelib import validate  # noqa: E402
from memelib.cache import ImageCache, InvalidImage  # noqa: E402
from memelib.download import FetchError, Policy  # noqa: E402
from memelib.fonts import Fonts  # noqa: E402
from memelib.registry import Registry, RegistryError, pick_layout  # noqa: E402


class CliError(Exception):
    def __init__(self, message: str, code: str = "error", status: int = 1, **extra):
        super().__init__(message)
        self.code, self.status, self.extra = code, status, extra


def emit(obj: dict, status: int = 0) -> int:
    json.dump(obj, sys.stdout, indent=2, ensure_ascii=False)
    sys.stdout.write("\n")
    return status


class App:
    def __init__(self, args):
        overrides = {"network": {"offline": True}} if getattr(args, "offline", False) else None
        self.cfg = config.load(overrides)
        self.policy = Policy.from_config(self.cfg)
        self.cache = ImageCache(self.cfg)
        self.registry = Registry()
        self.session = getattr(args, "session", None) or os.environ.get("CLAUDE_SESSION_ID")

    # -- images ----------------------------------------------------------
    def image(self, ref: str, **meta) -> dict:
        """Cache entry for a hash, an http(s) URL or a local path."""
        if re.fullmatch(r"[0-9a-f]{64}", ref):
            entry = self.cache.entry(ref)
            if not entry:
                raise CliError(f"image {ref} is absent from the cache", "missing_source")
            return entry
        if re.match(r"^https?://", ref, re.I):
            return self.cache.fetch(ref, self.policy, **meta)
        return self.cache.import_file(Path(ref))

    def template_image(self, template: dict, refresh: bool = False) -> dict:
        sha = template.get("cached_image")
        if sha and not refresh:
            entry = self.cache.entry(sha)
            if entry:
                return entry
        sources = template.get("sources") or {}
        urls = [u for u in [sources.get("image_url"), *(sources.get("alternates") or [])] if u]
        if not urls:
            raise CliError(f"template {template['id']!r} has no image URL; fetch an image and "
                           "pass it with --image", "missing_source")
        failures = []
        for url in urls:
            try:
                entry = self.cache.fetch(url, self.policy, refresh=refresh,
                                         source_page=sources.get("page_url"),
                                         provider=sources.get("provider"))
            except (FetchError, InvalidImage) as exc:
                failures.append(f"{url}: {exc}")
                continue
            self.registry.record_retrieval(template["id"], entry)
            return entry
        raise CliError("no source for this template could be retrieved: " + " | ".join(failures),
                       "retrieval_failed")

    def plan_source(self, plan: dict) -> dict:
        source = plan["source"]
        sha = source.get("sha256")
        entry = self.cache.entry(sha) if sha else None
        if not entry and source.get("path"):
            entry = self.cache.import_file(Path(source["path"]))
        if not entry and source.get("url"):
            entry = self.cache.fetch(source["url"], self.policy)
        if not entry:
            raise CliError("the plan's source image is absent from the cache and the plan gives "
                           "no path or URL to restore it from", "missing_source")
        if sha and entry["sha256"] != sha:
            raise CliError(f"source image hash is {entry['sha256']}, the plan expects {sha}; the "
                           "file at that location has changed", "source_changed")
        source["sha256"] = entry["sha256"]
        return entry


# -- plan construction -----------------------------------------------------
def _read_texts(args) -> dict:
    texts = {}
    if args.texts:
        raw = sys.stdin.read() if args.texts == "-" else Path(args.texts).read_text(encoding="utf-8")
        data = json.loads(raw)
        if not isinstance(data, dict) or not all(isinstance(v, str) for v in data.values()):
            raise CliError("--texts needs a JSON object mapping region names to strings")
        texts.update(data)
    for pair in args.text or []:
        if "=" not in pair:
            raise CliError("--text needs REGION=TEXT")
        key, value = pair.split("=", 1)
        texts[key] = value
    return texts


def _load_plan_file(ref: str) -> dict:
    raw = sys.stdin.read() if ref == "-" else Path(ref).expanduser().read_text(encoding="utf-8")
    data = json.loads(raw)
    if isinstance(data, dict) and "plan" in data and "sidecar_version" in data:
        data = data["plan"]  # a sidecar: reuse its plan
    if not isinstance(data, dict):
        raise CliError("a plan is a JSON object")
    return data


def make_plan(app: App, args) -> dict:
    if args.plan:
        return _load_plan_file(args.plan)
    if not (args.template or args.image):
        raise CliError("give a plan file, or --template and/or --image")
    texts = _read_texts(args)
    template = None
    if args.template:
        template = app.registry.get(args.template)
        if not template:
            raise CliError(f"no template {args.template!r} in the registry; run "
                           "`registry search` or add it", "unknown_template")
    image = app.image(args.image) if args.image else app.template_image(template)
    if args.layout in planner.GENERIC_LAYOUTS:
        layout = dict(planner.GENERIC_LAYOUTS[args.layout], id=args.layout, status="validated")
    elif template:
        layout = pick_layout(template, image, args.layout)
        if not layout:
            raise CliError(
                f"template {template['id']!r} has no layout for this image "
                f"({image['width']}x{image['height']}, {image['sha256'][:12]}). Inspect it with "
                "`grid` and write a plan, or pass a generic --layout.", "no_layout",
                generic_layouts=sorted(planner.GENERIC_LAYOUTS))
    else:
        raise CliError("with --image alone, --layout must be one of "
                       f"{sorted(planner.GENERIC_LAYOUTS)}; for anything else write a plan")
    try:
        return planner.build_plan(image, texts, layout,
                                  template_id=template["id"] if template else None)
    except planner.PlanError as exc:
        raise CliError(str(exc), "invalid_plan") from exc


# -- commands --------------------------------------------------------------
def cmd_plan(app, args):
    plan = make_plan(app, args)
    problems = validate.plan_errors(plan)
    return emit({"ok": not problems, "plan": plan, "errors": problems}, 2 if problems else 0)


def _summary(report: dict) -> list[dict]:
    return [{"id": l["id"], "font": l["font"], "font_px": l["font_px"], "lines": l["lines"],
             "region_px": l["region_px"], "ink_bbox": l["ink_bbox"], "contrast": l["contrast"]}
            for l in report["layers"]]


def _encode_animation(app: App, frames: list, motion: dict, fmt: str, plan: dict):
    """Return (bytes, encoder label). ffmpeg serves mp4 and evenly timed gif."""
    durations = motion["durations_ms"]
    quality = (plan.get("output") or {}).get("quality")
    info = media.backend(app.cfg)
    even = len(set(durations)) == 1
    if fmt == "mp4" or (fmt == "gif" and even and info["kind"] != "none"):
        if info["kind"] == "none":
            raise output.OutputError(f"mp4 output needs ffmpeg: {info['detail']}")
        # MP4 has one frame rate; unevenly timed frames play at their mean duration.
        data = media.encode(app.cfg, frames, sum(durations) / len(durations), motion["loop"],
                            fmt, int(quality) if quality and fmt == "mp4" else None)
        return data, f"ffmpeg {info['version']} ({info['kind']})"
    return rendering.encode_animation(
        frames, durations, motion["loop"], fmt,
        int(quality or app.cfg["animation"]["webp_quality"])), "pillow"


def _check_video(app: App, target: Path, width: int, height: int, frames: int) -> list[dict]:
    """Probe a written MP4 and confirm its size and length."""
    expected = (width + width % 2, height + height % 2)
    try:
        facts = media.probe(app.cfg, target, "MP4", count_frames=True)
    except media.MediaError as exc:
        return [{"code": "output_corrupt", "layer": None, "message": str(exc)}]
    if (facts["width"], facts["height"]) != expected or facts["frames"] != frames:
        return [{"code": "output_corrupt", "layer": None,
                 "message": f"{target} is {facts['width']}x{facts['height']} with "
                            f"{facts['frames']} frames, expected {expected} with {frames}"}]
    return []


def render_plan(app: App, plan: dict, args) -> int:
    problems = validate.plan_errors(plan)
    if problems:
        return emit({"ok": False, "stage": "plan", "errors": [
            {"code": "invalid_plan", "layer": None, "message": p} for p in problems]}, 2)
    if getattr(args, "animated", False):
        plan.setdefault("output", {})["animated"] = True
    if getattr(args, "clip", None):
        found = re.fullmatch(r"(\d+(?:\.\d+)?)?-(\d+(?:\.\d+)?)?", args.clip)
        if not found or not (found.group(1) or found.group(2)):
            raise CliError("--clip needs START-END in seconds, such as 1.5-4", "invalid_clip")
        clip = {}
        if found.group(1):
            clip["start"] = float(found.group(1))
        if found.group(2):
            clip["end"] = float(found.group(2))
        plan["source"]["clip"] = clip
    animated = bool((plan.get("output") or {}).get("animated"))
    source = app.plan_source(plan)
    renderer = rendering.Renderer(app.cfg, Fonts(app.cfg))
    try:
        if animated:
            frames, report = renderer.render_animation(plan, Path(source["path"]))
            image = frames[0]
        else:
            image, report = renderer.render(plan, Path(source["path"]))
            frames = [image]
    except rendering.RenderError as exc:
        return emit({"ok": False, "stage": "render", "errors": [
            {"code": exc.code, "layer": None, "message": str(exc)}]}, 2)
    findings = validate.check_layout(report, app.cfg)
    result = {"ok": not findings["errors"], "template_id": plan.get("template_id"),
              "layout_status": plan.get("layout_status"),
              "canvas": {k: report["canvas"][k] for k in ("width", "height", "scale")},
              "layers": _summary(report), "errors": findings["errors"],
              "warnings": findings["warnings"]}
    if findings["errors"] or args.debug:
        draft = output.draft_path(app.session, "debug" if not findings["errors"] else "draft")
        rendering.save(rendering.debug_overlay(image, report), draft, "png")
        result["debug_image" if not findings["errors"] else "draft"] = str(draft)
    if findings["errors"]:
        result["note"] = "nothing was written to the output directory; the draft shows the failed layout"
        return emit(result, 2)

    try:
        fmt = output.choose_format(app.cfg, plan, args.format, args.replace or args.output)
        quality = int((plan.get("output") or {}).get("quality") or app.cfg["output"]["jpeg_quality"])
        if animated:
            data, encoder = _encode_animation(app, frames, report["animation"], fmt, plan)
            report["animation"]["encoder"] = encoder
        else:
            data = rendering.encode(image, fmt, quality)
        target = output.reserve(app.cfg, plan, fmt, args.output, args.replace)
    except (output.OutputError, rendering.RenderError, media.MediaError) as exc:
        raise CliError(str(exc), "output_error") from exc
    output.write_image(target, data)
    size = (report["canvas"]["width"], report["canvas"]["height"])
    broken = (_check_video(app, target, *size, len(frames)) if fmt == "mp4"
              else validate.check_output(target, *size, len(frames)))
    if broken:
        findings["errors"].extend(broken)
        return emit(dict(result, ok=False, errors=findings["errors"], output=str(target)), 2)
    result.update(output=str(target), format=fmt,
                  output_sha256=hashlib.sha256(data).hexdigest(),
                  template_name=(app.registry.get(plan.get("template_id") or "") or {}).get("name"))
    if animated:
        shown = rendering.sample_indices(len(frames))
        preview = output.draft_path(app.session, "frames")
        rendering.save(rendering.contact_sheet(
            [frames[i] for i in shown], [f"frame {i}" for i in shown]), preview, "png")
        result.update(animated=True, frames=len(frames), bytes=len(data),
                      duration_ms=report["animation"]["duration_ms"],
                      decoder=report["animation"]["decoder"],
                      encoder=report["animation"]["encoder"],
                      preview=str(preview), preview_frames=shown)
    keep = app.cfg["metadata"]["enabled"] and not args.no_metadata
    if keep:
        sidecar = output.write_sidecar(app.cfg, target, data, plan, report, findings, source, fmt)
        output.record(app.session, target, sidecar, plan)
        result["sidecar"] = str(sidecar)
    else:
        result["sidecar"] = None
        result["note"] = "metadata retention is off; this result cannot be regenerated or revised from a sidecar"
    return emit(result)


def cmd_render(app, args):
    return render_plan(app, make_plan(app, args), args)


def cmd_regenerate(app, args):
    sidecar = json.loads(Path(args.sidecar).expanduser().read_text(encoding="utf-8"))
    if "plan" not in sidecar:
        raise CliError(f"{args.sidecar} is not a meme-maker sidecar")
    args.plan = None
    if not args.format:
        args.format = sidecar.get("output", {}).get("format")
    recorded = sidecar.get("output", {}).get("sha256")
    captured = {}

    def capture(obj, status=0):
        captured.update(obj)
        return status
    global emit
    original, emit = emit, capture
    try:
        status = render_plan(app, sidecar["plan"], args)
    finally:
        emit = original
    if captured.get("ok"):
        captured["identical_to_original"] = captured.get("output_sha256") == recorded
        if not captured["identical_to_original"]:
            captured["reproduction_note"] = (
                "pixels differ from the recorded output; exact reproduction needs the same "
                "source image, fonts, Pillow and FreeType versions, and for animated results "
                "the same ffmpeg version")
    return emit(captured, status)


def cmd_last(app, args):
    items = output.history(app.session)[-args.count:]
    return emit({"session": app.session or "default", "history": items})


def _novelty_days(app, override=None) -> int:
    days = override if override is not None else config.get(app.cfg, "discovery.novelty_days", 30)
    return max(1, int(days or 30))


def _usage(app, days: int) -> list[dict]:
    owners = {}
    for template in app.registry.all():
        hashes = [template.get("cached_image")] + [
            layout.get("image_sha256") for layout in template.get("layouts") or []]
        owners.update({sha: template["id"] for sha in hashes if sha})
    return output.usage(days, owners)


def cmd_usage(app, args):
    days = _novelty_days(app, args.days)
    return emit({"ok": True, "days": days, "templates": _usage(app, days)})


def cmd_gallery(app, args):
    images = [Path(p) for p in args.images]
    if not images:
        recent = output.history(app.session)[-args.last:]
        images = [Path(item["output"]) for item in recent if Path(item["output"]).is_file()]
    if not images:
        raise CliError("no images given and this session has no rendered results", "no_images")
    limit = args.history if args.history is not None else int(
        config.get(app.cfg, "viewer.history", 24) or 0)
    current = {p.expanduser().resolve() for p in images}
    past = [p for p in (Path(e["output"]) for e in output.all_history())
            if p.resolve() not in current][:max(limit, 0)]
    page = gallery.build(images, labels=args.label, title=args.title, session=app.session,
                         out=Path(args.out).expanduser() if args.out else None, history=past)
    used = None if args.no_open else gallery.open_in_browser(
        page, args.browser or config.get(app.cfg, "viewer.browser", "chrome"))
    opened = used is not None
    result = {"ok": True, "page": str(page), "url": page.resolve().as_uri(),
              "images": [str(p) for p in images], "history": [str(p) for p in past],
              "opened": opened, "browser": used}
    if not opened and not args.no_open:
        result["note"] = "no browser could be started; give the user the page path"
    return emit(result)


def cmd_fetch(app, args):
    template = None
    if args.template:
        template = app.registry.get(args.template)
        if not template and not args.url:
            raise CliError(f"no template {args.template!r} in the registry", "unknown_template")
    if not args.url:
        if not template:
            raise CliError("give a URL or --template")
        return emit(dict(app.template_image(template, refresh=args.refresh), ok=True))
    meta = {"source_page": args.page, "provider": args.provider}
    if args.browser:
        if (cached := app.cache.by_url(args.url)) and not args.refresh:
            entry = dict(cached, cached=True)
        else:
            body = browser.download(args.url, app.policy, referer=args.page)
            entry = dict(app.cache.ingest(body, url=args.url, **meta), cached=False)
    else:
        entry = app.cache.fetch(args.url, app.policy, refresh=args.refresh, **meta)
    if template:
        app.registry.record_retrieval(template["id"], entry)
    if entry.get("animated"):
        entry["warning"] = ("animated source; render with --animated when the user asked for an "
                            "animated result, or set source.frame once the user accepts a still")
    return emit(dict(entry, ok=True))


def cmd_import(app, args):
    return emit(dict(app.cache.import_file(Path(args.path)), ok=True))


def cmd_inspect(app, args):
    return emit(dict(app.image(args.image), ok=True))


def cmd_grid(app, args):
    from PIL import Image
    entry = app.image(args.image)
    target = Path(args.out).expanduser() if args.out else output.draft_path(app.session, "grid")
    result = {"ok": True, "grid": str(target), "sha256": entry["sha256"],
              "width": entry["width"], "height": entry["height"],
              "aspect_ratio": entry["aspect_ratio"], "animated": entry["animated"]}
    if entry.get("video"):
        renderer = rendering.Renderer(app.cfg)
        fps = float(app.cfg["animation"]["fps"])
        try:
            if args.frame is None:
                # Six stills spread over the whole video show what a clip would hold.
                shots = media.decode(app.cfg, Path(entry["path"]), entry["format"],
                                     fps=6 / max(entry["duration"], 0.4), max_dimension=640,
                                     max_frames=6, size=(entry["width"], entry["height"]))
                step = entry["duration"] / len(shots)
                times = [round(step * (i + 0.5), 1) for i in range(len(shots))]
                rendering.save(rendering.contact_sheet(
                    [rendering.grid_preview(s, max_side=520) for s in shots],
                    [f"about {t}s" for t in times], max_side=640), target, "png")
                result.update(duration=entry["duration"], seconds_shown=times,
                              frame_rate=fps)
            else:
                still = renderer.load_source(Path(entry["path"]), args.frame)
                rendering.save(rendering.grid_preview(still), target, "png")
        except (media.MediaError, rendering.RenderError) as exc:
            raise CliError(str(exc), "ffmpeg_failed") from exc
        return emit(result)
    with Image.open(entry["path"]) as img:
        count = getattr(img, "n_frames", 1)
        if count > 1 and args.frame is None:
            # Sampled frames side by side show where the subject moves.
            shown, tiles = rendering.sample_indices(count), []
            for index in shown:
                img.seek(index)
                tiles.append(rendering.grid_preview(img.convert("RGB"), max_side=520))
            rendering.save(rendering.contact_sheet(tiles, [f"frame {i}" for i in shown],
                                                   max_side=640), target, "png")
            result.update(frames=count, frames_shown=shown)
        else:
            if count > 1:
                if not 0 <= args.frame < count:
                    raise CliError(f"--frame must be 0..{count - 1}", "invalid_frame")
                img.seek(args.frame)
            rendering.save(rendering.grid_preview(img), target, "png")
    return emit(result)


def cmd_discover(app, args):
    if args.action == "search":
        return emit(discover.search(" ".join(args.query), app.registry, app.cfg, app.policy,
                                    args.limit))
    if args.action == "imgflip":
        catalogue = discover.imgflip_catalogue(app.cfg, app.policy, refresh=args.refresh)
        memes = catalogue["memes"]
        if args.query:
            terms = set(re.findall(r"[a-z0-9]+", " ".join(args.query).lower()))
            memes = [m for m in memes if terms & set(re.findall(r"[a-z0-9]+", m["name"].lower()))]
        return emit({"ok": not catalogue["error"] or bool(memes), "fetched": catalogue["fetched"],
                     "stale": catalogue["stale"], "error": catalogue["error"],
                     "count": len(memes), "memes": memes,
                     "note": "names, sizes and box counts only; meanings need research"})
    if args.action == "page":
        if args.html:
            html = Path(args.html).expanduser().read_text(encoding="utf-8", errors="replace")
            return emit(discover.extract_images(html, args.url or "https://invalid.example/"))
        if not args.url:
            raise CliError("give a URL or --html FILE")
        return emit(discover.page_images(args.url, app.policy))
    # providers
    ok, reason = browser.available()
    return emit({"configured": app.cfg["discovery"]["providers"], "offline": app.policy.offline,
                 "script_side": {
                     "registry": {"available": True, "templates": len(app.registry.all())},
                     "imgflip": {"available": not app.policy.offline,
                                 "reason": "offline mode" if app.policy.offline else None},
                     "page": {"available": not app.policy.offline},
                     "browser": {"available": ok and not app.policy.offline,
                                 "reason": None if ok else reason}},
                 "claude_side": "WebSearch, WebFetch and browser tools depend on the session; "
                                "see references/discovery.md"})


def cmd_browse(app, args):
    out_dir = output.work_dir(app.session) / "browse"
    return emit(dict(browser.browse(args.url, app.policy, out_dir,
                                    screenshot=not args.no_screenshot), ok=True))


def cmd_setup(app, args):
    if args.component == "ffmpeg":
        found = media.backend(app.cfg)
        if found["kind"] == "none":
            try:
                found = media.setup(app.cfg)
            except media.MediaError as exc:
                raise CliError(str(exc), "setup_failed") from exc
        return emit({"ok": found["kind"] != "none", "ffmpeg": found})
    python = sys.executable
    uv = shutil.which("uv")
    install = ([uv, "pip", "install", "--quiet", "--python", python, "playwright>=1.45"] if uv
               else [python, "-m", "pip", "install", "--quiet", "playwright>=1.45"])
    for step in (install, [python, "-m", "playwright", "install", "chromium"]):
        done = subprocess.run(step, stdout=sys.stderr)
        if done.returncode:
            raise CliError(f"step failed: {' '.join(step)}", "setup_failed")
    return emit({"ok": True, "installed": "playwright with Chromium",
                 "environment": str(Path(python).parent.parent)})


def _brief(template: dict) -> dict:
    return {"id": template["id"], "name": template["name"],
            "type": template.get("composition_type"),
            "description": template.get("description"),
            "use_cases": template.get("use_cases"), "avoid": template.get("avoid"),
            "layouts": [f"{l['id']} ({l.get('status', 'provisional')})"
                        for l in template.get("layouts") or []],
            "cached": bool(template.get("cached_image")), "origin": template.get("origin")}


def _read_structured(ref: str):
    raw = sys.stdin.read() if ref == "-" else Path(ref).expanduser().read_text(encoding="utf-8")
    return yaml.safe_load(raw)


def cmd_registry(app, args):
    reg = app.registry
    if args.action == "list":
        items = reg.all()
        return emit({"count": len(items), "templates": [
            _brief(t) if not args.ids else t["id"] for t in items]})
    if args.action == "search":
        return emit({"query": " ".join(args.query), "results": [
            dict(_brief(t), score=t["score"]) for t in reg.search(" ".join(args.query), args.limit)]})
    if args.action == "show":
        template = reg.get(args.id)
        if not template:
            raise CliError(f"no template {args.id!r}", "unknown_template")
        return emit(template)
    if args.action == "add":
        entry = _read_structured(args.file)
        if not isinstance(entry, dict):
            raise CliError("a template entry is a mapping")
        result = reg.upsert(entry, origin="user" if args.user else "auto", force=args.force)
        return emit(dict(result, ok=True, file=str(reg.user_file)))
    if args.action == "set":
        result = reg.set_field(args.id, args.field, yaml.safe_load(args.value))
        return emit(dict(result, ok=True, provenance="user"))
    if args.action == "layout":
        template = reg.get(args.id)
        if not template:
            raise CliError(f"no template {args.id!r}", "unknown_template")
        layout = _read_structured(args.file)
        if args.status:
            layout["status"] = args.status
        if layout.get("status") == "validated":
            layout.setdefault("image_sha256", template.get("cached_image"))
            if not layout.get("image_sha256"):
                raise CliError("a validated layout is bound to an image; give image_sha256")
        result = reg.upsert({"id": template["id"], "layouts": [layout]},
                            origin="user" if args.user else "auto", force=args.force)
        return emit(dict(result, ok=True))
    if args.action == "remove":
        return emit({"ok": True, "removed": reg.remove(args.id)})
    if args.action == "refresh":
        template = reg.get(args.id)
        if not template:
            raise CliError(f"no template {args.id!r}", "unknown_template")
        return emit(dict(app.template_image(template, refresh=True), ok=True))
    return emit({"user_file": str(reg.user_file), "seed_file": str(reg.seed_file)})


def cmd_config(app, args):
    if args.action == "show":
        return emit(app.cfg)
    if args.action == "get":
        return emit({"key": args.key, "value": config.get(app.cfg, args.key)})
    if args.action == "set":
        try:
            path = config.set_user(args.key, yaml.safe_load(args.value))
        except (KeyError, ValueError) as exc:
            raise CliError(str(exc).strip("'\"")) from exc
        return emit({"ok": True, "key": args.key, "file": str(path)})
    return emit({"user_file": str(config.user_config_file()),
                 "defaults_file": str(config.DEFAULTS_FILE)})


def cmd_cache(app, args):
    if args.action == "list":
        items = app.cache.entries()
        return emit({"directory": str(app.cache.root), "count": len(items),
                     "megabytes": round(sum(i["bytes"] for i in items) / 1048576, 2),
                     "images": [{k: i.get(k) for k in ("sha256", "width", "height", "format", "url",
                                                        "origin", "retrieved")} for i in items]})
    if args.action == "prune":
        return emit({"ok": True, "removed": app.cache.prune()})
    return emit({"ok": True, "removed": app.cache.clear()})


def cmd_fonts(app, args):
    return emit(Fonts(app.cfg).available())


def cmd_context(app, args):
    ok, reason = browser.available()
    return emit({
        "engine_version": ENGINE_VERSION,
        "offline": app.policy.offline,
        "output_directory": str(Path(app.cfg["output"]["directory"]).expanduser()),
        "output_format": app.cfg["output"]["format"],
        "metadata_enabled": app.cfg["metadata"]["enabled"],
        "preferences": app.cfg["preferences"],
        "discovery": app.cfg["discovery"],
        "animation": app.cfg["animation"],
        "ffmpeg": media.backend(app.cfg),
        "ranking_weights": app.cfg["ranking_weights"],
        "recent_templates": _usage(app, _novelty_days(app))[:20],
        "playwright": {"available": ok, "detail": reason},
        "fonts": Fonts(app.cfg).available(),
        "registry_templates": len(app.registry.all()),
        "work_dir": str(output.work_dir(app.session)),
        "session": app.session or "default",
        "paths": {"config": str(paths.config_dir()), "data": str(paths.data_dir()),
                  "cache": str(paths.cache_dir()), "state": str(paths.state_dir())},
    })


# -- argument parsing ------------------------------------------------------
def build_parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    # SUPPRESS keeps a subcommand's defaults from overwriting a flag given before it.
    common.add_argument("--offline", action="store_true", default=argparse.SUPPRESS,
                        help="make no network requests")
    common.add_argument("--session", default=argparse.SUPPRESS,
                        help="session id for history, drafts and the work directory")
    parser = argparse.ArgumentParser(prog="meme.py", description=__doc__, parents=[common])
    sub = parser.add_subparsers(dest="command", required=True)

    def add(name, func, help_text):
        p = sub.add_parser(name, parents=[common], help=help_text)
        p.set_defaults(func=func)
        return p

    def plan_inputs(p):
        p.add_argument("plan", nargs="?", help="plan or sidecar JSON file, or - for stdin")
        p.add_argument("--template", help="registry template id, name or alias")
        p.add_argument("--image", help="cached hash, local path or URL")
        p.add_argument("--layout", help="generic layout or a layout id of the template")
        p.add_argument("--texts", help="JSON file mapping region names to captions (- for stdin)")
        p.add_argument("--text", action="append", metavar="REGION=TEXT",
                       help="one caption; prefer --texts for anything with quotes or symbols")

    add("context", cmd_context, "settings, capabilities and paths for this session")
    plan_inputs(add("plan", cmd_plan, "print the plan a render would use"))
    p = add("render", cmd_render, "render a meme and write it to the output directory")
    plan_inputs(p)
    for q in (p, add("regenerate", cmd_regenerate, "render again from a sidecar")):
        q.add_argument("--output", help="directory, or a new file path")
        q.add_argument("--replace", help="overwrite this existing file (explicit user request only)")
        q.add_argument("--format", choices=["png", "jpeg", "jpg", "gif", "webp", "mp4"])
        q.add_argument("--clip", metavar="START-END",
                       help="seconds of an animated source to keep, such as 1.5-4")
        q.add_argument("--animated", action="store_true",
                       help="keep the motion of an animated source (explicit user request only)")
        q.add_argument("--no-metadata", action="store_true", help="write no sidecar and no history")
        q.add_argument("--debug", action="store_true", help="also write an overlay of regions")
    sub.choices["regenerate"].add_argument("sidecar")
    add("last", cmd_last, "recent results of this session").add_argument(
        "--count", type=int, default=3)

    add("usage", cmd_usage, "how often each template was rendered recently").add_argument(
        "--days", type=int, help="window in days; default discovery.novelty_days")

    p = add("gallery", cmd_gallery, "open a local page showing results with copy buttons")
    p.add_argument("images", nargs="*", help="image files; default: this session's latest results")
    p.add_argument("--last", type=int, default=4, help="how many recent results to show")
    p.add_argument("--label", action="append", help="caption under an image, in order")
    p.add_argument("--title", default="Meme variants")
    p.add_argument("--out", help="where to write the HTML page")
    p.add_argument("--no-open", action="store_true", help="write the page without opening it")
    p.add_argument("--history", type=int, help="earlier results to show below the new ones; "
                                                "default: the viewer.history setting, 0 for none")
    p.add_argument("--browser", help="chrome, default, or a webbrowser name such as firefox; "
                                     "default: the viewer.browser setting")

    p = add("fetch", cmd_fetch, "download an image into the cache")
    p.add_argument("url", nargs="?")
    p.add_argument("--template", help="record the download against this template")
    p.add_argument("--page", help="page the image was found on")
    p.add_argument("--provider", help="where it was discovered, e.g. imgflip, knowyourmeme, web")
    p.add_argument("--refresh", action="store_true", help="download even when cached")
    p.add_argument("--browser", action="store_true", help="download through Playwright")
    add("import", cmd_import, "copy a local image into the cache").add_argument("path")
    add("inspect", cmd_inspect, "facts about an image").add_argument("image")
    p = add("grid", cmd_grid, "write a preview with a normalized coordinate grid")
    p.add_argument("image")
    p.add_argument("--out")
    p.add_argument("--frame", type=int)

    p = add("discover", cmd_discover, "script-side discovery")
    p.add_argument("action", choices=["search", "imgflip", "page", "providers"])
    p.add_argument("query", nargs="*")
    p.add_argument("--url")
    p.add_argument("--html", help="saved HTML file to read image candidates from")
    p.add_argument("--refresh", action="store_true")
    p.add_argument("--limit", type=int, default=12)
    p = add("browse", cmd_browse, "load a page in headless Chromium (optional provider)")
    p.add_argument("url")
    p.add_argument("--no-screenshot", action="store_true")
    add("setup", cmd_setup, "install an optional component").add_argument(
        "component", choices=["browser", "ffmpeg"])

    p = add("registry", cmd_registry, "inspect and edit the template registry")
    rsub = p.add_subparsers(dest="action", required=True)
    q = rsub.add_parser("list", parents=[common])
    q.add_argument("--ids", action="store_true")
    q = rsub.add_parser("search", parents=[common])
    q.add_argument("query", nargs="+")
    q.add_argument("--limit", type=int, default=8)
    rsub.add_parser("show", parents=[common]).add_argument("id")
    q = rsub.add_parser("add", parents=[common])
    q.add_argument("file", help="YAML or JSON template entry, or -")
    q.add_argument("--user", action="store_true", help="record as the user's explicit correction")
    q.add_argument("--force", action="store_true", help="overwrite user corrections (authorised only)")
    q = rsub.add_parser("set", parents=[common])
    q.add_argument("id")
    q.add_argument("field")
    q.add_argument("value", help="YAML value")
    q = rsub.add_parser("layout", parents=[common])
    q.add_argument("id")
    q.add_argument("file", help="YAML or JSON layout, or -")
    q.add_argument("--status", choices=["provisional", "validated"])
    q.add_argument("--user", action="store_true")
    q.add_argument("--force", action="store_true")
    rsub.add_parser("remove", parents=[common]).add_argument("id")
    rsub.add_parser("refresh", parents=[common]).add_argument("id")
    rsub.add_parser("path", parents=[common])

    p = add("config", cmd_config, "show or change settings")
    csub = p.add_subparsers(dest="action", required=True)
    csub.add_parser("show", parents=[common])
    csub.add_parser("path", parents=[common])
    csub.add_parser("get", parents=[common]).add_argument("key")
    q = csub.add_parser("set", parents=[common])
    q.add_argument("key")
    q.add_argument("value", help="YAML value")
    add("cache", cmd_cache, "image cache").add_argument("action", choices=["list", "prune", "clear"])
    add("fonts", cmd_fonts, "fonts available to each text style")
    return parser


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.func(App(args), args)
    except CliError as exc:
        return emit({"ok": False, "error": {"code": exc.code, "message": str(exc), **exc.extra}},
                    exc.status)
    except (FetchError, InvalidImage, RegistryError) as exc:
        code = re.sub(r"(?<=[a-z])(?=[A-Z])", "_", type(exc).__name__).lower()
        return emit({"ok": False, "error": {"code": code, "message": str(exc)}}, 1)
    except (OSError, ValueError) as exc:
        return emit({"ok": False, "error": {"code": type(exc).__name__, "message": str(exc)}}, 1)


if __name__ == "__main__":
    sys.exit(main())
