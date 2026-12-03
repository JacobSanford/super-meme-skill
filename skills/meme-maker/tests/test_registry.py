import pytest

from memelib.registry import Registry, RegistryError, pick_layout


def entry(**extra):
    base = {"id": "office-plant", "name": "Office Plant", "aliases": ["Sad Ficus"],
            "description": "A neglected plant in a meeting room.",
            "use_cases": ["quiet neglect"], "humour": ["resignation"],
            "composition_type": "reaction", "license": "unknown",
            "sources": {"image_url": "https://img.example/plant.jpg", "provider": "web"}}
    base.update(extra)
    return base


def test_seed_registry_is_valid_and_varied():
    from memelib.validate import schema_errors
    reg = Registry()
    templates = reg.all()
    assert 15 <= len(templates) <= 40
    for template in templates:
        clean = {k: v for k, v in template.items() if k not in {"origin", "_provenance"}}
        assert schema_errors(clean, "template.schema.json") == [], template["id"]
        assert template["license"] == "unknown" and template["avoid"]
    types = {t["composition_type"] for t in templates}
    assert {"macro", "reaction", "comparison", "multi-panel", "labels", "comic"} <= types
    for template in templates:
        for layout in template.get("layouts") or []:
            assert layout.get("status") != "validated" or layout.get("image_sha256")


def test_registry_persists_across_instances():
    Registry().upsert(entry())
    again = Registry()
    found = again.get("office-plant")
    assert found["name"] == "Office Plant" and found["origin"] == "user"
    assert again.get("Sad Ficus")["id"] == "office-plant"
    assert again.user_file.is_file()
    assert "credential" not in again.user_file.read_text().lower()


def test_user_corrections_survive_automatic_updates():
    reg = Registry()
    reg.upsert(entry())
    reg.set_field("office-plant", "description", "Corrected by the user.")
    result = Registry().upsert(entry(description="Inferred text", era="2024"), origin="auto")
    assert result["skipped"] == ["description"]
    found = Registry().get("office-plant")
    assert found["description"] == "Corrected by the user." and found["era"] == "2024"
    Registry().upsert(entry(description="Forced"), origin="auto", force=True)
    assert Registry().get("office-plant")["description"] == "Forced"


def test_seed_entries_can_be_corrected_and_removed():
    reg = Registry()
    reg.set_field("drake-hotline-bling", "tone", ["dry"])
    found = Registry().get("drake")
    assert found["tone"] == ["dry"] and found["origin"] == "seed+user"
    assert found["layouts"], "untouched seed fields remain"
    assert Registry().remove("Drake") == "drake-hotline-bling"
    assert Registry().get("drake-hotline-bling") is None
    Registry().upsert({"id": "drake-hotline-bling", "notes": "restored"})
    assert Registry().get("drake-hotline-bling")["notes"] == "restored"


def test_user_layout_is_protected_and_merged_with_seed_layouts():
    layout = {"id": "default", "status": "provisional", "aspect_ratio": 1.0,
              "regions": {"reject": {"x": 0.5, "y": 0, "w": 0.5, "h": 0.5}}}
    Registry().upsert({"id": "drake-hotline-bling", "layouts": [layout]}, origin="user")
    auto = dict(layout, regions={"reject": {"x": 0.6, "y": 0, "w": 0.4, "h": 0.5}})
    result = Registry().upsert({"id": "drake-hotline-bling", "layouts": [auto]})
    assert result["skipped"] == ["layouts.default"]
    assert Registry().get("drake")["layouts"][0]["regions"]["reject"]["x"] == 0.5


def test_invalid_entries_are_rejected():
    with pytest.raises(RegistryError):
        Registry().upsert({"id": "Bad Id", "name": "x"})
    with pytest.raises(RegistryError):
        Registry().upsert({"id": "ok-id", "name": "x", "composition_type": "hologram"})
    with pytest.raises(RegistryError):
        Registry().set_field("no-such-template", "tone", ["x"])


def test_search_ranks_by_meaning_fields():
    reg = Registry()
    assert reg.search("pretending crisis under control")[0]["id"] == "this-is-fine"
    assert reg.search("plan flaw noticed too late")[0]["id"] == "grus-plan"
    assert reg.search("zzzz qqqq") == []


def test_layouts_bind_to_hash_or_shape():
    template = Registry().get("drake-hotline-bling")
    sha = template["layouts"][0]["image_sha256"]
    exact = pick_layout(template, {"sha256": sha, "width": 1200, "height": 1200})
    assert exact["match"] == "hash" and exact["effective_status"] == "validated"
    other_crop = pick_layout(template, {"sha256": "0" * 64, "width": 717, "height": 717})
    assert other_crop["match"] == "aspect_ratio" and other_crop["effective_status"] == "provisional"
    assert pick_layout(template, {"sha256": "0" * 64, "width": 1200, "height": 700}) is None
