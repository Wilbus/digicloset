"""The two-phase upload lifecycle, triage, and image delivery."""

from __future__ import annotations

import io

import pytest
from PIL import Image

from conftest import make_photo
from digicloset.imaging.bg_removal import ProviderChain
from digicloset.storage import Storage
from helpers import upload

# --- phase 1 ---------------------------------------------------------------


def test_upload_creates_a_draft_hidden_from_the_closet(auth_client, drain):
    resp = upload(auth_client)
    assert resp.status_code == 201
    assert resp.json()["status"] == "draft"
    drain()

    # A draft has no slot yet, so it must not appear in the closet...
    assert auth_client.get("/api/items").json() == []
    # ...but the triage screen can still find it.
    drafts = auth_client.get("/api/items?include_drafts=true").json()
    assert len(drafts) == 1


def test_processing_runs_before_any_metadata_exists(auth_client, drain):
    """The cutout is produced from the bytes alone, while the user still triages."""
    item_id = upload(auth_client).json()["id"]
    drain()

    row = auth_client.app_state.db.one("SELECT * FROM items WHERE id=?", (item_id,))
    assert row["cutout_path"] and row["white_path"] and row["thumb_path"]
    assert row["bg_method"] == "fake"
    assert row["dominant_hex"] is not None
    # Still a draft: processing must not invent a category.
    assert row["status"] == "draft"


def test_all_four_files_land_on_disk(auth_client, drain, settings):
    item_id = upload(auth_client).json()["id"]
    drain()

    storage = Storage(settings.data_dir)
    item_dir = storage.item_dir(auth_client.user_id, item_id)
    names = sorted(p.name for p in item_dir.iterdir())
    assert names == ["cutout.png", "original.jpg", "thumb.webp", "white.jpg"]
    # Nothing half-written left behind.
    assert not list(item_dir.glob("*.part"))


def test_empty_and_non_image_uploads_are_rejected(auth_client):
    assert upload(auth_client, data=b"").status_code == 422
    assert upload(auth_client, data=b"this is not an image").status_code == 422


def test_rejected_upload_leaves_nothing_on_disk(auth_client, settings):
    """Validation must happen before anything is committed to the tree."""
    upload(auth_client, data=b"definitely not an image")
    users_dir = settings.data_dir / "users" / auth_client.user_id / "items"
    assert not users_dir.exists() or not list(users_dir.iterdir())


# --- idempotency -----------------------------------------------------------


def test_same_upload_key_yields_one_item(auth_client, drain, settings):
    """The retry path's core guarantee: a resent file is not a second garment."""
    first = upload(auth_client, key="abc-123")
    second = upload(auth_client, key="abc-123")
    drain()

    assert first.json()["id"] == second.json()["id"]
    assert len(auth_client.get("/api/items?include_drafts=true").json()) == 1

    items_dir = Storage(settings.data_dir).user_dir(auth_client.user_id) / "items"
    assert len(list(items_dir.iterdir())) == 1


def test_different_keys_yield_two_items_even_with_identical_bytes(auth_client, drain):
    """Owning two identical black tees is legitimate."""
    same = make_photo()
    upload(auth_client, data=same, key="key-1")
    upload(auth_client, data=same, key="key-2")
    drain()
    assert len(auth_client.get("/api/items?include_drafts=true").json()) == 2


# --- phase 2: triage -------------------------------------------------------


def test_category_promotes_draft_into_the_closet(auth_client, drain):
    item_id = upload(auth_client).json()["id"]
    drain()

    patched = auth_client.patch(f"/api/items/{item_id}", json={"category": "top"})
    assert patched.status_code == 200
    assert patched.json()["status"] == "ready"
    assert patched.json()["category"] == "top"

    closet = auth_client.get("/api/items").json()
    assert [i["id"] for i in closet] == [item_id]


@pytest.mark.parametrize("bad", ["socks", "", "TOP "])
def test_invalid_category_is_refused(auth_client, drain, bad):
    item_id = upload(auth_client).json()["id"]
    drain()
    assert auth_client.patch(f"/api/items/{item_id}", json={"category": bad}).status_code == 422
    # Still a draft -- a rejected slot must not half-file the item.
    assert auth_client.get(f"/api/items/{item_id}").json()["status"] == "draft"


