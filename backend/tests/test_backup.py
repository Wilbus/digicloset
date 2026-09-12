"""Backup, restore and verify.

The round-trip test is the one that actually protects the migration
requirement: seed a closet, archive it, wipe the data directory, restore, and
confirm the API serves the same closet.
"""

from __future__ import annotations

import shutil
import tarfile

import pytest

from conftest import make_photo
from digicloset import backup as backup_mod
from digicloset.db import Database
from digicloset.storage import Storage
from helpers import upload


def seed(client, drain, count: int = 3) -> list[str]:
    categories = ["top", "bottom", "shoes"][:count]
    ids = [
        upload(client, data=make_photo(fg=(30 + i * 40, 80, 160))).json()["id"]
        for i in range(len(categories))
    ]
    drain()
    for item_id, category in zip(ids, categories, strict=True):
        client.patch(f"/api/items/{item_id}", json={"category": category})
    return ids


def test_backup_round_trip_survives_a_wiped_data_dir(auth_client, drain, settings):
    seed(auth_client, drain)
    before = auth_client.get("/api/items").json()
    assert len(before) == 3

    db, storage = auth_client.app_state.db, Storage(settings.data_dir)
    archive = backup_mod.create(db, storage)
    assert archive.is_file()

    # Move the archive somewhere the wipe will not touch, then destroy the
    # closet exactly as losing a host would.
    stashed = settings.data_dir.parent / archive.name
    shutil.move(str(archive), stashed)
    db.close()
    shutil.rmtree(settings.data_dir)

    manifest = backup_mod.restore(stashed, storage)
    assert manifest["counts"]["items"] == 3

    restored_db = Database(settings.db_path)
    rows = restored_db.query("SELECT id, name, category FROM items ORDER BY created_at")
    assert [r["id"] for r in rows] == [i["id"] for i in reversed(before)]
    assert [r["name"] for r in rows] == [i["name"] for i in reversed(before)]

    # Every referenced file came back intact.
    report = backup_mod.verify(restored_db, storage)
    assert report.ok, f"missing={report.missing} orphans={report.orphans}"
    assert report.checked == 12  # 4 files x 3 items
    restored_db.close()


def test_manifest_records_what_is_inside(auth_client, drain, settings):
    seed(auth_client, drain)
    archive = backup_mod.create(auth_client.app_state.db, Storage(settings.data_dir))
    manifest = backup_mod.read_manifest(archive)

    # The live version, not a literal: what matters is that the manifest carries
    # whatever the database is at, so a restore onto older code is refused.
    assert manifest["schema_version"] == auth_client.app_state.db.schema_version
    assert manifest["counts"] == {"users": 1, "items": 3, "outfits": 0, "person_photos": 0}
    # A checksum per stored file, so a truncated transfer is detectable.
    assert len(manifest["files"]) == 12
    assert all(len(v) == 64 for v in manifest["files"].values())


def test_restore_refuses_to_clobber_without_force(auth_client, drain, settings):
    seed(auth_client, drain, count=1)
    storage = Storage(settings.data_dir)
    archive = backup_mod.create(auth_client.app_state.db, storage)

    with pytest.raises(FileExistsError, match="already contains a closet"):
        backup_mod.restore(archive, storage)

    # With --force it proceeds.
    backup_mod.restore(archive, storage, force=True)


def test_restore_refuses_an_archive_from_a_newer_schema(auth_client, drain, settings, tmp_path):
    seed(auth_client, drain, count=1)
    storage = Storage(settings.data_dir)
    archive = backup_mod.create(auth_client.app_state.db, storage)

    # Rewrite the manifest to claim a future schema.
    tampered = tmp_path / "future.tar.gz"
    _rewrite_manifest(archive, tampered, {"schema_version": 999})

    with pytest.raises(ValueError, match="newer than this build"):
        backup_mod.restore(tampered, Storage(tmp_path / "empty"))


def test_restore_rejects_path_traversal_in_the_archive(tmp_path):
    """A backup arrives as a file from another machine; treat it as untrusted."""
    evil = tmp_path / "evil.tar.gz"
    payload = tmp_path / "payload"
    payload.write_text("owned")
    manifest = tmp_path / "manifest.json"
    manifest.write_text('{"schema_version": 1, "counts": {}, "created_at": "now"}')

    with tarfile.open(evil, "w:gz") as tar:
        tar.add(manifest, arcname="manifest.json")
        tar.add(payload, arcname="../../escaped.txt")

    with pytest.raises(ValueError, match="unsafe path"):
        backup_mod.restore(evil, Storage(tmp_path / "target"))


