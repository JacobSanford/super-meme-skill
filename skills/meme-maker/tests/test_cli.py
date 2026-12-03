import json
import socket
from pathlib import Path

import pytest

from memelib import fsutil


@pytest.fixture
def texts(tmp_path):
    def write(mapping, name="texts.json"):
        path = tmp_path / name
        path.write_text(json.dumps(mapping), encoding="utf-8")
        return path
    return write


def render(cli, image, texts_file, out, *extra, layout="macro"):
    return cli("render", "--image", image, "--layout", layout, "--texts", texts_file,
               "--output", out, *extra)


def test_render_writes_image_and_sidecar(cli, image_file, texts, tmp_path):
    out = tmp_path / "out"
    status, result = render(cli, image_file(), texts({"top": "it works", "bottom": "on my machine"}), out)
    assert status == 0 and result["ok"]
    image = Path(result["output"])
    assert image.parent == out and image.suffix == ".png" and image.stat().st_size > 1000
    sidecar = json.loads(Path(result["sidecar"]).read_text())
    for key in ("schema_version", "created", "engine", "template_id", "source", "plan",
                "render", "validation", "output"):
        assert key in sidecar
    assert sidecar["source"]["license"] == "unknown" and len(sidecar["source"]["sha256"]) == 64
    assert sidecar["output"]["sha256"] == result["output_sha256"]
    assert sidecar["render"]["layers"][0]["font_sha256"]


def test_verbatim_text_preservation(cli, image_file, texts, tmp_path):
    caption = 'He said "ship it"; cost: $5 & `rm -rf` — naïve, iPhone-style caSe!  ok'
    status, result = render(cli, image_file(), texts({"caption": caption}), tmp_path / "o",
                            layout="caption-above")
    assert status == 0
    sidecar = json.loads(Path(result["sidecar"]).read_text())
    assert sidecar["plan"]["layers"][0]["text"] == caption
    rendered = " ".join(result["layers"][0]["lines"])
    assert rendered.split() == caption.split()  # wrapping alone differs
    assert "$" not in Path(result["output"]).name and "`" not in Path(result["output"]).name


def test_duplicate_filenames_never_overwrite(cli, image_file, texts, tmp_path, monkeypatch):
    import datetime as real

    from memelib import output

    class FrozenClock(real.datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 1, 2, 3, 4, 5, tzinfo=tz)

    class FrozenModule:
        datetime, date = FrozenClock, real.date

    # Names carry the time to the second; a fixed clock makes all three collide.
    monkeypatch.setattr(output, "dt", FrozenModule)
    out, image, t = tmp_path / "o", image_file(), texts({"top": "same words"})
    first = render(cli, image, t, out)[1]["output"]
    original = Path(first).read_bytes()
    second = render(cli, image, t, out)[1]["output"]
    third = render(cli, image, t, out)[1]["output"]
    assert len({first, second, third}) == 3
    assert Path(first).read_bytes() == original and second.endswith("-2.png")
    status, result = render(cli, image, t, first)  # explicit existing file path
    assert status == 1 and "exists" in result["error"]["message"]
    status, result = cli("render", "--image", image, "--layout", "macro", "--texts", t,
                         "--replace", first)
    assert status == 0 and result["output"] == first


def test_overflow_writes_nothing_to_output(cli, cached, tmp_path):
    entry = cached()
    plan = {"schema_version": 1, "source": {"sha256": entry["sha256"]}, "layers": [
        {"id": "tiny", "text": "far too many words for this small box " * 8,
         "region": {"x": 0.1, "y": 0.1, "w": 0.15, "h": 0.05}}]}
    plan_file = tmp_path / "plan.json"
    plan_file.write_text(json.dumps(plan))
    out = tmp_path / "o"
    status, result = cli("render", plan_file, "--output", out)
    assert status == 2 and not result["ok"]
    assert result["errors"][0]["code"] == "text_overflow"
    assert not out.exists() or not list(out.iterdir())
    assert Path(result["draft"]).is_file()


def test_regeneration_reproduces_the_image(cli, image_file, texts, tmp_path):
    out = tmp_path / "o"
    first = render(cli, image_file(), texts({"top": "again", "bottom": "and again"}), out)[1]
    status, again = cli("regenerate", first["sidecar"], "--output", out)
    assert status == 0 and again["identical_to_original"] is True
    assert again["output"] != first["output"]
    assert Path(again["output"]).read_bytes() == Path(first["output"]).read_bytes()


def test_revision_from_sidecar_changes_one_caption(cli, image_file, texts, tmp_path):
    out = tmp_path / "o"
    first = render(cli, image_file(), texts({"top": "keep me", "bottom": "old"}), out)[1]
    plan = json.loads(Path(first["sidecar"]).read_text())["plan"]
    plan["layers"][1]["text"] = "new"
    revised = tmp_path / "revised.json"
    revised.write_text(json.dumps(plan))
    status, second = cli("render", revised, "--output", out)
    assert status == 0 and second["output"] != first["output"]
    assert [l["lines"] for l in second["layers"]] == [["KEEP ME"], ["NEW"]]
    assert Path(first["output"]).is_file()


