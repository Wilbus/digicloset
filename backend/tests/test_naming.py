"""Auto-naming, and the rule that a typed name is never overwritten."""

from __future__ import annotations

import pytest

from conftest import make_photo
from digicloset.imaging.ingest import color_name
from test_items import upload


def test_auto_name_comes_from_colour_and_slot(auth_client, drain):
    upload(auth_client, data=make_photo(fg=(40, 90, 180)))
    drain()
    item_id = auth_client.get("/api/items?include_drafts=true").json()[0]["id"]

    named = auth_client.patch(f"/api/items/{item_id}", json={"category": "top"}).json()
    assert named["name"] == "Blue Top"
    assert named["name_source"] == "auto"


def test_auto_names_are_numbered_rather_than_silently_duplicated(auth_client, drain):
    for _ in range(3):
        upload(auth_client, data=make_photo(fg=(20, 20, 22)))
    drain()

    names = []
    for item in auth_client.get("/api/items?include_drafts=true").json():
        names.append(
            auth_client.patch(f"/api/items/{item['id']}", json={"category": "shoes"}).json()["name"]
        )
    assert sorted(names) == ["Black Shoes", "Black Shoes 2", "Black Shoes 3"]


def test_typed_name_is_authoritative_and_survives_processing(auth_client, drain):
    """The race the naive implementation loses: name typed while the cutout runs."""
    item_id = upload(auth_client).json()["id"]

    # Patch immediately -- background removal is still queued at this point.
    typed = auth_client.patch(
        f"/api/items/{item_id}", json={"category": "top", "name": "Dad's Oxford"}
    ).json()
    assert typed["name"] == "Dad's Oxford"
    assert typed["name_source"] == "user"

    drain()
    after = auth_client.get(f"/api/items/{item_id}").json()
    assert after["name"] == "Dad's Oxford"
    assert after["name_source"] == "user"
    assert after["dominant_hex"] is not None  # colour was still derived


def test_renaming_later_sticks(auth_client, drain):
    item_id = upload(auth_client).json()["id"]
    drain()
    auth_client.patch(f"/api/items/{item_id}", json={"category": "top"})

    renamed = auth_client.patch(f"/api/items/{item_id}", json={"name": "  Blue   Oxford  "}).json()
    assert renamed["name"] == "Blue Oxford"  # whitespace collapsed
    assert renamed["name_source"] == "user"

    # A later reprocess must not revert it.
    auth_client.post(f"/api/items/{item_id}/reprocess")
    drain()
    assert auth_client.get(f"/api/items/{item_id}").json()["name"] == "Blue Oxford"


def test_overlong_names_are_capped(auth_client, drain):
    item_id = upload(auth_client).json()["id"]
    drain()
    resp = auth_client.patch(f"/api/items/{item_id}", json={"category": "top", "name": "x" * 400})
    assert resp.status_code == 422


def test_whitespace_only_name_falls_back_to_an_auto_name(auth_client, drain):
    item_id = upload(auth_client).json()["id"]
    drain()
    resp = auth_client.patch(f"/api/items/{item_id}", json={"category": "hat", "name": "   "})
    assert resp.status_code == 200
    assert resp.json()["name_source"] == "auto"
    assert resp.json()["name"].endswith("Hat")


# --- colour matching -------------------------------------------------------
# These names are user-facing (they become item names), so the mapping is
# pinned. Hue must dominate: a slate blue is Navy, never Purple.


@pytest.mark.parametrize(
    ("rgb", "expected"),
    [
        ((18, 20, 24), "Black"),
        ((0, 0, 0), "Black"),
        ((60, 62, 66), "Charcoal"),
        ((150, 152, 156), "Grey"),
        ((245, 245, 243), "White"),
        ((238, 228, 205), "Cream"),
        ((34, 48, 92), "Navy"),
        ((66, 84, 132), "Navy"),
        ((52, 96, 186), "Blue"),
        ((140, 187, 226), "Light Blue"),
        ((108, 66, 150), "Purple"),
        ((190, 40, 40), "Red"),
        ((58, 132, 68), "Green"),
        ((226, 194, 64), "Yellow"),
        ((206, 185, 152), "Beige"),
        ((110, 78, 50), "Brown"),
        ((226, 152, 176), "Pink"),
    ],
)
def test_colour_names_match_what_a_person_would_say(rgb, expected):
    assert color_name(rgb) == expected