def test_verify_reports_a_missing_file(auth_client, drain, settings):
    ids = seed(auth_client, drain, count=1)
    storage = Storage(settings.data_dir)
    storage.item_dir(auth_client.user_id, ids[0]).joinpath("cutout.png").unlink()

    report = backup_mod.verify(auth_client.app_state.db, storage)
    assert not report.ok
    assert any("cutout_path" in m for m in report.missing)


def test_verify_reports_an_orphan_file(auth_client, drain, settings):
    ids = seed(auth_client, drain, count=1)
    storage = Storage(settings.data_dir)
    stray = storage.item_dir(auth_client.user_id, ids[0]) / "stray.jpg"
    stray.write_bytes(b"not referenced by any row")

    report = backup_mod.verify(auth_client.app_state.db, storage)
    assert not report.ok
    assert any("stray.jpg" in o for o in report.orphans)


def test_cached_outfit_renders_are_not_orphans(auth_client, drain, settings):
    """A render is derived from the outfit rows, so nothing references it."""
    ids = seed(auth_client, drain, count=2)
    outfit = auth_client.post("/api/outfits", json={"items": [{"item_id": i} for i in ids]}).json()
    assert auth_client.get(f"/api/outfits/{outfit['id']}/render/full").status_code == 200

    report = backup_mod.verify(auth_client.app_state.db, Storage(settings.data_dir))
    assert report.ok, f"missing={report.missing} orphans={report.orphans}"


def _rewrite_manifest(src, dest, patch: dict) -> None:
    import json
    import tempfile
    from pathlib import Path

    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        with tarfile.open(src, "r:gz") as tar:
            tar.extractall(work)
        manifest = json.loads((work / "manifest.json").read_text())
        manifest.update(patch)
        (work / "manifest.json").write_text(json.dumps(manifest))
        with tarfile.open(dest, "w:gz") as tar:
            for child in work.iterdir():
                tar.add(child, arcname=child.name)


# --- admin endpoints -------------------------------------------------------


def test_admin_endpoints_404_until_a_token_is_configured(auth_client):
    assert auth_client.post("/api/admin/backup").status_code == 404
    assert auth_client.get("/api/admin/verify").status_code == 404


def test_admin_backup_requires_the_right_token(client, settings, drain):
    settings.admin_token = "s3cret"
    client.app.state.settings = settings

    assert client.post("/api/admin/backup").status_code == 401
    assert client.post("/api/admin/backup", headers={"X-Admin-Token": "wrong"}).status_code == 401

    created = client.post("/api/admin/backup", headers={"X-Admin-Token": "s3cret"})
    assert created.status_code == 200
    assert created.json()["name"].startswith("digicloset-")

    listed = client.get("/api/admin/backup", headers={"X-Admin-Token": "s3cret"})
    assert [b["name"] for b in listed.json()] == [created.json()["name"]]


@pytest.mark.parametrize("name", ["../../../etc/passwd", "notabackup.tar.gz", "a/b.tar.gz"])
def test_admin_download_rejects_odd_names(client, settings, name):
    settings.admin_token = "s3cret"
    client.app.state.settings = settings
    resp = client.get(f"/api/admin/backup/{name}", headers={"X-Admin-Token": "s3cret"})
    assert resp.status_code == 404


def test_workflows_survive_a_round_trip(auth_client, drain, settings):
    """ComfyUI graphs are hand-exported and referenced by no row at all.

    Nothing else in the tree is like that, so nothing else would have caught a
    backup that quietly left them behind.
    """
    seed(auth_client, drain, count=1)
    storage = Storage(settings.data_dir)
    workflow = storage.root / "workflows" / "tryon" / "idm.json"
    workflow.parent.mkdir(parents=True, exist_ok=True)
    workflow.write_text('{"1": {"class_type": "LoadImage"}}')

    archive = backup_mod.create(auth_client.app_state.db, storage)
    assert "workflows/tryon/idm.json" in backup_mod.read_manifest(archive)["files"]

    shutil.rmtree(storage.root / "workflows")
    backup_mod.restore(archive, storage, force=True)

    assert workflow.is_file()
    assert workflow.read_text() == '{"1": {"class_type": "LoadImage"}}'


def test_a_workflow_is_not_reported_as_an_orphan(auth_client, drain, settings):
    seed(auth_client, drain, count=1)
    storage = Storage(settings.data_dir)
    (storage.root / "workflows" / "tryon").mkdir(parents=True, exist_ok=True)
    (storage.root / "workflows" / "tryon" / "idm.json").write_text("{}")

    report = backup_mod.verify(auth_client.app_state.db, storage)

    assert report.ok, f"missing={report.missing} orphans={report.orphans}"