def test_disabled_metadata_leaves_no_sidecar_or_history(cli, image_file, texts, tmp_path, home):
    out = tmp_path / "o"
    status, result = render(cli, image_file(), texts({"top": "private"}), out, "--no-metadata",
                            "--session", "s1")
    assert status == 0 and result["sidecar"] is None
    assert [p.suffix for p in out.iterdir()] == [".png"]
    assert cli("last", "--session", "s1")[1]["history"] == []
    assert "private" not in "".join(
        p.read_text(errors="ignore") for p in home.rglob("*.json") if "cache" not in p.parts)


def test_session_history_and_metadata_location(cli, image_file, texts, tmp_path, home):
    cli("config", "set", "metadata.location", "data")
    out = tmp_path / "o"
    result = render(cli, image_file(), texts({"top": "one"}), out, "--session", "abc")[1]
    assert Path(result["sidecar"]).parent == home / "data" / "sidecars"
    history = cli("last", "--session", "abc")[1]["history"]
    assert history[-1]["output"] == result["output"]
    assert cli("last", "--session", "other")[1]["history"] == []


def test_missing_template_image_is_reported(cli, tmp_path):
    plan = {"schema_version": 1, "source": {"sha256": "a" * 64}, "layers": []}
    plan_file = tmp_path / "plan.json"
    plan_file.write_text(json.dumps(plan))
    status, result = cli("render", plan_file, "--output", tmp_path / "o")
    assert status == 1 and result["error"]["code"] == "missing_source"
    status, result = cli("render", "--image", tmp_path / "absent.png", "--layout", "macro")
    assert status == 1 and not result["ok"]


def test_invalid_image_file_is_reported(cli, tmp_path):
    bogus = tmp_path / "bogus.png"
    bogus.write_text("not an image")
    status, result = cli("render", "--image", bogus, "--layout", "macro", "--text", "top=x")
    assert status == 1 and result["error"]["code"] == "invalid_image"


