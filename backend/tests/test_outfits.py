"""Outfit layout: flat-lay geometry, saved outfits, and their cached renders."""

from __future__ import annotations

import io
from datetime import UTC, datetime, timedelta

import pytest
from PIL import Image

from conftest import make_photo
from digicloset.imaging.compose import BANDS, CANVAS, fit_into, plan
from digicloset.imaging.ingest import THUMB_SIZE
from digicloset.models import Category
from digicloset.rendering import render_names
from digicloset.storage import Storage
from helpers import ready_item


def garment(size=(300, 400)) -> Image.Image:
    img = Image.new("RGBA", size, (0, 0, 0, 0))
    img.paste((40, 90, 180, 255), (10, 10, size[0] - 10, size[1] - 10))
    return img


# --- flat-lay geometry -----------------------------------------------------


def test_fit_preserves_aspect_ratio():
    x, y, w, h = fit_into((100, 200), (0, 0, 400, 400))
    assert (w, h) == (200, 400)
    assert x == 100 and y == 0  # centred horizontally, fills vertically


def test_bands_run_head_to_toe_without_overlapping():
    order = [Category.HAT, Category.TOP, Category.BOTTOM, Category.SHOES]
    for upper, lower in zip(order, order[1:], strict=False):
        assert BANDS[upper].y1 <= BANDS[lower].y0, f"{upper} overlaps {lower}"


def test_paint_order_puts_top_over_bottom_and_hat_last():
    z = {c: b.z for c, b in BANDS.items()}
    assert z[Category.BOTTOM] < z[Category.TOP] < z[Category.SHOES] < z[Category.HAT]


def test_each_garment_lands_inside_its_band():
    for category in Category:
        (p,) = plan([(category, garment(), None)])
        bx0, by0, bx1, by1 = BANDS[category].to_px(CANVAS)
        assert bx0 <= p.x and p.x + p.width <= bx1 + 1
        assert by0 <= p.y and p.y + p.height <= by1 + 1


def test_overrides_move_and_scale_a_garment():
    base = plan([(Category.TOP, garment(), None)])[0]
    moved = plan([(Category.TOP, garment(), {"x": 0.5, "y": 0.5, "scale": 2.0})])[0]
    assert moved.width == base.width * 2
    assert abs((moved.x + moved.width / 2) - CANVAS[0] * 0.5) <= 1


# --- on-body fitting -------------------------------------------------------


# --- API -------------------------------------------------------------------


def test_layout_rules_expose_the_category_list(auth_client):
    rules = auth_client.get("/api/layout-rules").json()
    assert [c["slug"] for c in rules["categories"]] == ["hat", "top", "bottom", "shoes"]
    assert rules["canvas"] == {"width": CANVAS[0], "height": CANVAS[1]}
    # The client needs the same geometry the server renders with.
    assert all("band" in c and "z" in c["band"] for c in rules["categories"])


def test_flatlay_preview_renders(auth_client, drain):
    ids = [ready_item(auth_client, drain, c) for c in ("top", "bottom")]
    resp = auth_client.post("/api/preview/flatlay", json={"item_ids": ids})
    assert resp.status_code == 200
    assert resp.headers["content-type"] == "image/png"
    img = Image.open(io.BytesIO(resp.content))
    assert img.size == CANVAS
    # White background, garments in the middle.
    assert img.convert("RGB").getpixel((5, 5)) == (255, 255, 255)


def test_preview_refuses_another_users_item(auth_client, drain, client):
    mine = ready_item(auth_client, drain, "top")
    auth_client.post("/api/auth/logout")
    client.post("/api/auth/register", json={"email": "x@example.com", "password": "hunter2hunter2"})
    assert client.post("/api/preview/flatlay", json={"item_ids": [mine]}).status_code == 404


def test_first_person_photo_becomes_the_default(auth_client):
    first = auth_client.post(
        "/api/persons", files={"file": ("a.jpg", make_photo(), "image/jpeg")}
    ).json()
    second = auth_client.post(
        "/api/persons", files={"file": ("b.jpg", make_photo(), "image/jpeg")}
    ).json()
    assert first["is_default"] is True
    assert second["is_default"] is False

    auth_client.patch(f"/api/persons/{second['id']}", json={"is_default": True})
    people = {p["id"]: p["is_default"] for p in auth_client.get("/api/persons").json()}
    assert people[second["id"]] is True
    assert people[first["id"]] is False


