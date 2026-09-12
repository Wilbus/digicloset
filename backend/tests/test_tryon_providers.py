"""The try-on chain: ordering, fallthrough, and staying dormant.

The dormancy tests are the privacy guarantee written down. Every tier sends a
photograph of the wearer somewhere, so "nothing configured" must mean "nothing
leaves", and that is worth asserting rather than trusting.
"""

from __future__ import annotations

import json

import httpx
import pytest
from PIL import Image

from digicloset.config import Settings
from digicloset.imaging.providers._http import raise_for_api_error
from digicloset.imaging.providers.comfyui_tryon import (
    GARMENT_TOKEN,
    PERSON_TOKEN,
    discover,
)
from digicloset.imaging.tryon import (
    UNAVAILABLE,
    Garment,
    TryOnChain,
    TryOnError,
    TryOnProvider,
    TryOnRequest,
    build_tryon_chain,
    expand_order,
)
from digicloset.models import Category


class StubProvider(TryOnProvider):
    def __init__(self, *, works: bool = True, ready: bool = True, supports=None) -> None:
        self.works = works
        self.ready = ready
        self.calls = 0
        if supports is not None:
            self.supports = frozenset(supports)

    def available(self) -> bool:
        return self.ready

    def render(self, request: TryOnRequest) -> Image.Image:
        self.calls += 1
        if not self.works:
            raise RuntimeError("stub failure")
        return request.person.copy()


def a_request() -> TryOnRequest:
    return TryOnRequest(
        person=Image.new("RGB", (60, 80), (200, 200, 200)),
        garments=[
            Garment(Category.TOP, "Navy Top", Image.new("RGBA", (10, 10))),
            Garment(Category.HAT, "Black Cap", Image.new("RGBA", (10, 10))),
        ],
        prompt="wear it",
    )


# --- the chain -------------------------------------------------------------


def test_the_first_working_provider_wins_and_names_itself():
    first, second = StubProvider(works=False), StubProvider()
    chain = TryOnChain({"a": first, "b": second}, ["a", "b"])

    result = chain.render(a_request())

    # The registry KEY, not the provider's class attribute.
    assert result.provider == "b"
    assert first.calls == 1 and second.calls == 1


def test_unavailable_providers_are_skipped_entirely():
    dormant, ready = StubProvider(ready=False), StubProvider()
    chain = TryOnChain({"a": dormant, "b": ready}, ["a", "b"])

    assert chain.names() == ["b"]
    assert chain.render(a_request()).provider == "b"
    assert dormant.calls == 0


def test_an_empty_chain_says_the_feature_is_not_set_up():
    chain = TryOnChain({}, [])
    with pytest.raises(TryOnError, match=UNAVAILABLE):
        chain.render(a_request())


def test_every_provider_failing_names_each_one():
    chain = TryOnChain({"a": StubProvider(works=False), "b": StubProvider(works=False)}, ["a", "b"])
    with pytest.raises(TryOnError, match="a: stub failure; b: stub failure"):
        chain.render(a_request())


def test_a_forced_provider_skips_the_order():
    first, second = StubProvider(), StubProvider()
    chain = TryOnChain({"a": first, "b": second}, ["a", "b"])

    assert chain.render(a_request(), provider="b").provider == "b"
    assert first.calls == 0


def test_forcing_an_unavailable_provider_is_an_error():
    chain = TryOnChain({"a": StubProvider(ready=False)}, ["a"])
    with pytest.raises(TryOnError, match="not available"):
        chain.render(a_request(), provider="a")


def test_a_category_a_provider_cannot_wear_is_skipped_not_fatal():
    only_tops = StubProvider(supports={Category.TOP})
    chain = TryOnChain({"a": only_tops}, ["a"])

    result = chain.render(a_request())

    assert result.skipped == [Category.HAT]
    assert only_tops.calls == 1


def test_a_provider_that_wears_nothing_in_the_outfit_falls_through():
    useless = StubProvider(supports={Category.SHOES})
    fallback = StubProvider()
    chain = TryOnChain({"a": useless, "b": fallback}, ["a", "b"])

    assert chain.render(a_request()).provider == "b"
    assert useless.calls == 0


