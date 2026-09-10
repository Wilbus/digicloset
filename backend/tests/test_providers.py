"""The provider fallback chain."""

from __future__ import annotations

import pytest
from PIL import Image

from conftest import FakeProvider
from digicloset.config import Settings
from digicloset.imaging.bg_removal import BgRemovalError, ProviderChain, build_chain


@pytest.fixture
def photo_img() -> Image.Image:
    return Image.new("RGB", (60, 60), (255, 255, 255))


def test_falls_through_to_the_next_provider(photo_img):
    broken, working = FakeProvider(works=False), FakeProvider()
    chain = ProviderChain({"broken": broken, "ok": working}, ["broken", "ok"])

    result, used = chain.remove(photo_img)
    assert used == "ok"
    assert broken.calls == 1 and working.calls == 1
    assert result.mode == "RGBA"


def test_unavailable_providers_are_skipped(photo_img):
    class Unconfigured(FakeProvider):
        name = "unconfigured"

        def available(self) -> bool:
            return False

    skipped, working = Unconfigured(), FakeProvider()
    chain = ProviderChain({"skipped": skipped, "ok": working}, ["skipped", "ok"])

    assert chain.names() == ["ok"]
    assert chain.remove(photo_img)[1] == "ok"
    assert skipped.calls == 0


def test_no_provider_available_raises_cleanly(photo_img):
    chain = ProviderChain({}, [])
    with pytest.raises(BgRemovalError, match="no background-removal provider"):
        chain.remove(photo_img)


def test_every_provider_failing_reports_each_error(photo_img):
    chain = ProviderChain(
        {"a": FakeProvider(works=False), "b": FakeProvider(works=False)}, ["a", "b"]
    )
    with pytest.raises(BgRemovalError, match="fake provider failure"):
        chain.remove(photo_img)


def test_forcing_a_specific_method(photo_img):
    first, second = FakeProvider(), FakeProvider()
    chain = ProviderChain({"first": first, "second": second}, ["first", "second"])

    assert chain.remove(photo_img, method="second")[1] == "second"
    assert first.calls == 0

    with pytest.raises(BgRemovalError, match="not available"):
        chain.remove(photo_img, method="nonexistent")


def test_optional_providers_are_dormant_without_configuration(tmp_path):
    """A default container needs no API keys and no network."""
    chain = build_chain(Settings(data_dir=tmp_path, bg_provider_priority="openai,comfyui"))
    assert chain.names() == []
    assert chain.providers["openai"].available() is False
    assert chain.providers["comfyui"].available() is False


def test_openai_provider_activates_once_a_key_is_present(tmp_path):
    chain = build_chain(Settings(data_dir=tmp_path, openai_api_key="sk-test"))
    assert chain.providers["openai"].available() is True


def test_comfyui_needs_both_a_url_and_a_readable_workflow(tmp_path):
    workflow = tmp_path / "workflow.json"
    assert (
        not build_chain(Settings(data_dir=tmp_path, comfyui_url="http://gpu:8188"))
        .providers["comfyui"]
        .available()
    )

    workflow.write_text("{}")
    assert (
        build_chain(
            Settings(
                data_dir=tmp_path,
                comfyui_url="http://gpu:8188",
                comfyui_workflow_path=str(workflow),
            )
        )
        .providers["comfyui"]
        .available()
    )