# --- saved outfits ---------------------------------------------------------


def test_outfit_round_trip(auth_client, drain):
    top = ready_item(auth_client, drain, "top")
    bottom = ready_item(auth_client, drain, "bottom")

    created = auth_client.post(
        "/api/outfits",
        json={
            "name": "Friday",
            "items": [
                {"item_id": top, "scale": 1.1, "x": 0.5, "y": 0.3},
                {"item_id": bottom},
            ],
        },
    ).json()
    assert created["name"] == "Friday"
    assert len(created["items"]) == 2

    fetched = auth_client.get(f"/api/outfits/{created['id']}").json()
    saved_top = next(i for i in fetched["items"] if i["item_id"] == top)
    assert saved_top["scale"] == pytest.approx(1.1)
    assert saved_top["x"] == pytest.approx(0.5)

    auth_client.put(
        f"/api/outfits/{created['id']}",
        json={"name": "Saturday", "items": [{"item_id": bottom}]},
    )
    updated = auth_client.get(f"/api/outfits/{created['id']}").json()
    assert updated["name"] == "Saturday"
    assert [i["item_id"] for i in updated["items"]] == [bottom]

    assert auth_client.delete(f"/api/outfits/{created['id']}").status_code == 204
    assert auth_client.get(f"/api/outfits/{created['id']}").status_code == 404


def test_outfit_cannot_reference_another_users_item(auth_client, drain, client):
    mine = ready_item(auth_client, drain, "top")
    auth_client.post("/api/auth/logout")
    client.post("/api/auth/register", json={"email": "y@example.com", "password": "hunter2hunter2"})
    resp = client.post("/api/outfits", json={"name": "Theft", "items": [{"item_id": mine}]})
    assert resp.status_code == 404


# --- the saved outfit's picture --------------------------------------------


def make_outfit(client, drain, categories=("top", "bottom"), **body) -> dict:
    items = [{"item_id": ready_item(client, drain, c)} for c in categories]
    return client.post("/api/outfits", json={"items": items, **body}).json()


def render_dir(client, settings, outfit_id):
    return Storage(settings.data_dir).outfit_dir(client.user_id, outfit_id)


def test_saved_outfit_renders_and_is_cached(auth_client, drain, settings):
    outfit = make_outfit(auth_client, drain)

    resp = auth_client.get(f"/api/outfits/{outfit['id']}/render/full")
    assert resp.status_code == 200, resp.text
    assert resp.headers["content-type"] == "image/webp"
    assert resp.headers["etag"]
    assert Image.open(io.BytesIO(resp.content)).size == CANVAS

    directory = render_dir(auth_client, settings, outfit["id"])
    assert sorted(p.name for p in directory.iterdir()) == sorted(
        render_names(resp.headers["etag"].strip('"')).values()
    )

    # A second request must serve the file rather than paint it again.
    before = {p.name: p.stat().st_mtime_ns for p in directory.iterdir()}
    again = auth_client.get(f"/api/outfits/{outfit['id']}/render/full")
    assert again.status_code == 200
    assert {p.name: p.stat().st_mtime_ns for p in directory.iterdir()} == before


def test_render_revalidates_to_304(auth_client, drain):
    outfit = make_outfit(auth_client, drain)
    etag = auth_client.get(f"/api/outfits/{outfit['id']}/render/thumb").headers["etag"]

    resp = auth_client.get(
        f"/api/outfits/{outfit['id']}/render/thumb", headers={"If-None-Match": etag}
    )
    assert resp.status_code == 304
    assert not resp.content
    assert resp.headers["etag"] == etag