def test_garments_are_ordered_innermost_first():
    request = a_request()
    assert [g.category for g in request.ordered()] == [Category.TOP, Category.HAT]


# --- dormancy: the privacy guarantee ---------------------------------------


def test_nothing_is_configured_out_of_the_box(tmp_path):
    chain = build_tryon_chain(Settings(data_dir=tmp_path, debug=True))
    assert chain.names() == []


def test_a_workflow_alone_is_not_enough_without_a_server(tmp_path):
    _write_workflow(tmp_path / "workflows" / "tryon" / "idm.json")
    chain = build_tryon_chain(Settings(data_dir=tmp_path, debug=True))

    assert "comfyui:idm" in chain.providers
    assert chain.names() == []
    assert "COMFYUI_URL" in chain.providers["comfyui:idm"].unavailable_reason()


# --- workflow discovery ----------------------------------------------------


def _write_workflow(path, tokens=(PERSON_TOKEN, GARMENT_TOKEN)):
    path.parent.mkdir(parents=True, exist_ok=True)
    graph = {
        str(i): {"class_type": "LoadImage", "inputs": {"image": token}}
        for i, token in enumerate(tokens, start=1)
    }
    path.write_text(json.dumps(graph))
    return path


def test_each_workflow_file_becomes_its_own_provider(tmp_path):
    _write_workflow(tmp_path / "catvton.json")
    _write_workflow(tmp_path / "idm-vton.json")

    found = discover("http://comfy:8188", tmp_path)

    assert sorted(found) == ["comfyui:catvton", "comfyui:idm-vton"]
    assert all(p.available() for p in found.values())


def test_a_missing_workflow_directory_is_not_an_error(tmp_path):
    assert discover("http://comfy:8188", tmp_path / "nope") == {}


def test_a_ui_format_export_is_reported_rather_than_failing_later(tmp_path):
    """The UI format has no tokens. That is the commonest mistake, and it must
    surface at startup, not as a 400 from /prompt on every render."""
    path = _write_workflow(tmp_path / "ui-export.json", tokens=())

    provider = discover("http://comfy:8188", tmp_path)["comfyui:ui-export"]

    assert provider.available() is False
    reason = provider.unavailable_reason()
    assert "Save (API Format)" in reason and PERSON_TOKEN in reason
    assert path.is_file()  # reported, not quietly ignored


def test_a_workflow_missing_only_the_garment_token_is_reported(tmp_path):
    _write_workflow(tmp_path / "half.json", tokens=(PERSON_TOKEN,))
    provider = discover("http://comfy:8188", tmp_path)["comfyui:half"]
    assert GARMENT_TOKEN in provider.unavailable_reason()


def test_unparseable_json_is_reported(tmp_path):
    (tmp_path / "broken.json").write_text(f"{{not json {PERSON_TOKEN} {GARMENT_TOKEN}")
    provider = discover("http://comfy:8188", tmp_path)["comfyui:broken"]
    assert "not valid JSON" in provider.unavailable_reason()


# --- priority ordering -----------------------------------------------------


def test_the_wildcard_expands_to_every_workflow_in_filename_order():
    order = expand_order(["fashn", "comfyui:*"], ["comfyui:b", "comfyui:a"])
    assert order == ["fashn", "comfyui:b", "comfyui:a"]


def test_a_named_workflow_keeps_its_place_and_is_not_repeated():
    order = expand_order(
        ["comfyui:favourite", "fashn", "comfyui:*"],
        ["comfyui:favourite", "comfyui:other"],
    )
    assert order == ["comfyui:favourite", "fashn", "comfyui:other"]


def test_without_the_wildcard_only_named_workflows_run():
    assert expand_order(["fashn"], ["comfyui:a"]) == ["fashn"]


# --- the hosted tiers ------------------------------------------------------


def test_a_fashn_key_is_all_fashn_needs(tmp_path):
    chain = build_tryon_chain(Settings(data_dir=tmp_path, debug=True, fashn_api_key="k"))
    assert chain.names() == ["fashn"]


def test_an_openai_key_is_all_chatgpt_needs(tmp_path):
    chain = build_tryon_chain(Settings(data_dir=tmp_path, debug=True, openai_api_key="k"))
    assert chain.names() == ["chatgpt"]