def test_category_filter_and_recategorising(auth_client, drain):
    ids = [upload(auth_client).json()["id"] for _ in range(2)]
    drain()
    auth_client.patch(f"/api/items/{ids[0]}", json={"category": "top"})
    auth_client.patch(f"/api/items/{ids[1]}", json={"category": "shoes"})

    assert [i["id"] for i in auth_client.get("/api/items?category=top").json()] == [ids[0]]

    auth_client.patch(f"/api/items/{ids[1]}", json={"category": "top"})
    assert len(auth_client.get("/api/items?category=top").json()) == 2
    assert auth_client.get("/api/items?category=shoes").json() == []


def test_bulk_assign_one_category_across_a_batch(auth_client, drain):
    ids = [upload(auth_client).json()["id"] for _ in range(3)]
    drain()

    resp = auth_client.post("/api/items/bulk", json={"item_ids": ids, "category": "bottom"})
    assert resp.status_code == 200
    assert {i["category"] for i in resp.json()} == {"bottom"}
    assert len(auth_client.get("/api/items?category=bottom").json()) == 3


def test_bulk_ignores_items_owned_by_someone_else(auth_client, drain):
    mine = upload(auth_client).json()["id"]
    drain()
    resp = auth_client.post(
        "/api/items/bulk",
        json={"item_ids": [mine, "11111111-2222-3333-4444-555555555555"], "category": "hat"},
    )
    assert [i["id"] for i in resp.json()] == [mine]


# --- delivery --------------------------------------------------------------


@pytest.mark.parametrize("variant", ["thumb", "white", "cutout", "original"])
def test_image_variants_are_served(auth_client, drain, variant):
    item_id = upload(auth_client).json()["id"]
    drain()
    resp = auth_client.get(f"/api/items/{item_id}/image/{variant}")
    assert resp.status_code == 200
    assert Image.open(io.BytesIO(resp.content)).size[0] > 0
    assert "private" in resp.headers["cache-control"]


def test_unknown_variant_is_404(auth_client, drain):
    item_id = upload(auth_client).json()["id"]
    drain()
    assert auth_client.get(f"/api/items/{item_id}/image/../../etc").status_code == 404


def test_cutout_is_transparent_and_white_is_not(auth_client, drain):
    item_id = upload(auth_client).json()["id"]
    drain()

    cutout = Image.open(io.BytesIO(auth_client.get(f"/api/items/{item_id}/image/cutout").content))
    white = Image.open(io.BytesIO(auth_client.get(f"/api/items/{item_id}/image/white").content))
    assert cutout.mode == "RGBA"
    assert cutout.getchannel("A").getextrema()[0] == 0  # some fully transparent pixels
    assert white.mode == "RGB"
    assert white.getpixel((0, 0)) == (255, 255, 255)


# --- deletion and reprocessing --------------------------------------------


def test_delete_removes_row_and_files(auth_client, drain, settings):
    item_id = upload(auth_client).json()["id"]
    drain()
    item_dir = Storage(settings.data_dir).item_dir(auth_client.user_id, item_id)
    assert item_dir.exists()

    assert auth_client.delete(f"/api/items/{item_id}").status_code == 204
    assert not item_dir.exists()
    assert auth_client.get(f"/api/items/{item_id}").status_code == 404


def test_reprocess_with_an_unavailable_method_is_refused(auth_client, drain):
    item_id = upload(auth_client).json()["id"]
    drain()
    resp = auth_client.post(f"/api/items/{item_id}/reprocess?method=comfyui")
    assert resp.status_code == 400
    assert "not available" in resp.json()["detail"]


def test_reprocess_reruns_against_the_stored_original(auth_client, drain, fake_provider):
    item_id = upload(auth_client).json()["id"]
    drain()
    auth_client.patch(f"/api/items/{item_id}", json={"category": "top"})
    before = fake_provider.calls

    assert auth_client.post(f"/api/items/{item_id}/reprocess").status_code == 200
    drain()
    assert fake_provider.calls == before + 1
    assert auth_client.get(f"/api/items/{item_id}").json()["status"] == "ready"