def test_editing_an_outfit_invalidates_the_render(auth_client, drain, settings):
    outfit = make_outfit(auth_client, drain)
    old = auth_client.get(f"/api/outfits/{outfit['id']}/render/full").headers["etag"]

    edited = dict(outfit, items=[dict(outfit["items"][0], scale=1.4)])
    assert auth_client.put(f"/api/outfits/{outfit['id']}", json=edited).status_code == 200

    resp = auth_client.get(f"/api/outfits/{outfit['id']}/render/full")
    assert resp.status_code == 200
    assert resp.headers["etag"] != old
    # The superseded render is swept, not merely ignored.
    stale = render_names(old.strip('"'))["full"]
    assert stale not in {p.name for p in render_dir(auth_client, settings, outfit["id"]).iterdir()}


def test_renaming_an_outfit_keeps_the_render(auth_client, drain, settings):
    """A name is not a render input, so renaming must not cost a repaint."""
    outfit = make_outfit(auth_client, drain)
    etag = auth_client.get(f"/api/outfits/{outfit['id']}/render/full").headers["etag"]
    directory = render_dir(auth_client, settings, outfit["id"])
    before = {p.name: p.stat().st_mtime_ns for p in directory.iterdir()}

    renamed = dict(outfit, name="Sunday best")
    assert auth_client.put(f"/api/outfits/{outfit['id']}", json=renamed).status_code == 200

    resp = auth_client.get(f"/api/outfits/{outfit['id']}/render/full")
    assert resp.headers["etag"] == etag
    assert {p.name: p.stat().st_mtime_ns for p in directory.iterdir()} == before


def test_deleting_an_item_changes_the_render(auth_client, drain):
    outfit = make_outfit(auth_client, drain)
    etag = auth_client.get(f"/api/outfits/{outfit['id']}/render/full").headers["etag"]

    auth_client.delete(f"/api/items/{outfit['items'][0]['item_id']}")

    resp = auth_client.get(f"/api/outfits/{outfit['id']}/render/full")
    assert resp.status_code == 200
    assert resp.headers["etag"] != etag


def test_render_reports_an_item_without_a_cutout(auth_client, drain):
    outfit = make_outfit(auth_client, drain, categories=("top",))
    auth_client.app_state.db.execute(
        "UPDATE items SET cutout_path = NULL WHERE id = ?",
        (outfit["items"][0]["item_id"],),
    )

    resp = auth_client.get(f"/api/outfits/{outfit['id']}/render/full")
    assert resp.status_code == 409
    assert "cutout" in resp.json()["detail"]


def test_empty_outfit_still_renders(auth_client):
    outfit = auth_client.post("/api/outfits", json={"items": []}).json()
    resp = auth_client.get(f"/api/outfits/{outfit['id']}/render/full")
    assert resp.status_code == 200
    assert Image.open(io.BytesIO(resp.content)).size == CANVAS


def test_thumb_is_bounded(auth_client, drain):
    outfit = make_outfit(auth_client, drain)
    resp = auth_client.get(f"/api/outfits/{outfit['id']}/render/thumb")
    assert resp.status_code == 200
    assert max(Image.open(io.BytesIO(resp.content)).size) <= THUMB_SIZE


def test_unknown_render_variant_is_rejected(auth_client, drain):
    outfit = make_outfit(auth_client, drain)
    assert auth_client.get(f"/api/outfits/{outfit['id']}/render/original").status_code == 404


def test_deleting_an_outfit_removes_its_cached_render(auth_client, drain, settings):
    outfit = make_outfit(auth_client, drain)
    auth_client.get(f"/api/outfits/{outfit['id']}/render/full")
    directory = render_dir(auth_client, settings, outfit["id"])
    assert directory.is_dir()

    assert auth_client.delete(f"/api/outfits/{outfit['id']}").status_code == 204
    assert not directory.exists()


def test_render_refuses_another_users_outfit(auth_client, drain, client):
    outfit = make_outfit(auth_client, drain)
    auth_client.post("/api/auth/logout")
    client.post("/api/auth/register", json={"email": "x@example.com", "password": "hunter2hunter2"})
    assert client.get(f"/api/outfits/{outfit['id']}/render/full").status_code == 404


# --- the saved list --------------------------------------------------------