def test_the_configured_order_is_honoured(tmp_path):
    _write_workflow(tmp_path / "workflows" / "tryon" / "idm.json")
    chain = build_tryon_chain(
        Settings(
            data_dir=tmp_path,
            debug=True,
            fashn_api_key="k",
            openai_api_key="k",
            comfyui_url="http://comfy:8188",
        )
    )
    assert chain.names() == ["fashn", "chatgpt", "comfyui:idm"]


def test_fashn_v1_6_declares_it_cannot_wear_hats(tmp_path):
    """The model choice changes what the chain will hand it -- a hat routed to a
    model with no category for it would come back as nonsense."""
    chain = build_tryon_chain(
        Settings(data_dir=tmp_path, debug=True, fashn_api_key="k", fashn_model="tryon-v1.6")
    )
    supports = chain.providers["fashn"].supports
    assert Category.HAT not in supports and Category.SHOES not in supports
    assert Category.TOP in supports


def test_tryon_max_wears_everything(tmp_path):
    chain = build_tryon_chain(Settings(data_dir=tmp_path, debug=True, fashn_api_key="k"))
    assert chain.providers["fashn"].supports == frozenset(Category)


def test_a_blank_workflow_dir_falls_back_to_the_data_dir(tmp_path, monkeypatch):
    """.env uses an empty value to mean "unset". For a Path that would be "."."""
    monkeypatch.setenv("COMFYUI_TRYON_WORKFLOW_DIR", "")
    settings = Settings(data_dir=tmp_path, debug=True)
    assert settings.tryon_workflow_dir == tmp_path / "workflows" / "tryon"


def test_the_workflow_dir_can_be_moved(tmp_path, monkeypatch):
    monkeypatch.setenv("COMFYUI_TRYON_WORKFLOW_DIR", str(tmp_path / "elsewhere"))
    assert Settings(data_dir=tmp_path, debug=True).tryon_workflow_dir == tmp_path / "elsewhere"


# --- error messages --------------------------------------------------------
#
# A try-on failure reaches the user as one line beside a Retry button, so the
# provider's own sentence is the whole value. httpx's raise_for_status() throws
# it away and offers the status code's name instead.


def _response(status: int, body, json_body: bool = True) -> httpx.Response:
    request = httpx.Request("POST", "https://example.test/v1/thing")
    if json_body:
        return httpx.Response(status, json=body, request=request)
    return httpx.Response(status, text=body, request=request)


def test_a_successful_response_passes_through():
    raise_for_api_error(_response(200, {"ok": True}), "fake")


def test_openais_explanation_survives():
    """The real shape that turned up in use: a valid key with no credit."""
    resp = _response(
        429,
        {
            "error": {
                "message": "You have no credits remaining. Add credits to continue.",
                "type": "insufficient_quota",
                "code": "credit_balance_exhausted",
            }
        },
    )
    with pytest.raises(RuntimeError, match="no credits remaining"):
        raise_for_api_error(resp, "chatgpt")


def test_the_status_code_is_kept_alongside_the_message():
    with pytest.raises(RuntimeError, match="HTTP 429"):
        raise_for_api_error(_response(429, {"error": {"message": "slow down"}}), "chatgpt")


def test_a_flat_error_string_works_too():
    with pytest.raises(RuntimeError, match="bad model name"):
        raise_for_api_error(_response(400, {"error": "bad model name"}), "fashn")


def test_a_list_of_errors_yields_the_first():
    with pytest.raises(RuntimeError, match="field required"):
        raise_for_api_error(_response(422, {"detail": [{"msg": "field required"}]}), "fashn")


def test_a_non_json_body_is_truncated_not_dumped():
    html = "<html><body>" + ("x" * 5000) + "</body></html>"
    with pytest.raises(RuntimeError) as exc:
        raise_for_api_error(_response(502, html, json_body=False), "comfyui:x")
    assert len(str(exc.value)) < 300


def test_an_empty_body_still_names_the_status():
    with pytest.raises(RuntimeError, match="HTTP 500"):
        raise_for_api_error(_response(500, "", json_body=False), "fashn")