def test_failed_processing_on_a_draft_keeps_it_triageable(auth_client, drain, fake_provider):
    """A cutout failure must not strand an un-filed photo.

    The item stays a draft (it is still waiting on the user) with the error
    recorded, so triage can show it with a retry rather than silently hiding it.
    """
    auth_client.app_state.chain = ProviderChain(
        {"broken": type(fake_provider)(works=False)}, ["broken"]
    )
    item_id = upload(auth_client).json()["id"]
    drain()

    row = auth_client.get(f"/api/items/{item_id}").json()
    assert row["status"] == "draft"
    assert "fake provider failure" in row["error"]

    # Categorising a failed-cutout draft surfaces the failure rather than
    # pretending work is still in flight.
    filed = auth_client.patch(f"/api/items/{item_id}", json={"category": "top"}).json()
    assert filed["status"] == "failed"

    # The archived original survives, so another provider can rescue it.
    auth_client.app_state.chain = ProviderChain({"fake": fake_provider}, ["fake"])
    auth_client.post(f"/api/items/{item_id}/reprocess")
    drain()
    recovered = auth_client.get(f"/api/items/{item_id}").json()
    assert recovered["status"] == "ready"
    assert recovered["error"] is None


def test_failed_processing_after_triage_marks_the_item_failed(auth_client, drain, fake_provider):
    item_id = upload(auth_client).json()["id"]
    drain()
    auth_client.patch(f"/api/items/{item_id}", json={"category": "top"})

    auth_client.app_state.chain = ProviderChain(
        {"broken": type(fake_provider)(works=False)}, ["broken"]
    )
    auth_client.post(f"/api/items/{item_id}/reprocess")
    drain()
    assert auth_client.get(f"/api/items/{item_id}").json()["status"] == "failed"


@pytest.mark.parametrize(
    ("variant", "content_type"),
    [("thumb", "image/webp"), ("white", "image/jpeg"), ("cutout", "image/png")],
)
def test_image_variants_declare_their_real_content_type(auth_client, drain, variant, content_type):
    """Python's mimetypes table lacks webp on a slim base image, which would
    otherwise serve thumbnails as application/octet-stream."""
    item_id = upload(auth_client).json()["id"]
    drain()
    resp = auth_client.get(f"/api/items/{item_id}/image/{variant}")
    assert resp.headers["content-type"] == content_type


# --- editing from the closet -----------------------------------------------


def test_the_descriptive_fields_round_trip(auth_client, drain):
    """brand/colour/notes are pure metadata -- nothing derives from them."""
    item_id = upload(auth_client).json()["id"]
    drain()

    resp = auth_client.patch(
        f"/api/items/{item_id}",
        json={"category": "top", "brand": "Uniqlo", "color": "navy", "notes": "gift from B"},
    )

    assert resp.status_code == 200
    body = resp.json()
    assert (body["brand"], body["color"], body["notes"]) == ("Uniqlo", "navy", "gift from B")


def test_names_brands_and_colours_are_tidied_but_notes_are_left_alone(auth_client, drain):
    # Notes are prose: collapsing their whitespace would mangle them.
    item_id = upload(auth_client).json()["id"]
    drain()

    body = auth_client.patch(
        f"/api/items/{item_id}",
        json={
            "category": "top",
            "name": "  Linen   Shirt  ",
            "brand": "  Uni  qlo ",
            "notes": "line one\n\nline two",
        },
    ).json()

    assert body["name"] == "Linen Shirt"
    assert body["brand"] == "Uni qlo"
    assert body["notes"] == "line one\n\nline two"


def test_recategorising_does_not_disturb_a_user_chosen_name(auth_client, drain):
    """A name the user typed survives every later edit -- that is the point of it."""
    item_id = upload(auth_client).json()["id"]
    drain()
    auth_client.patch(f"/api/items/{item_id}", json={"category": "top", "name": "Linen Shirt"})

    body = auth_client.patch(f"/api/items/{item_id}", json={"category": "shoes"}).json()

    assert body["name"] == "Linen Shirt"
    assert body["name_source"] == "user"
    assert body["category"] == "shoes"


def test_an_auto_name_is_generated_once_and_then_left_alone(auth_client, drain):
    """Naming happens when a slot is first attached, and is not revised after.

    So an auto-named garment moved to another slot keeps the old wording -- a
    "Navy Top" filed under shoes stays "Navy Top". Pinned because it is the
    behaviour the closet's edit form has to work with: it must not send an
    untouched auto name back, which would flip name_source to 'user' and make
    the stale wording permanent.
    """
    item_id = upload(auth_client).json()["id"]
    drain()
    filed = auth_client.patch(f"/api/items/{item_id}", json={"category": "top"}).json()
    assert filed["name_source"] == "auto"
    assert filed["name"].endswith("Top")

    body = auth_client.patch(f"/api/items/{item_id}", json={"category": "shoes"}).json()

    assert body["name"] == filed["name"]
    assert body["name_source"] == "auto"


