"""The try-on job: caching, duplicate suppression, and the background promise.

The background tests are the point of the file. A try-on is supposed to change
the clothes and nothing else, and that is enforced here rather than asked of the
model -- so it is asserted against a provider that deliberately repaints the
entire frame.
"""

from __future__ import annotations

from PIL import Image

from conftest import make_photo
from digicloset.imaging.ingest import load_normalised
from digicloset.storage import Storage
from helpers import ready_item


def an_outfit(client, drain, categories=("top", "bottom")) -> str:
    items = [{"item_id": ready_item(client, drain, c)} for c in categories]
    return client.post("/api/outfits", json={"items": items}).json()["id"]


def a_photo(client) -> dict:
    return client.post(
        "/api/persons", files={"file": ("me.jpg", make_photo(size=(600, 1000)), "image/jpeg")}
    ).json()


def start(client, outfit_id, **body):
    return client.post(f"/api/outfits/{outfit_id}/tryon", json=body)


# --- the happy path --------------------------------------------------------


def test_a_try_on_runs_and_is_served_back(tryon_client, drain, fake_tryon):
    a_photo(tryon_client)
    outfit = an_outfit(tryon_client, drain)

    resp = start(tryon_client, outfit)
    assert resp.status_code == 202
    job = resp.json()
    assert job["status"] in ("queued", "running")
    drain()

    done = tryon_client.get(f"/api/tryon/{job['signature']}").json()
    assert done["status"] == "done", done["error"]
    assert done["provider"] == "fake"

    image = tryon_client.get(f"/api/tryon/{job['signature']}/image")
    assert image.status_code == 200
    assert image.headers["content-type"] == "image/webp"
    assert image.headers["etag"] == f'"{job["signature"]}"'
    assert fake_tryon.calls == 1


def test_asking_again_serves_the_cache_rather_than_re_rendering(tryon_client, drain, fake_tryon):
    a_photo(tryon_client)
    outfit = an_outfit(tryon_client, drain)
    first = start(tryon_client, outfit).json()
    drain()

    again = start(tryon_client, outfit)

    assert again.status_code == 200  # not 202: nothing was queued
    assert again.json()["signature"] == first["signature"]
    assert fake_tryon.calls == 1


def test_two_simultaneous_presses_make_one_job(tryon_client, drain, fake_tryon):
    a_photo(tryon_client)
    outfit = an_outfit(tryon_client, drain)

    first = start(tryon_client, outfit).json()
    second = start(tryon_client, outfit).json()
    drain()

    assert first["signature"] == second["signature"]
    rows = tryon_client.app_state.db.query("SELECT * FROM tryon_jobs")
    assert len(rows) == 1
    assert fake_tryon.calls == 1


def test_the_image_revalidates_to_304(tryon_client, drain):
    a_photo(tryon_client)
    outfit = an_outfit(tryon_client, drain)
    sig = start(tryon_client, outfit).json()["signature"]
    drain()

    etag = tryon_client.get(f"/api/tryon/{sig}/image").headers["etag"]
    resp = tryon_client.get(f"/api/tryon/{sig}/image", headers={"If-None-Match": etag})

    assert resp.status_code == 304
    assert not resp.content


# --- the background guarantee ----------------------------------------------


def test_the_background_is_untouched_even_by_a_provider_that_repaints_everything(
    tryon_client, drain, fake_tryon, settings
):
    """The promise is mechanical, not a request made of the model."""
    fake_tryon.repaint_everything = True
    photo = a_photo(tryon_client)
    outfit = an_outfit(tryon_client, drain)
    drain()  # let segmentation finish, so there is a body box to crop to

    sig = start(tryon_client, outfit).json()["signature"]
    drain()

    row = tryon_client.app_state.db.one("SELECT * FROM tryon_jobs WHERE signature=?", (sig,))
    assert row["status"] == "done", row["error"]

    storage = Storage(settings.data_dir)
    # The working copy, not the raw file: a try-on is produced at max_image_dim.
    source = load_normalised(
        storage.abs_path(
            tryon_client.app_state.db.one(
                "SELECT image_path FROM person_photos WHERE id=?", (photo["id"],)
            )["image_path"]
        ),
        settings.max_image_dim,
    ).convert("RGB")
    result = Image.open(storage.abs_path(row["result_path"])).convert("RGB")

    assert result.size == source.size
    # The corners are background by construction in make_photo, and the crop is
    # around the subject, so they must have survived untouched.
    for x, y in ((0, 0), (source.width - 1, 0), (0, source.height - 1)):
        assert result.getpixel((x, y)) == source.getpixel((x, y)), (x, y)


