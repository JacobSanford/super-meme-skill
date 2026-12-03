"""ffmpeg backend: video sources, clips, MP4 output and the Docker invocation."""
import json
import os
import stat
import sys

import pytest
from PIL import Image, ImageDraw

from memelib import media
from memelib import plan as planner
from memelib import render as rendering
from memelib import validate
from memelib.cache import ImageCache, InvalidImage


def moving_frames(count=30, size=(320, 200)):
    frames = []
    for i in range(count):
        img = Image.new("RGB", size, (40, 90, 160))
        ImageDraw.Draw(img).rectangle((10 + 8 * i, 60, 60 + 8 * i, 140), fill=(240, 220, 90))
        frames.append(img)
    return frames


@pytest.fixture
def ffmpeg(cfg):
    """Skip unless an ffmpeg backend serves this machine."""
    media._backend_cache.clear()
    found = media.backend(cfg)
    if found["kind"] == "none":
        pytest.skip("no ffmpeg backend")
    return found


@pytest.fixture
def video(cfg, ffmpeg, tmp_path):
    """A two-second MP4 at 15 frames per second, in the cache."""
    path = tmp_path / "clip.mp4"
    path.write_bytes(media.encode(cfg, moving_frames(), 1000 / 15, 0, "mp4"))
    return ImageCache(cfg).import_file(path)


def plan_for(entry, **source):
    spec = dict(planner.GENERIC_LAYOUTS["macro"], id="macro")
    plan = planner.build_plan(entry, {"top": "still here", "bottom": "every frame"}, spec)
    plan["source"].update(source)
    plan["output"] = {"animated": True}
    return plan


def test_signatures():
    assert media.sniff_video(b"\x00\x00\x00\x20ftypisom" + b"\x00" * 8) == "MP4"
    assert media.sniff_video(b"\x1a\x45\xdf\xa3" + b"\x00" * 12) == "WEBM"
    assert media.sniff_video(b"GIF89a" + b"\x00" * 10) is None


def test_video_ingest_records_facts(video):
    assert video["format"] == "MP4" and video["video"] and video["animated"]
    assert (video["width"], video["height"]) == (320, 200)
    assert 1.9 <= video["duration"] <= 2.1 and len(video["dhash"]) == 16


def test_video_renders_to_gif_and_mp4(cfg, video, tmp_path):
    renderer = rendering.Renderer(cfg)
    frames, report = renderer.render_animation(plan_for(video), video["path"])
    motion = report["animation"]
    assert len(frames) == 30 and set(motion["durations_ms"]) == {67}
    assert motion["decoder"].startswith("ffmpeg")
    assert not validate.check_layout(report, cfg)["errors"]
    gif = media.encode(cfg, frames, 67, 0, "gif")
    assert gif == media.encode(cfg, frames, 67, 0, "gif")  # stable bytes
    out = tmp_path / "out.gif"
    out.write_bytes(gif)
    assert validate.check_output(out, 320, 200, 30) == []
    mp4 = tmp_path / "out.mp4"
    mp4.write_bytes(media.encode(cfg, frames, 67, 0, "mp4"))
    facts = media.probe(cfg, mp4, "MP4", count_frames=True)
    assert (facts["width"], facts["height"], facts["frames"]) == (320, 200, 30)


def test_clip_and_length_limit(cfg, video):
    renderer = rendering.Renderer(cfg)
    frames, _ = renderer.render_animation(
        plan_for(video, clip={"start": 0.5, "end": 1.5}), video["path"])
    assert 14 <= len(frames) <= 16
    short = dict(cfg, animation=dict(cfg["animation"], max_seconds=1))
    with pytest.raises(rendering.RenderError) as caught:
        rendering.Renderer(short).render_animation(plan_for(video), video["path"])
    assert caught.value.code == "animation_too_large" and "--clip" in str(caught.value)
    with pytest.raises(rendering.RenderError) as caught:
        renderer.render_animation(plan_for(video, clip={"start": 5}), video["path"])
    assert caught.value.code == "invalid_plan"


