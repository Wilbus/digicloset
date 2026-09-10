"""Model registry, weight availability, and the bulk re-cut."""

from __future__ import annotations

import pytest

from digicloset.config import Settings
from digicloset.imaging.bg_removal import ProviderChain, build_chain, warn_about_memory
from digicloset.imaging.providers.rembg_provider import RembgProvider
from test_items import upload

# --- registry --------------------------------------------------------------


def test_each_model_is_addressable_by_name(tmp_path):
    chain = build_chain(Settings(data_dir=tmp_path))
    assert "bria" in chain.providers
    assert "u2net" in chain.providers
    assert chain.providers["bria"].model == "bria-rmbg"
    assert chain.providers["u2net"].model == "u2net"


def test_legacy_rembg_method_still_resolves(tmp_path):
    """Rows written before models were individually addressable say 'rembg'."""
    chain = build_chain(Settings(data_dir=tmp_path))
    assert chain.resolve("rembg") == "u2net"
    assert chain.resolve("bria") == "bria"


def test_available_is_false_when_weights_are_absent(tmp_path, monkeypatch):
    """The check that would have caught the read-only /models trap.

    /models is baked at build time and not writable at runtime, so a model that
    is not baked can never download itself. Reporting it unavailable up front
    beats a per-image PermissionError from pooch.
    """
    pytest.importorskip("rembg")
    monkeypatch.setenv("U2NET_HOME", str(tmp_path / "empty"))
    assert RembgProvider("bria-rmbg").available() is False

    baked = tmp_path / "baked" / "models" / "bria-rmbg"
    baked.mkdir(parents=True)
    (baked / "bria-rmbg.onnx").write_bytes(b"not a real model, but present")
    monkeypatch.setenv("U2NET_HOME", str(tmp_path / "baked"))
    assert RembgProvider("bria-rmbg").available() is True


def test_memory_warning_fires_only_for_heavy_models_with_concurrency():
    heavy = ProviderChain({"bria": RembgProvider("bria-rmbg")}, ["bria"])
    light = ProviderChain({"u2net": RembgProvider("u2net")}, ["u2net"])
    # available() is False without weights, so force the chain's view of itself.
    heavy.names = lambda: ["bria"]  # type: ignore[method-assign]
    light.names = lambda: ["u2net"]  # type: ignore[method-assign]

    assert warn_about_memory(heavy, 1) is None  # one job at a time is fine
    assert "18GB" in warn_about_memory(heavy, 2)  # 9.1GB x 2
    assert warn_about_memory(light, 4) is None  # u2net is under 1GB


# --- bulk re-cut -----------------------------------------------------------


def ready_item(client, drain, category="top"):
    item_id = upload(client).json()["id"]
    drain()
    client.patch(f"/api/items/{item_id}", json={"category": category})
    return item_id


def test_recut_requeues_the_whole_closet(auth_client, drain, fake_provider):
    ids = [ready_item(auth_client, drain) for _ in range(3)]
    before = fake_provider.calls

    resp = auth_client.post("/api/items/recut?only_stale=false")
    assert resp.status_code == 200
    assert resp.json() == {"queued": 3, "skipped": 0, "method": "fake"}

    drain()
    assert fake_provider.calls == before + 3
    assert {i["status"] for i in auth_client.get("/api/items").json()} == {"ready"}
    assert [i["id"] for i in auth_client.get("/api/items").json()] == list(reversed(ids))


def test_recut_skips_items_already_on_that_method(auth_client, drain, fake_provider):
    ready_item(auth_client, drain)
    calls = fake_provider.calls

    # Default only_stale=true: everything is already 'fake', so nothing requeues.
    assert auth_client.post("/api/items/recut").json() == {
        "queued": 0,
        "skipped": 1,
        "method": "fake",
    }
    drain()
    assert fake_provider.calls == calls, "a stale-only recut should not re-run anything"


def test_recut_ignores_drafts_and_other_users(auth_client, drain, client):
    ready_item(auth_client, drain)
    upload(auth_client)  # a draft: still un-triaged, not part of the closet
    drain()

    assert auth_client.post("/api/items/recut?only_stale=false").json()["queued"] == 1

    auth_client.post("/api/auth/logout")
    client.post("/api/auth/register", json={"email": "z@example.com", "password": "hunter2hunter2"})
    assert client.post("/api/items/recut?only_stale=false").json()["queued"] == 0


def test_recut_rejects_an_unavailable_method(auth_client, drain):
    ready_item(auth_client, drain)
    resp = auth_client.post("/api/items/recut?method=comfyui")
    assert resp.status_code == 400
    assert "not available" in resp.json()["detail"]


def test_recut_preserves_user_supplied_names(auth_client, drain):
    """Re-cutting changes pixels, never metadata the user chose."""
    item_id = upload(auth_client).json()["id"]
    drain()
    auth_client.patch(f"/api/items/{item_id}", json={"category": "top", "name": "Dad's Oxford"})

    auth_client.post("/api/items/recut?only_stale=false")
    drain()

    after = auth_client.get(f"/api/items/{item_id}").json()
    assert after["name"] == "Dad's Oxford"
    assert after["name_source"] == "user"
    assert after["category"] == "top"