def test_a_photo_that_never_segmented_still_renders(tryon_client, drain, fake_provider):
    """No body box means no background protection, not a refusal."""
    fake_provider.works = False  # segmentation fails
    a_photo(tryon_client)
    fake_provider.works = True
    outfit = an_outfit(tryon_client, drain)
    drain()

    sig = start(tryon_client, outfit).json()["signature"]
    drain()

    assert tryon_client.get(f"/api/tryon/{sig}").json()["status"] == "done"


# --- strategies ------------------------------------------------------------


def test_sheet_sends_one_pass_with_the_whole_outfit(tryon_client, drain, fake_tryon):
    a_photo(tryon_client)
    outfit = an_outfit(tryon_client, drain, categories=("top", "bottom", "hat"))
    start(tryon_client, outfit, strategy="sheet")
    drain()

    assert fake_tryon.calls == 1
    categories, _, _ = fake_tryon.seen[0]
    assert set(categories) == {"top", "bottom", "hat"}


def test_layered_sends_one_pass_per_garment_innermost_first(tryon_client, drain, fake_tryon):
    a_photo(tryon_client)
    outfit = an_outfit(tryon_client, drain, categories=("top", "bottom", "hat"))
    start(tryon_client, outfit, strategy="layered")
    drain()

    assert fake_tryon.calls == 3
    # Bottom first, hat last: the last pass wins where garments overlap.
    assert [seen[0][0] for seen in fake_tryon.seen] == ["bottom", "top", "hat"]


def test_each_layered_pass_wears_the_previous_result(tryon_client, drain, fake_tryon):
    a_photo(tryon_client)
    outfit = an_outfit(tryon_client, drain, categories=("top", "bottom"))
    start(tryon_client, outfit, strategy="layered")
    drain()

    sizes = {seen[1] for seen in fake_tryon.seen}
    # Same frame throughout: pass two is handed pass one's output, not the
    # original photo at some other size.
    assert len(sizes) == 1


# --- the signature ---------------------------------------------------------


def signature_for(client, outfit, **body):
    return start(client, outfit, **body).json()["signature"]


def test_the_strategy_and_seed_change_the_signature(tryon_client, drain):
    a_photo(tryon_client)
    outfit = an_outfit(tryon_client, drain)

    sheet = signature_for(tryon_client, outfit, strategy="sheet")
    layered = signature_for(tryon_client, outfit, strategy="layered")
    reseeded = signature_for(tryon_client, outfit, strategy="sheet", seed=7)

    assert len({sheet, layered, reseeded}) == 3


def test_renaming_the_outfit_keeps_the_try_on(tryon_client, drain, fake_tryon):
    """A minute of work, possibly paid for. A rename must not discard it."""
    a_photo(tryon_client)
    outfit = an_outfit(tryon_client, drain)
    before = signature_for(tryon_client, outfit)
    drain()

    full = tryon_client.get(f"/api/outfits/{outfit}").json()
    tryon_client.put(f"/api/outfits/{outfit}", json={**full, "name": "Sunday best"})

    assert signature_for(tryon_client, outfit) == before
    assert fake_tryon.calls == 1


def test_swapping_a_garment_changes_the_signature(tryon_client, drain):
    a_photo(tryon_client)
    outfit = an_outfit(tryon_client, drain)
    before = signature_for(tryon_client, outfit)

    replacement = ready_item(tryon_client, drain, "top", fg=(200, 30, 30))
    tryon_client.put(f"/api/outfits/{outfit}", json={"items": [{"item_id": replacement}]})

    assert signature_for(tryon_client, outfit) != before


def test_removing_the_background_changes_the_signature(tryon_client, drain):
    photo = a_photo(tryon_client)
    outfit = an_outfit(tryon_client, drain)
    drain()
    before = signature_for(tryon_client, outfit)

    tryon_client.patch(f"/api/persons/{photo['id']}", json={"background_removed": True})

    assert signature_for(tryon_client, outfit) != before


# --- failure ---------------------------------------------------------------


