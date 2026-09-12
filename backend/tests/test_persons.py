"""Body photos: serving them, replacing them, and deleting them.

The image and delete routes had no coverage at all, and delete is the one with
teeth -- an outfit can be pointing at the photo being removed.
"""

from __future__ import annotations

import json

from PIL import Image

from conftest import make_photo
from digicloset.storage import Storage
from helpers import ready_item


def add_person(client, name="me.jpg", data=None):
    payload = make_photo(size=(600, 1000)) if data is None else data
    return client.post("/api/persons", files={"file": (name, payload, "image/jpeg")})


# --- upload ----------------------------------------------------------------


def test_first_photo_becomes_the_default(auth_client):
    first = add_person(auth_client).json()
    second = add_person(auth_client, "other.jpg").json()

    assert first["is_default"] is True
    assert second["is_default"] is False
    # Named by position, so two photos are distinguishable before renaming.
    assert first["name"] == "Photo 1"
    assert second["name"] == "Photo 2"


def test_a_non_image_is_rejected_and_leaves_nothing_behind(auth_client, settings):
    resp = auth_client.post(
        "/api/persons", files={"file": ("notes.txt", b"not a photo at all", "text/plain")}
    )

    assert resp.status_code == 422
    assert auth_client.get("/api/persons").json() == []
    # The staging directory is torn down too, not left as an orphan.
    users = settings.data_dir / "users"
    assert not any(users.rglob("upload.part"))


def test_renaming_a_photo(auth_client):
    person = add_person(auth_client).json()

    resp = auth_client.patch(f"/api/persons/{person['id']}", json={"name": "Beach trip"})

    assert resp.status_code == 200
    assert resp.json()["name"] == "Beach trip"


def test_an_empty_name_keeps_the_old_one(auth_client):
    person = add_person(auth_client).json()

    resp = auth_client.patch(f"/api/persons/{person['id']}", json={"name": ""})

    assert resp.json()["name"] == "Photo 1"


# --- image delivery --------------------------------------------------------


def test_the_photo_can_be_fetched_back(auth_client):
    person = add_person(auth_client).json()

    resp = auth_client.get(f"/api/persons/{person['id']}/image")

    assert resp.status_code == 200
    assert resp.headers["content-type"] == "image/jpeg"
    assert len(resp.content) > 0
    # Private: it is a photograph of the user, so no shared cache may hold it.
    assert resp.headers["cache-control"] == "private, max-age=86400"


def test_a_missing_file_on_disk_is_a_404_not_a_crash(auth_client, settings):
    person = add_person(auth_client).json()
    storage = Storage(settings.data_dir)
    storage.remove_tree(storage.person_dir(auth_client.user_id, person["id"]))

    resp = auth_client.get(f"/api/persons/{person['id']}/image")

    assert resp.status_code == 404


def test_another_users_photo_is_not_reachable(auth_client):
    person = add_person(auth_client).json()
    auth_client.post("/api/auth/logout")
    auth_client.post(
        "/api/auth/register",
        json={"email": "someone@example.com", "password": "correct-horse-battery"},
    )

    assert auth_client.get(f"/api/persons/{person['id']}/image").status_code == 404
    assert auth_client.patch(f"/api/persons/{person['id']}", json={"name": "x"}).status_code == 404
    assert auth_client.delete(f"/api/persons/{person['id']}").status_code == 404


# --- deletion --------------------------------------------------------------


def test_deleting_a_photo_removes_its_files(auth_client, settings):
    person = add_person(auth_client).json()
    storage = Storage(settings.data_dir)
    person_dir = storage.person_dir(auth_client.user_id, person["id"])
    assert person_dir.is_dir()

    resp = auth_client.delete(f"/api/persons/{person['id']}")

    assert resp.status_code == 204
    assert auth_client.get("/api/persons").json() == []
    assert not person_dir.exists()