def test_video_still_frame(cfg, video):
    renderer = rendering.Renderer(cfg)
    plan = plan_for(video)
    del plan["output"]
    with pytest.raises(rendering.RenderError) as caught:
        renderer.render(plan, video["path"])
    assert caught.value.code == "animated_source"
    plan["source"]["frame"] = 10
    image, _ = renderer.render(plan, video["path"])
    assert image.width >= 320


def test_gif_clip_in_pillow(cfg, tmp_path):
    frames = moving_frames(10)
    path = tmp_path / "anim.gif"
    frames[0].save(path, save_all=True, append_images=frames[1:], duration=100, loop=0)
    entry = ImageCache(cfg).import_file(path)
    none = dict(cfg, animation=dict(cfg["animation"], backend="none"))
    out, report = rendering.Renderer(none).render_animation(
        plan_for(entry, clip={"start": 0.2, "end": 0.6}), entry["path"])
    assert len(out) == 4 and report["animation"]["decoder"] == "pillow"


def test_without_backend_video_is_refused(cfg, video, tmp_path):
    none = dict(cfg, animation=dict(cfg["animation"], backend="none"))
    media._backend_cache.clear()
    assert media.backend(none)["kind"] == "none"
    copy = tmp_path / "again.mp4"
    copy.write_bytes(open(video["path"], "rb").read() + b"\x00")  # new hash
    with pytest.raises(InvalidImage) as caught:
        ImageCache(none).import_file(copy)
    assert "ffmpeg" in str(caught.value)
    with pytest.raises(media.MediaError):
        media.encode(none, moving_frames(2), 67, 0, "mp4")


def test_docker_invocation_is_confined(cfg, tmp_path, monkeypatch):
    """A stub docker records its arguments; no container runs."""
    log = tmp_path / "calls.jsonl"
    stub = tmp_path / "bin" / "docker"
    stub.parent.mkdir()
    stub.write_text(
        f"#!{sys.executable}\n"
        "import json, sys\n"
        f"open({str(log)!r}, 'a').write(json.dumps(sys.argv[1:]) + '\\n')\n"
        "if '-version' in sys.argv: print('ffmpeg version 9.9-stub Copyright')\n"
        "if '-of' in sys.argv: print(json.dumps({'streams': [{'width': 64, 'height': 48,"
        " 'avg_frame_rate': '15/1', 'duration': '2.0', 'nb_frames': '30'}]}))\n")
    stub.chmod(stub.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("PATH", str(stub.parent))
    forced = dict(cfg, animation=dict(cfg["animation"], backend="docker"))
    media._backend_cache.clear()
    found = media.backend(forced)
    assert found["kind"] == "docker" and found["version"] == "9.9-stub"
    source = tmp_path / "in.mp4"
    source.write_bytes(b"x")
    assert media.probe(forced, source, "MP4")["frames"] == 30
    call = json.loads(log.read_text().splitlines()[-1])
    image = cfg["animation"]["docker_image"]
    assert "@sha256:" in image and image in call
    for flag in ("--rm", "--read-only", "no-new-privileges"):
        assert flag in call
    assert call[call.index("--network") + 1] == "none"
    assert call[call.index("--cap-drop") + 1] == "ALL"
    assert call[call.index("--entrypoint") + 1] == "/ffprobe"
    assert f"{source.resolve()}:/in/src:ro" in call and "/in/src" in call[call.index(image):]
    if hasattr(os, "getuid"):
        assert call[call.index("--user") + 1] == f"{os.getuid()}:{os.getgid()}"
    media._backend_cache.clear()


def test_page_extraction_lists_video_candidates():
    from memelib.discover import extract_images
    html = ('<meta property="og:video" content="https://media.example/a.mp4">'
            '<video><source src="/clips/b.webm" type="video/webm"></video>'
            '<a href="/c.gif">gif</a><img src="/d.png">')
    found = {(i["url"], i["kind"]) for i in extract_images(html, "https://example.org/x")["images"]}
    assert ("https://media.example/a.mp4", "video") in found
    assert ("https://example.org/clips/b.webm", "video") in found
    assert ("https://example.org/c.gif", "link") in found