def _age_outfit(db, outfit_id: str, hours: int) -> None:
    old = (datetime.now(UTC) - timedelta(hours=hours)).isoformat(timespec="seconds")
    db.execute("UPDATE outfits SET updated_at=? WHERE id=?", (old, outfit_id))


def test_the_list_is_newest_edit_first(auth_client, drain):
    """The grid renders this order directly, so it is the server's to get right.

    Timestamps are second-granular, so the ages here are set explicitly rather
    than relying on two calls landing in different seconds -- which they do not.
    """
    old = make_outfit(auth_client, drain, ["top"], name="Monday")
    recent = make_outfit(auth_client, drain, ["bottom"], name="Tuesday")
    _age_outfit(auth_client.app_state.db, old["id"], hours=48)
    _age_outfit(auth_client.app_state.db, recent["id"], hours=1)

    listed = auth_client.get("/api/outfits").json()
    assert [o["name"] for o in listed] == ["Tuesday", "Monday"]

    # Editing the older one moves it to the front, because a replace touches
    # updated_at.
    auth_client.put(
        f"/api/outfits/{old['id']}",
        json={"name": "Monday", "items": [{"item_id": old["items"][0]["item_id"]}]},
    )

    assert [o["name"] for o in auth_client.get("/api/outfits").json()] == ["Monday", "Tuesday"]


def test_the_list_holds_only_your_own_outfits(auth_client, drain):
    make_outfit(auth_client, drain, ["top"], name="Mine")
    auth_client.post("/api/auth/logout")
    auth_client.post(
        "/api/auth/register",
        json={"email": "other@example.com", "password": "correct-horse-battery"},
    )

    assert auth_client.get("/api/outfits").json() == []


# --- replace semantics -----------------------------------------------------


def test_a_put_without_items_empties_the_outfit(auth_client, drain):
    """PUT replaces; it does not merge.

    Worth pinning because it is a live trap for callers: the obvious
    "rename" request is a name-only body, and that would silently throw the
    garments away. The client resends the whole outfit for exactly this reason.
    """
    outfit = make_outfit(auth_client, drain, ["top", "bottom"])
    assert len(outfit["items"]) == 2

    body = auth_client.put(f"/api/outfits/{outfit['id']}", json={"name": "Renamed"}).json()

    assert body["name"] == "Renamed"
    assert body["items"] == []


def test_a_put_that_resends_everything_only_changes_the_name(auth_client, drain):
    outfit = make_outfit(auth_client, drain, ["top", "bottom"])

    body = auth_client.put(
        f"/api/outfits/{outfit['id']}",
        json={
            "name": "Renamed",
            "person_photo_id": outfit["person_photo_id"],
            "items": [{"item_id": i["item_id"]} for i in outfit["items"]],
        },
    ).json()

    assert body["name"] == "Renamed"
    assert [i["item_id"] for i in body["items"]] == [i["item_id"] for i in outfit["items"]]


def test_an_unknown_item_leaves_the_outfit_untouched(auth_client, drain):
    """The replace is one transaction: a bad id must not gut what was there."""
    outfit = make_outfit(auth_client, drain, ["top", "bottom"])
    keep = [{"item_id": i["item_id"]} for i in outfit["items"]]

    resp = auth_client.put(
        f"/api/outfits/{outfit['id']}",
        json={
            "name": "Broken",
            "items": [*keep, {"item_id": "00000000-0000-4000-8000-000000000000"}],
        },
    )

    assert resp.status_code == 404
    after = auth_client.get(f"/api/outfits/{outfit['id']}").json()
    assert [i["item_id"] for i in after["items"]] == [i["item_id"] for i in outfit["items"]]
    assert after["name"] != "Broken"


def test_deleting_a_garment_removes_it_from_the_outfits_using_it(auth_client, drain):
    # ON DELETE CASCADE on outfit_items: the outfit survives, one piece lighter.
    outfit = make_outfit(auth_client, drain, ["top", "bottom"])
    doomed = outfit["items"][0]["item_id"]

    auth_client.delete(f"/api/items/{doomed}")

    after = auth_client.get(f"/api/outfits/{outfit['id']}").json()
    assert doomed not in [i["item_id"] for i in after["items"]]
    assert len(after["items"]) == 1
