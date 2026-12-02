"""Integration tests against real services. Run with: pytest -m live"""
import pytest

pytestmark = pytest.mark.live


def test_imgflip_catalogue_live(cfg):
    from memelib import discover
    from memelib.download import Policy
    catalogue = discover.imgflip_catalogue(cfg, Policy.from_config(cfg), refresh=True)
    assert catalogue["error"] is None and len(catalogue["memes"]) >= 50
    assert {"imgflip_id", "name", "url", "width", "height", "box_count"} <= set(catalogue["memes"][0])


def test_seed_template_download_live(cli, tmp_path):
    status, entry = cli("fetch", "--template", "drake-hotline-bling")
    assert status == 0 and entry["width"] == 1200 and entry["format"] == "JPEG"
    status, result = cli("render", "--template", "drake", "--text", "reject=Reading the docs",
                         "--text", "prefer=Guessing", "--output", tmp_path)
    assert status == 0 and result["layout_status"] in {"validated", "provisional"}


def test_public_dns_and_tls_live(cfg):
    from memelib.download import Policy, fetch
    result = fetch("https://api.imgflip.com/get_memes", Policy.from_config(cfg))
    assert result.status == 200 and result.body.startswith(b"{")