def test_deleting_a_photo_leaves_the_outfits_that_used_it(auth_client, drain):
    """The garments are still a valid outfit; only the backdrop is gone.

    The row is kept and its photo reference nulled (ON DELETE SET NULL), which
    is what lets the builder reopen it as a flat lay rather than 404.
    """
    person = add_person(auth_client).json()
    top = ready_item(auth_client, drain, "top")
    outfit = auth_client.post(
        "/api/outfits",
        json={
            "name": "Friday",
            "person_photo_id": person["id"],
            "items": [{"item_id": top}],
        },
    ).json()

    auth_client.delete(f"/api/persons/{person['id']}")

    after = auth_client.get(f"/api/outfits/{outfit['id']}")
    assert after.status_code == 200
    assert after.json()["person_photo_id"] is None
    assert [i["item_id"] for i in after.json()["items"]] == [top]


def test_an_unknown_photo_is_a_404(auth_client):
    unknown = "00000000-0000-4000-8000-000000000000"

    assert auth_client.get(f"/api/persons/{unknown}/image").status_code == 404
    assert auth_client.patch(f"/api/persons/{unknown}", json={"name": "x"}).status_code == 404
    assert auth_client.delete(f"/api/persons/{unknown}").status_code == 404


# --- segmentation ----------------------------------------------------------
#
# One background-removal pass at upload replaces what the user used to do by
# hand: ten tapped body points per photo.


def test_uploading_segments_the_photo(auth_client, drain, settings):
    person = add_person(auth_client).json()
    # Not segmented yet -- the job is queued, not awaited.
    assert person["segmented"] is False
    drain()

    row = auth_client.app_state.db.one("SELECT * FROM person_photos WHERE id = ?", (person["id"],))
    box = json.loads(row["body_box_json"])
    assert len(box) == 4
    # make_photo puts its subject in the middle half of the frame.
    assert 0.2 < box[0] < 0.3 and 0.7 < box[2] < 0.8
    assert all(0.0 <= v <= 1.0 for v in box)

    cutout = Storage(settings.data_dir).abs_path(row["cutout_path"])
    assert cutout.is_file()
    assert Image.open(cutout).mode == "RGBA"

    assert auth_client.get("/api/persons").json()[0]["segmented"] is True


def test_a_photo_that_will_not_segment_is_still_usable(auth_client, drain, fake_provider):
    """A blank wall yields no person. That is not an upload failure."""
    fake_provider.works = False
    resp = add_person(auth_client)
    assert resp.status_code == 201
    drain()

    row = auth_client.app_state.db.one(
        "SELECT * FROM person_photos WHERE id = ?", (resp.json()["id"],)
    )
    assert row["body_box_json"] is None
    assert row["cutout_path"] is None
    # Still listed, still servable: it just goes to the model whole.
    assert auth_client.get("/api/persons").json()[0]["segmented"] is False
    assert auth_client.get(f"/api/persons/{resp.json()['id']}/image").status_code == 200


def test_an_empty_photo_is_not_mistaken_for_a_person(auth_client, drain):
    """A flat image segments to nothing; recording a whole-frame box would aim
    the try-on at the room."""
    blank = make_photo(size=(600, 1000), bg=(255, 255, 255), fg=(255, 255, 255))
    person = add_person(auth_client, data=blank).json()
    drain()

    row = auth_client.app_state.db.one("SELECT * FROM person_photos WHERE id = ?", (person["id"],))
    assert row["body_box_json"] is None


def test_background_removal_is_chosen_at_upload(auth_client):
    off = add_person(auth_client).json()
    assert off["background_removed"] is False

    on = auth_client.post(
        "/api/persons",
        files={"file": ("me.jpg", make_photo(size=(600, 1000)), "image/jpeg")},
        data={"remove_background": "true"},
    ).json()
    assert on["background_removed"] is True


def test_toggling_background_removal_does_not_resegment(auth_client, drain, fake_provider):
    person = add_person(auth_client).json()
    drain()
    calls = fake_provider.calls

    flipped = auth_client.patch(
        f"/api/persons/{person['id']}", json={"background_removed": True}
    ).json()
    drain()

    assert flipped["background_removed"] is True
    # Both variants come from the one pass already done, so this is metadata.
    assert fake_provider.calls == calls
    assert flipped["segmented"] is True