def test_offline_operation(cli, image_file, texts, tmp_path, monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError("network touched in offline mode")
    monkeypatch.setattr(socket, "create_connection", forbidden)
    monkeypatch.setattr(socket, "getaddrinfo", forbidden)
    from memelib import download
    monkeypatch.setattr(download, "_getaddrinfo", forbidden)
    status, result = cli("--offline", "discover", "search", "denial", "calm", "disaster")
    assert status == 0 and result["registry"][0]["id"] == "this-is-fine"
    assert result["unavailable"][0]["reason"] == "offline mode is on"
    status, result = cli("--offline", "fetch", "https://i.imgflip.com/30b1gx.jpg")
    assert status == 1 and result["error"]["code"] == "offline_error"
    status, result = cli("render", "--offline", "--template", "drake",
                         "--text", "reject=a", "--text", "prefer=b")
    assert status == 1 and "offline" in result["error"]["message"]
    status, result = render(cli, image_file(), texts({"top": "local"}), tmp_path / "o", "--offline")
    assert status == 0 and result["ok"]
    monkeypatch.setenv("MEME_MAKER_OFFLINE", "1")
    assert cli("context")[1]["offline"] is True


def test_template_render_with_cached_image_and_layout(cli, image_file, texts, tmp_path):
    cli("registry", "add", _template_file(tmp_path))
    status, result = cli("render", "--template", "test-pair", "--image",
                         image_file(width=1000, height=1000),
                         "--texts", texts({"reject": "tabs", "prefer": "spaces"}),
                         "--output", tmp_path / "o")
    assert status == 0 and result["layout_status"] == "provisional"
    assert [l["id"] for l in result["layers"]] == ["reject", "prefer"]
    status, result = cli("render", "--template", "test-pair", "--image",
                         image_file("wide.png", width=1600, height=500),
                         "--texts", texts({"reject": "a"}), "--output", tmp_path / "o")
    assert status == 1 and result["error"]["code"] == "no_layout"
    status, result = cli("render", "--template", "test-pair", "--image", image_file(),
                         "--layout", "macro", "--texts", texts({"nope": "x"}))
    assert status == 1 and "no region" in result["error"]["message"]


def _template_file(tmp_path):
    path = tmp_path / "template.json"
    path.write_text(json.dumps({
        "id": "test-pair", "name": "Test Pair", "composition_type": "comparison",
        "layouts": [{"id": "default", "aspect_ratio": 1.0, "order": ["reject", "prefer"],
                     "regions": {"reject": {"x": 0.52, "y": 0.03, "w": 0.46, "h": 0.44},
                                 "prefer": {"x": 0.52, "y": 0.53, "w": 0.46, "h": 0.44}}}]}))
    return path


def test_registry_commands(cli, tmp_path):
    assert cli("registry", "add", _template_file(tmp_path))[1]["ok"]
    assert cli("registry", "show", "Test Pair")[1]["origin"] == "user"
    assert cli("registry", "set", "test-pair", "tone", "[dry, flat]")[1]["provenance"] == "user"
    assert cli("registry", "show", "test-pair")[1]["tone"] == ["dry", "flat"]
    hits = cli("registry", "search", "test", "pair")[1]["results"]
    assert hits and hits[0]["id"] == "test-pair"
    layout = tmp_path / "layout.json"
    layout.write_text(json.dumps({"id": "default", "regions": {
        "only": {"x": 0, "y": 0, "w": 1, "h": 0.3}}}))
    status, result = cli("registry", "layout", "test-pair", layout, "--status", "validated")
    assert status == 1 and "bound to an image" in result["error"]["message"]
    assert cli("registry", "remove", "test-pair")[1]["removed"] == "test-pair"
    assert cli("registry", "show", "test-pair")[0] == 1


def test_config_set_and_overrides(cli):
    assert cli("config", "set", "preferences.tone", "deadpan")[0] == 0
    assert cli("context")[1]["preferences"]["tone"] == "deadpan"
    status, result = cli("config", "set", "no.such.key", "1")
    assert status == 1 and "unknown setting" in result["error"]["message"]


def test_grid_and_inspect_commands(cli, image_file):
    path = image_file()
    status, result = cli("grid", path)
    assert status == 0 and Path(result["grid"]).is_file() and result["aspect_ratio"] == 1.3333
    assert cli("inspect", path)[1]["width"] == 800


def test_jpeg_output_and_format_inference(cli, image_file, texts, tmp_path):
    t = texts({"top": "jpeg"})
    result = render(cli, image_file(), t, tmp_path / "o", "--format", "jpeg")[1]
    assert result["output"].endswith(".jpg") and result["format"] == "jpeg"
    target = tmp_path / "named" / "mine.jpg"
    assert render(cli, image_file(), t, target)[1]["output"] == str(target)


def test_slugs_and_reserved_names(tmp_path):
    assert fsutil.slugify("../../etc/passwd") == "etc-passwd"
    assert fsutil.slugify("CON") == "meme" and fsutil.slugify("") == "meme"
    assert fsutil.slugify("Übergröße — naïve!") == "ubergroe-naive"
    assert len(fsutil.slugify("word " * 50, 40)) <= 40
    first = fsutil.reserve_unique(tmp_path, "a", ".png")
    assert fsutil.reserve_unique(tmp_path, "a", ".png").name == "a-2.png" and first.name == "a.png"
    fsutil.atomic_write_text(tmp_path / "x.txt", "one")
    fsutil.atomic_write_text(tmp_path / "x.txt", "two")
    assert (tmp_path / "x.txt").read_text() == "two"
    assert [p.name for p in tmp_path.iterdir() if p.suffix == ".tmp"] == []


def test_gallery_page_embeds_images_and_escapes_text(cli, image_file, texts, tmp_path, monkeypatch):
    import webbrowser
    opened = []

    class Controller:
        def __init__(self, name):
            self.name = name

        def open_new_tab(self, url):
            opened.append((self.name, url))
            return True

    def fake_get(name):
        if name in ("chromium", "firefox"):
            return Controller(name)
        raise webbrowser.Error(name)

    monkeypatch.setattr(webbrowser, "get", fake_get)
    monkeypatch.setattr(webbrowser, "open_new_tab", Controller("default").open_new_tab)
    out = tmp_path / "o"
    files = [render(cli, image_file(), texts({"top": word}), out, "--session", "g")[1]["output"]
             for word in ("one", "two")]
    status, result = cli("gallery", "--session", "g", "--label", "<b>First</b> & co")
    assert status == 0 and result["images"] == files and result["opened"] is True
    # Chrome is the default; google-chrome is missing here, so Chromium opens the tab.
    assert result["browser"] == "chromium"
    assert opened == [("chromium", result["url"])] and result["url"].startswith("file://")
    assert cli("gallery", "--session", "g", "--browser", "firefox")[1]["browser"] == "firefox"
    assert cli("gallery", "--session", "g", "--browser", "lynx")[1]["browser"] == "default"
    del opened[1:]
    page = Path(result["page"]).read_text()
    assert page.count("data:image/png;base64,") == 2  # each image embedded once
    assert "Earlier memes" not in page  # both results are new, so no history
    assert "&lt;b&gt;First&lt;/b&gt; &amp; co" in page and "<b>First</b>" not in page
    assert "http://" not in page and "https://" not in page  # nothing loads from the network
    status, result = cli("gallery", files[0], "--no-open", "--out", tmp_path / "one.html")
    assert status == 0 and result["opened"] is False and len(opened) == 1
    assert result["history"] == [files[1]]  # earlier results go below the new one
    page = Path(result["page"]).read_text()
    assert "Earlier memes" in page and page.count("data:image/png;base64,") == 2
    assert page.index(Path(files[0]).name) < page.index("Earlier memes") < page.index(Path(files[1]).name)
    assert cli("gallery", files[0], "--no-open", "--history", "0")[1]["history"] == []
    bogus = tmp_path / "x.png"
    bogus.write_text("nope")
    assert cli("gallery", bogus, "--no-open")[0] == 1
    assert cli("gallery", "--session", "empty", "--no-open")[1]["error"]["code"] == "no_images"


def test_gallery_keeps_only_newest_pages(cli, image_file, texts, tmp_path):
    from memelib import gallery
    image = render(cli, image_file(), texts({"top": "one"}), tmp_path / "o", "--session", "p")[1]["output"]
    pages = [gallery.build([Path(image)], session="p", keep=2) for _ in range(4)]
    assert [p.exists() for p in pages] == [False, False, True, True]


def _gif(tmp_path, count=6):
    from PIL import Image
    frames = [Image.new("RGB", (320, 200), (30 * i, 90, 200 - 30 * i)) for i in range(count)]
    path = tmp_path / "moving.gif"
    frames[0].save(path, save_all=True, append_images=frames[1:], duration=[80, 120] * 3, loop=0)
    return path


def test_animated_render_regenerate_and_gallery(cli, image_file, texts, tmp_path):
    source = _gif(tmp_path)
    out = tmp_path / "out"
    words = texts({"top": "still here", "bottom": "every frame"})
    status, refused = render(cli, source, words, out)
    assert status == 2 and refused["errors"][0]["code"] == "animated_source"
    assert render(cli, image_file(), words, out, "--format", "gif")[1]["error"]["code"] \
        == "output_error"
    status, result = render(cli, source, words, out, "--animated")
    assert status == 0, result
    assert result["output"].endswith(".gif") and result["frames"] == 6
    assert result["duration_ms"] == 600 and result["encoder"] == "pillow"
    assert Path(result["preview"]).is_file() and result["preview_frames"] == [0, 1, 2, 3, 4, 5]
    sidecar = json.loads(Path(result["sidecar"]).read_text())
    assert sidecar["output"]["frames"] == 6 and sidecar["plan"]["output"]["animated"] is True
    status, again = cli("regenerate", result["sidecar"], "--output", out)
    assert status == 0 and again["identical_to_original"]
    status, webp = render(cli, source, words, out, "--animated", "--format", "webp")
    assert status == 0 and webp["output"].endswith(".webp")
    status, clipped = render(cli, source, words, out, "--animated", "--clip", "0.2-0.4")
    assert status == 0 and clipped["frames"] == 2
    assert render(cli, source, words, out, "--animated", "--clip", "x")[1]["error"]["code"] \
        == "invalid_clip"
    status, grid = cli("grid", source)
    assert status == 0 and grid["frames"] == 6 and grid["frames_shown"] == [0, 1, 2, 3, 4, 5]
    status, page = cli("gallery", result["output"], "--no-open")
    html = Path(page["page"]).read_text()
    assert 'class="badge">animated' in html and "Copy still frame" in html


def test_animated_flag_on_a_still_is_reported(cli, image_file, texts, tmp_path):
    status, result = render(cli, image_file(), texts({"top": "still here", "bottom": "every frame"}), tmp_path / "out", "--animated")
    assert status == 2 and result["errors"][0]["code"] == "static_source"


def test_usage_counts_each_output_once_within_the_window(cli, image_file, texts, tmp_path, home):
    out = tmp_path / "o"
    first = render(cli, image_file(), texts({"top": "one"}), out, "--session", "a")[1]
    render(cli, image_file(), texts({"top": "one, corrected"}), out, "--session", "a",
           "--replace", first["output"])
    render(cli, image_file(), texts({"top": "two"}), out, "--session", "b")
    session = home / "state" / "sessions" / "old.json"
    session.write_text(json.dumps({"history": [
        {"created": "2020-01-01T10:00:00+00:00", "output": "/gone/old.png",
         "template_id": "drake-hotline-bling"}]}))
    status, result = cli("usage", "--days", 30)
    assert status == 0
    assert [(t["uses"], t["template_id"][:6]) for t in result["templates"]] == [(2, "image:")]
    assert cli("context")[1]["recent_templates"] == result["templates"]
    assert cli("usage", "--days", 5000)[1]["templates"][-1]["template_id"] == "drake-hotline-bling"
