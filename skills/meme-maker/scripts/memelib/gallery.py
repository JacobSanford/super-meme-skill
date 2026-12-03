"""Local gallery page: rendered memes side by side, each with a copy button.

The page is one self-contained HTML file. Images are embedded as data URIs so
the copy button works from a file:// page, and nothing leaves the machine.
"""
from __future__ import annotations

import base64
import datetime as dt
import html
import json
from pathlib import Path

from . import paths
from PIL import Image

from .cache import InvalidImage, sniff
from .media import sniff_video
from .fsutil import atomic_write_text, slugify

_MIME = {"PNG": "image/png", "JPEG": "image/jpeg", "WEBP": "image/webp", "GIF": "image/gif",
         "MP4": "video/mp4", "WEBM": "video/webm"}

_PAGE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>__TITLE__</title>
<style>
  :root { --bg: #f4f4f2; --card: #ffffff; --ink: #1b1b1b; --muted: #666a70;
          --line: #d9d9d4; --accent: #1f5fd0; --ok: #1a7f3c; }
  @media (prefers-color-scheme: dark) {
    :root { --bg: #17181a; --card: #222427; --ink: #ececec; --muted: #9aa0a8;
            --line: #34373c; --accent: #7aa7ff; --ok: #5fce85; }
  }
  * { box-sizing: border-box; }
  body { margin: 0; padding: 20px 16px 40px; background: var(--bg); color: var(--ink);
         font: 15px/1.45 system-ui, -apple-system, "Segoe UI", sans-serif; }
  h1 { font-size: 18px; margin: 0 0 4px; }
  p.hint { margin: 0 0 18px; color: var(--muted); }
  kbd { border: 1px solid var(--line); border-radius: 4px; padding: 0 5px; font: inherit; }
  .grid { display: grid; gap: 16px; grid-template-columns: repeat(auto-fit, minmax(300px, 1fr)); }
  .grid.history { grid-template-columns: repeat(auto-fill, minmax(220px, 1fr)); }
  .grid.history img, .grid.history video { max-height: 30vh; }
  h2 { font-size: 16px; margin: 32px 0 12px; padding-top: 16px; border-top: 1px solid var(--line); }
  figure { margin: 0; background: var(--card); border: 1px solid var(--line);
           border-radius: 10px; overflow: hidden; display: flex; flex-direction: column; }
  figure:focus-within, figure.done { border-color: var(--accent); }
  .shot { background: repeating-conic-gradient(#0000 0 25%, #8882 0 50%) 0 0 / 16px 16px;
          display: flex; align-items: center; justify-content: center; cursor: pointer; }
  img, video { display: block; max-width: 100%; max-height: 62vh; }
  figcaption { padding: 10px 12px 12px; display: flex; flex-direction: column; gap: 8px; }
  .label { font-weight: 600; }
  .badge { margin-left: 8px; padding: 1px 7px; border: 1px solid var(--line); border-radius: 9px;
           font-size: 12px; font-weight: 500; color: var(--muted); }
  .path { color: var(--muted); font-size: 12.5px; word-break: break-all; }
  .row { display: flex; gap: 8px; flex-wrap: wrap; align-items: center; }
  button, a.btn { font: inherit; border-radius: 7px; padding: 6px 12px; cursor: pointer;
                  border: 1px solid var(--line); background: transparent; color: var(--ink);
                  text-decoration: none; }
  button.primary { background: var(--accent); border-color: var(--accent); color: #fff; }
  @media (prefers-color-scheme: dark) { button.primary { color: #10131a; } }
  .status { font-size: 13px; color: var(--ok); min-height: 1.2em; }
  .status.bad { color: #c8372d; }
</style>
</head>
<body>
<h1>__TITLE__</h1>
<p class="hint">Click an image or press <kbd>1</kbd>-<kbd>__COUNT__</kbd> to copy it to the clipboard.
A copied image has no file name, so apps label a pasted one "image.png"; drag the image out
of the page, or use Save as, to keep its file name. The clipboard holds a single frame, so
an animated image is copied as a still: drag it out of the page to keep the motion. A video
card copies its file path.</p>
<div class="grid">
__CARDS__
</div>
__HISTORY__
<script>
const items = __DATA__;
async function pngBlob(img) {
  const canvas = document.createElement('canvas');
  canvas.width = img.naturalWidth; canvas.height = img.naturalHeight;
  canvas.getContext('2d').drawImage(img, 0, 0);
  return new Promise((resolve, reject) =>
    canvas.toBlob(b => b ? resolve(b) : reject(new Error('encoding failed')), 'image/png'));
}
function say(card, text, bad) {
  const el = card.querySelector('.status');
  el.textContent = text; el.classList.toggle('bad', !!bad);
  document.querySelectorAll('figure').forEach(f => f.classList.toggle('done', f === card && !bad));
}
// PNG blobs are prepared at load time, so a click writes to the clipboard at once.
const blobs = [];
window.addEventListener('load', () => {
  // Each image is embedded once; the Save link reuses its data URI.
  document.querySelectorAll('figure').forEach(card => {
    const img = card.querySelector('img, video');
    card.querySelector('a.save').href = img.src;
    // Chrome turns DownloadURL into a file with this name when the image is dragged out.
    img.addEventListener('dragstart', e => {
      const type = img.src.slice(5, img.src.indexOf(';'));
      e.dataTransfer.setData('DownloadURL', type + ':' + img.dataset.filename + ':' + img.src);
    });
  });
  document.querySelectorAll('figure').forEach((card, i) => {
    const img = card.querySelector('img');
    if (!img) return;
    const prepare = () => pngBlob(img).then(b => { blobs[i] = b; }).catch(() => {});
    if (img.complete && img.naturalWidth) prepare(); else img.addEventListener('load', prepare);
  });
});
async function copyImage(index) {
  const card = document.getElementById('card-' + index);
  if (!card) return;
  if (items[index].video) return copyPath(index);
  try {
    if (!navigator.clipboard || !window.ClipboardItem) throw new Error('unsupported');
    const blob = blobs[index] || await pngBlob(card.querySelector('img'));
    await navigator.clipboard.write([new ClipboardItem({'image/png': blob})]);
    say(card, items[index].animated
      ? 'Still frame copied. Drag the image out of the page to keep the animation.'
      : 'Image copied');
  } catch (err) {
    say(card, 'This browser blocked the copy. Right-click the image and choose "Copy image".', true);
  }
}
async function copyPath(index) {
  const card = document.getElementById('card-' + index);
  try { await navigator.clipboard.writeText(items[index].path); say(card, 'Path copied'); }
  catch (err) { say(card, 'Could not copy the path; select it by hand.', true); }
}
document.addEventListener('keydown', e => {
  if (e.ctrlKey || e.metaKey || e.altKey) return;
  const n = parseInt(e.key, 10);
  if (n >= 1 && n <= __COUNT__) copyImage(n - 1);
});
</script>
</body>
</html>
"""

_IMG = '<img src="{src}" alt="{alt}" data-filename="{filename}">'
_VIDEO = ('<video src="{src}" aria-label="{alt}" data-filename="{filename}" autoplay loop muted '
          'playsinline draggable="true"></video>')

_CARD = """<figure id="card-{i}">
  <div class="shot" onclick="copyImage({i})" title="Click to copy, or drag out as a file">{media}</div>
  <figcaption>
    <div class="label">{label}{badge}</div>
    <div class="path">{path}</div>
    <div class="row">
      <button class="primary" onclick="copyImage({i})">{copy}</button>
      <button onclick="copyPath({i})">Copy path</button>
      <a class="btn save" download="{filename}">Save as</a>
    </div>
    <div class="status" role="status"></div>
  </figcaption>
</figure>"""


def _label_for(image: Path) -> str:
    """Template title from the sidecar when one sits beside the image."""
    sidecar = image.with_suffix(image.suffix + ".json")
    try:
        data = json.loads(sidecar.read_text(encoding="utf-8"))
        template = data.get("template_id")
        if template:
            return template.replace("-", " ").title()
    except (OSError, ValueError):
        pass
    return image.stem


def _card(i: int, raw: Path, label: str) -> tuple[str, dict]:
    image = Path(raw).expanduser().resolve()
    try:
        blob = image.read_bytes()
    except OSError as exc:
        raise InvalidImage(f"cannot read {image}: {exc}") from exc
    video = sniff_video(blob[:16])
    fmt = video or sniff(blob)
    if fmt is None:
        raise InvalidImage(f"{image} is not a JPEG, PNG, GIF, WebP, MP4 or WebM file")
    animated = bool(video)
    if fmt in ("GIF", "WEBP"):
        try:
            with Image.open(image) as probe:
                animated = getattr(probe, "n_frames", 1) > 1
        except Exception:  # an undecodable file still gets a card
            animated = False
    src = f"data:{_MIME[fmt]};base64,{base64.b64encode(blob).decode('ascii')}"
    alt, filename = html.escape(label, quote=True), html.escape(image.name, quote=True)
    shown = (_VIDEO if video else _IMG).format(src=src, alt=alt, filename=filename)
    card = _CARD.format(i=i, media=shown, label=html.escape(label),
                        path=html.escape(str(image)), filename=filename,
                        copy="Copy path" if video else
                        "Copy still frame" if animated else "Copy image",
                        badge='<span class="badge">animated</span>' if animated else "")
    return card, {"path": str(image), "animated": animated, "video": bool(video)}


def build(images: list[Path], labels: list[str] | None = None, title: str = "Meme variants",
          session: str | None = None, out: Path | None = None,
          history: list[Path] | None = None, keep: int = 20) -> Path:
    """Write the gallery page and return its path.

    `images` are this request's results, numbered for the keyboard shortcuts.
    `history` holds earlier results, shown below them newest first. Unreadable
    history files are skipped. Only the newest `keep` generated pages are kept.
    """
    if not images:
        raise InvalidImage("a gallery needs at least one image")
    cards, data = [], []
    for i, raw in enumerate(images):
        label = labels[i] if labels and i < len(labels) and labels[i] else _label_for(Path(raw))
        card, item = _card(i, raw, f"{i + 1}. {label}")
        cards.append(card)
        data.append(item)
    current = {Path(p).expanduser().resolve() for p in images}
    past = []
    for raw in history or []:
        if Path(raw).expanduser().resolve() in current:
            continue
        try:
            card, item = _card(len(data), raw, _label_for(Path(raw)))
        except InvalidImage:
            continue
        past.append(card)
        data.append(item)
    history_html = ("<h2>Earlier memes</h2>\n<div class=\"grid history\">\n"
                    + "\n".join(past) + "\n</div>") if past else ""
    page = (_PAGE.replace("__TITLE__", html.escape(title))
            .replace("__COUNT__", str(len(images)))
            .replace("__CARDS__", "\n".join(cards))
            .replace("__HISTORY__", history_html)
            .replace("__DATA__", json.dumps(data).replace("</", "<\\/")))
    if out is None:
        folder = paths.state_dir() / "galleries"
        while True:  # microseconds keep names unique and in creation order
            stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S-%f")
            out = folder / f"{slugify(session or 'default', 40, 'default')}-{stamp}.html"
            if not out.exists():
                break
        atomic_write_text(Path(out), page)
        _prune(folder, keep, Path(out))
        return Path(out)
    atomic_write_text(Path(out), page)
    return Path(out)


def _prune(folder: Path, keep: int, current: Path) -> None:
    """Delete generated pages beyond the newest `keep`; never the current one."""
    # The name ends in a YYYYmmdd-HHMMSS-ffffff stamp; it orders pages whose mtimes tie.
    pages = sorted(folder.glob("*.html"), key=lambda p: (p.stat().st_mtime_ns, p.stem[-22:]),
                   reverse=True)
    for old in pages[max(keep, 1):]:
        if old != current:
            old.unlink(missing_ok=True)


# webbrowser names that start Google Chrome or Chromium, tried in order.
_CHROME_NAMES = ("google-chrome", "chrome", "chromium", "chromium-browser")


def open_in_browser(page: Path, browser: str | None = "chrome") -> str | None:
    """Open the page in a new tab and return the browser used, or None.

    `browser` is "chrome" (Chrome or Chromium), "default" (the system default),
    or any name the webbrowser module knows, such as "firefox". When the
    requested browser cannot be started, the system default opens the page.
    """
    import webbrowser
    uri = page.resolve().as_uri()
    wanted = (browser or "default").strip().lower()
    names = _CHROME_NAMES if wanted == "chrome" else () if wanted == "default" else (wanted,)
    for name in names:
        try:
            if webbrowser.get(name).open_new_tab(uri):
                return name
        except Exception:  # not installed, or failed to start
            continue
    try:
        return "default" if webbrowser.open_new_tab(uri) else None
    except Exception:  # no browser, headless session
        return None