def test_sending_a_name_back_makes_it_permanent(auth_client, drain):
    # The trap the closet's edit form avoids: echoing the current auto name
    # alongside another field silently promotes it to a user choice.
    item_id = upload(auth_client).json()["id"]
    drain()
    filed = auth_client.patch(f"/api/items/{item_id}", json={"category": "top"}).json()

    body = auth_client.patch(
        f"/api/items/{item_id}", json={"category": "shoes", "name": filed["name"]}
    ).json()

    assert body["name_source"] == "user"


def test_renaming_does_not_disturb_the_category(auth_client, drain):
    item_id = upload(auth_client).json()["id"]
    drain()
    auth_client.patch(f"/api/items/{item_id}", json={"category": "bottom"})

    body = auth_client.patch(f"/api/items/{item_id}", json={"name": "Jeans"}).json()

    assert body["category"] == "bottom"


def test_editing_someone_elses_item_is_a_404(auth_client, drain):
    item_id = upload(auth_client).json()["id"]
    drain()
    auth_client.post("/api/auth/logout")
    auth_client.post(
        "/api/auth/register",
        json={"email": "thief@example.com", "password": "correct-horse-battery"},
    )

    assert auth_client.patch(f"/api/items/{item_id}", json={"name": "mine now"}).status_code == 404
    assert auth_client.delete(f"/api/items/{item_id}").status_code == 404


# --- listing ---------------------------------------------------------------


def test_the_status_filter_selects_across_the_draft_boundary(auth_client, drain):
    """`?status=` overrides the usual hiding of drafts, rather than adding to it."""
    filed = upload(auth_client).json()["id"]
    drain()
    auth_client.patch(f"/api/items/{filed}", json={"category": "top"})
    draft = upload(auth_client).json()["id"]
    drain()

    drafts = auth_client.get("/api/items?status=draft").json()
    ready = auth_client.get("/api/items?status=ready").json()

    assert [i["id"] for i in drafts] == [draft]
    assert [i["id"] for i in ready] == [filed]


def test_the_status_filter_combines_with_a_category(auth_client, drain):
    top = upload(auth_client).json()["id"]
    bottom = upload(auth_client).json()["id"]
    drain()
    auth_client.patch(f"/api/items/{top}", json={"category": "top"})
    auth_client.patch(f"/api/items/{bottom}", json={"category": "bottom"})

    found = auth_client.get("/api/items?status=ready&category=top").json()

    assert [i["id"] for i in found] == [top]


# --- bulk ------------------------------------------------------------------


def test_bulk_can_set_a_brand_across_a_selection(auth_client, drain):
    ids = [upload(auth_client).json()["id"] for _ in range(2)]
    drain()

    resp = auth_client.post(
        "/api/items/bulk", json={"item_ids": ids, "category": "top", "brand": "Uniqlo"}
    )

    assert resp.status_code == 200
    assert {i["brand"] for i in resp.json()} == {"Uniqlo"}


def test_bulk_rejects_an_empty_selection(auth_client):
    resp = auth_client.post("/api/items/bulk", json={"item_ids": [], "category": "top"})

    assert resp.status_code == 422


def test_bulk_rejects_an_absurd_selection(auth_client):
    # A cap, not a page size: the closet is one person's wardrobe.
    resp = auth_client.post(
        "/api/items/bulk", json={"item_ids": [f"id-{n}" for n in range(501)], "category": "top"}
    )

    assert resp.status_code == 422


def test_recut_reports_when_no_provider_is_available(auth_client, drain):
    """Every provider gone is a server problem, not a bad request."""
    ready_id = upload(auth_client).json()["id"]
    drain()
    auth_client.patch(f"/api/items/{ready_id}", json={"category": "top"})
    auth_client.app_state.chain = ProviderChain({}, [])

    resp = auth_client.post("/api/items/recut")

    assert resp.status_code == 503
    assert "no background-removal provider" in resp.json()["detail"]
