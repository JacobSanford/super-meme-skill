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
from .cache import InvalidImage, sniff
from .fsutil import atomic_write_text, slugify

_MIME = {"PNG": "image/png", "JPEG": "image/jpeg", "WEBP": "image/webp", "GIF": "image/gif"}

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
  figure { margin: 0; background: var(--card); border: 1px solid var(--line);
           border-radius: 10px; overflow: hidden; display: flex; flex-direction: column; }
  figure:focus-within, figure.done { border-color: var(--accent); }
  .shot { background: repeating-conic-gradient(#0000 0 25%, #8882 0 50%) 0 0 / 16px 16px;
          display: flex; align-items: center; justify-content: center; cursor: pointer; }
  img { display: block; max-width: 100%; max-height: 62vh; }
  figcaption { padding: 10px 12px 12px; display: flex; flex-direction: column; gap: 8px; }
  .label { font-weight: 600; }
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
<p class="hint">Click an image or press <kbd>1</kbd>-<kbd>__COUNT__</kbd> to copy it to the clipboard.</p>
<div class="grid">
__CARDS__
</div>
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
  document.querySelectorAll('figure img').forEach((img, i) => {
    const prepare = () => pngBlob(img).then(b => { blobs[i] = b; }).catch(() => {});
    if (img.complete && img.naturalWidth) prepare(); else img.addEventListener('load', prepare);
  });
});
async function copyImage(index) {
  const card = document.getElementById('card-' + index);
  if (!card) return;
  try {
    if (!navigator.clipboard || !window.ClipboardItem) throw new Error('unsupported');
    const blob = blobs[index] || await pngBlob(card.querySelector('img'));
    await navigator.clipboard.write([new ClipboardItem({'image/png': blob})]);
    say(card, 'Image copied');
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
  if (n >= 1 && n <= items.length) copyImage(n - 1);
});
</script>
</body>
</html>
"""

_CARD = """<figure id="card-{i}">
  <div class="shot" onclick="copyImage({i})" title="Click to copy"><img src="{src}" alt="{alt}"></div>
  <figcaption>
    <div class="label">{n}. {label}</div>
    <div class="path">{path}</div>
    <div class="row">
      <button class="primary" onclick="copyImage({i})">Copy image</button>
      <button onclick="copyPath({i})">Copy path</button>
      <a class="btn" href="{src}" download="{filename}">Save as</a>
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


def build(images: list[Path], labels: list[str] | None = None, title: str = "Meme variants",
          session: str | None = None, out: Path | None = None) -> Path:
    """Write the gallery page and return its path."""
    if not images:
        raise InvalidImage("a gallery needs at least one image")
    cards, data = [], []
    for i, raw in enumerate(images):
        image = Path(raw).expanduser().resolve()
        try:
            blob = image.read_bytes()
        except OSError as exc:
            raise InvalidImage(f"cannot read {image}: {exc}") from exc
        fmt = sniff(blob)
        if fmt is None:
            raise InvalidImage(f"{image} is not a JPEG, PNG, GIF or WebP image")
        label = labels[i] if labels and i < len(labels) and labels[i] else _label_for(image)
        src = f"data:{_MIME[fmt]};base64,{base64.b64encode(blob).decode('ascii')}"
        cards.append(_CARD.format(i=i, n=i + 1, src=src, alt=html.escape(label, quote=True),
                                  label=html.escape(label), path=html.escape(str(image)),
                                  filename=html.escape(image.name, quote=True)))
        data.append({"path": str(image)})
    page = (_PAGE.replace("__TITLE__", html.escape(title))
            .replace("__COUNT__", str(len(images)))
            .replace("__CARDS__", "\n".join(cards))
            .replace("__DATA__", json.dumps(data).replace("</", "<\\/")))
    if out is None:
        stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
        out = paths.state_dir() / "galleries" / f"{slugify(session or 'default', 40, 'default')}-{stamp}.html"
    atomic_write_text(Path(out), page)
    return Path(out)


def open_in_browser(page: Path) -> bool:
    import webbrowser
    try:
        return bool(webbrowser.open(page.resolve().as_uri()))
    except Exception:  # no browser, headless session
        return False