def test_a_failing_provider_lands_the_job_failed_with_a_reason(tryon_client, drain, fake_tryon):
    fake_tryon.works = False
    a_photo(tryon_client)
    outfit = an_outfit(tryon_client, drain)

    sig = start(tryon_client, outfit).json()["signature"]
    drain()

    job = tryon_client.get(f"/api/tryon/{sig}").json()
    assert job["status"] == "failed"
    assert "fake try-on failure" in job["error"]
    # No half-written picture is served.
    assert tryon_client.get(f"/api/tryon/{sig}/image").status_code == 404


def test_a_failed_try_on_can_be_retried(tryon_client, drain, fake_tryon):
    fake_tryon.works = False
    a_photo(tryon_client)
    outfit = an_outfit(tryon_client, drain)
    sig = start(tryon_client, outfit).json()["signature"]
    drain()

    fake_tryon.works = True
    assert start(tryon_client, outfit).status_code == 202
    drain()

    job = tryon_client.get(f"/api/tryon/{sig}").json()
    assert job["status"] == "done"
    assert job["attempts"] == 2


def test_with_no_provider_the_feature_says_so(auth_client, drain):
    a_photo(auth_client)
    outfit = an_outfit(auth_client, drain)

    resp = start(auth_client, outfit)

    assert resp.status_code == 503
    assert "isn't set up yet" in resp.json()["detail"]
    assert auth_client.app_state.db.query("SELECT * FROM tryon_jobs") == []


def test_without_a_photo_you_are_told_to_add_one(tryon_client, drain):
    outfit = an_outfit(tryon_client, drain)
    resp = start(tryon_client, outfit)
    assert resp.status_code == 409
    assert "photo of yourself" in resp.json()["detail"]


def test_an_empty_outfit_is_refused_before_anything_is_queued(tryon_client):
    a_photo(tryon_client)
    outfit = tryon_client.post("/api/outfits", json={"items": []}).json()["id"]

    assert start(tryon_client, outfit).status_code == 409
    assert tryon_client.app_state.db.query("SELECT * FROM tryon_jobs") == []


def test_interrupted_jobs_are_failed_on_restart(tryon_client, drain):
    from digicloset.maintenance import fail_interrupted_tryons

    a_photo(tryon_client)
    outfit = an_outfit(tryon_client, drain)
    signature = start(tryon_client, outfit).json()["signature"]
    db = tryon_client.app_state.db
    db.execute("UPDATE tryon_jobs SET status='running' WHERE signature=?", (signature,))

    assert fail_interrupted_tryons(db) == 1

    row = db.one("SELECT * FROM tryon_jobs WHERE signature=?", (signature,))
    assert row["status"] == "failed"
    assert "restart" in row["error"]
    drain()


# --- ownership and paths ---------------------------------------------------


def test_another_users_try_on_is_not_reachable(tryon_client, drain, client):
    a_photo(tryon_client)
    outfit = an_outfit(tryon_client, drain)
    sig = start(tryon_client, outfit).json()["signature"]
    drain()

    tryon_client.post("/api/auth/logout")
    client.post("/api/auth/register", json={"email": "x@example.com", "password": "hunter2hunter2"})

    assert client.get(f"/api/tryon/{sig}").status_code == 404
    assert client.get(f"/api/tryon/{sig}/image").status_code == 404


def test_a_signature_cannot_be_a_path(tryon_client):
    assert tryon_client.get("/api/tryon/..%2F..%2Fetc%2Fpasswd").status_code == 404
    assert tryon_client.get("/api/tryon/not-a-signature/image").status_code == 404


def test_the_stored_path_is_relative(tryon_client, drain):
    a_photo(tryon_client)
    outfit = an_outfit(tryon_client, drain)
    sig = start(tryon_client, outfit).json()["signature"]
    drain()

    path = tryon_client.app_state.db.one(
        "SELECT result_path FROM tryon_jobs WHERE signature=?", (sig,)
    )["result_path"]
    assert not path.startswith("/")


def test_deleting_the_outfit_takes_its_try_ons_with_it(tryon_client, drain, settings):
    a_photo(tryon_client)
    outfit = an_outfit(tryon_client, drain)
    start(tryon_client, outfit)
    drain()

    directory = Storage(settings.data_dir).outfit_dir(tryon_client.user_id, outfit)
    assert directory.is_dir()

    tryon_client.delete(f"/api/outfits/{outfit}")

    assert not directory.exists()
    assert tryon_client.app_state.db.query("SELECT * FROM tryon_jobs") == []
