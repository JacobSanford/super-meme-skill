"""Shared fixtures. Every test runs against a private MEME_MAKER_HOME."""
import http.server
import io
import sys
import threading
from pathlib import Path

import pytest
from PIL import Image, ImageDraw

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))


@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch):
    root = tmp_path / "home"
    monkeypatch.setenv("MEME_MAKER_HOME", str(root))
    monkeypatch.delenv("MEME_MAKER_OFFLINE", raising=False)
    monkeypatch.delenv("CLAUDE_SESSION_ID", raising=False)
    return root


@pytest.fixture
def cfg():
    from memelib import config
    return config.load()


def make_image(width=800, height=600, colour=(70, 110, 160), fmt="PNG") -> bytes:
    """Synthetic picture with a few shapes, so resampling has detail to keep."""
    img = Image.new("RGB", (width, height), colour)
    pen = ImageDraw.Draw(img)
    pen.rectangle((width * 0.1, height * 0.2, width * 0.4, height * 0.8), fill=(200, 60, 60))
    pen.ellipse((width * 0.55, height * 0.25, width * 0.9, height * 0.75), fill=(240, 220, 90))
    buffer = io.BytesIO()
    img.save(buffer, fmt)
    return buffer.getvalue()


@pytest.fixture
def image_file(tmp_path):
    def build(name="source.png", **kwargs):
        path = tmp_path / name
        path.write_bytes(make_image(**kwargs))
        return path
    return build


@pytest.fixture
def cached(cfg, image_file):
    """Cache entry for a synthetic image."""
    from memelib.cache import ImageCache

    def build(**kwargs):
        return ImageCache(cfg).import_file(image_file(**kwargs))
    return build


@pytest.fixture
def server():
    """Local HTTP server. routes maps a path to (status, headers, body) or a callable."""
    routes, hits = {}, []

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            hits.append(self.path)
            route = routes.get(self.path, (404, {}, b"missing"))
            if callable(route):
                route = route(len([h for h in hits if h == self.path]))
            status, headers, body = route
            self.send_response(status)
            for key, value in headers.items():
                self.send_header(key, value)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    httpd.routes, httpd.hits = routes, hits
    httpd.base = f"http://127.0.0.1:{httpd.server_address[1]}"
    yield httpd
    httpd.shutdown()
    httpd.server_close()


@pytest.fixture
def local_policy(monkeypatch):
    """Policy that may reach the loopback test server, with instant retries."""
    from memelib import download
    monkeypatch.setattr(download, "_sleep", lambda seconds: None)
    return download.Policy(timeout=5, retries=2, ip_check=lambda ip: ip.is_loopback)


@pytest.fixture
def cli(capsys):
    """Run the command line in-process; returns (exit status, parsed JSON)."""
    import json

    import meme

    def run(*argv):
        capsys.readouterr()
        status = meme.main([str(a) for a in argv])
        return status, json.loads(capsys.readouterr().out)
    return run
