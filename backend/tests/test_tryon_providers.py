"""The try-on chain: ordering, fallthrough, and staying dormant.

The dormancy tests are the privacy guarantee written down. Every tier sends a
photograph of the wearer somewhere, so "nothing configured" must mean "nothing
leaves", and that is worth asserting rather than trusting.
"""

from __future__ import annotations

import base64
import io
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
from digicloset.imaging.providers.fashn_local_tryon import FashnLocalTryOnProvider
from digicloset.imaging.providers.fashn_tryon import _decode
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
            fashn_local_url="http://gpu:9000",
            openai_api_key="k",
            comfyui_url="http://comfy:8188",
        )
    )
    assert chain.names() == ["fashn", "fashn-local", "chatgpt", "comfyui:idm"]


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


# --- the local GPU tier ----------------------------------------------------


class RecordingLocal(FashnLocalTryOnProvider):
    """The real render loop with only the HTTP call replaced.

    Subclassing rather than faking a transport keeps the thing under test --
    what gets sent, in what order, and what is fed forward -- in plain sight.
    """

    def __init__(self, **kwargs):
        super().__init__(base_url="http://gpu:9000", **kwargs)
        self.calls: list[dict] = []

    def _wear(self, client, person, garment, request):
        worn = Image.new("RGB", (8, 8))
        self.calls.append({"category": garment.category, "person": person, "returned": worn})
        return worn


def _dressed() -> TryOnRequest:
    return TryOnRequest(
        person=Image.new("RGB", (60, 80), (200, 200, 200)),
        garments=[
            Garment(Category.TOP, "Navy Top", Image.new("RGBA", (10, 10))),
            Garment(Category.BOTTOM, "Grey Jeans", Image.new("RGBA", (10, 10))),
        ],
        prompt="wear it",
    )


def test_a_url_is_all_the_local_server_needs(tmp_path):
    chain = build_tryon_chain(
        Settings(data_dir=tmp_path, debug=True, fashn_local_url="http://gpu:9000")
    )
    assert chain.names() == ["fashn-local"]


def test_the_local_server_declares_it_cannot_wear_hats(tmp_path):
    """Its category field takes tops, bottoms or one-pieces and nothing else, so
    a hat routed to it would come back as nonsense."""
    chain = build_tryon_chain(
        Settings(data_dir=tmp_path, debug=True, fashn_local_url="http://gpu:9000")
    )
    supports = chain.providers["fashn-local"].supports
    assert Category.HAT not in supports and Category.SHOES not in supports
    assert Category.TOP in supports and Category.BOTTOM in supports


def test_a_url_without_a_scheme_is_reported_not_left_to_fail_later():
    """httpx only objects when it builds a request, so host:port with the scheme
    left off would report healthy at startup and in /api/health and then fail
    every render. Catch it where the mistake is."""
    provider = FashnLocalTryOnProvider("192.168.0.194:9000")

    assert provider.available() is False
    reason = provider.unavailable_reason()
    assert "FASHN_LOCAL_URL" in reason and "http://" in reason

    assert FashnLocalTryOnProvider("http://192.168.0.194:9000").available() is True
    assert FashnLocalTryOnProvider("https://gpu.lan:9000").available() is True


def test_a_misconfigured_url_keeps_it_out_of_the_chain(tmp_path):
    """Dropping off the chain is the point: the next provider gets a turn."""
    chain = build_tryon_chain(
        Settings(data_dir=tmp_path, debug=True, fashn_local_url="192.168.0.194:9000")
    )
    assert chain.names() == []


def test_being_switched_off_is_not_a_misconfiguration(tmp_path):
    """Dormant is the default for every tier, so it must not warn about itself.
    Only something that was set up and is broken has a reason to give."""
    chain = build_tryon_chain(Settings(data_dir=tmp_path, debug=True))
    assert chain.providers["fashn-local"].unavailable_reason() is None
    assert chain.providers["fashn"].unavailable_reason() is None
    assert chain.providers["chatgpt"].unavailable_reason() is None


def test_one_call_per_garment_innermost_first():
    """The API takes one garment per call, so an outfit is a chain of passes --
    and each pass must be handed the *previous pass's output* as its person. Wear
    them both against the original photo instead and the second silently undoes
    the first."""
    provider = RecordingLocal()

    result = provider.render(_dressed())

    assert [c["category"] for c in provider.calls] == [Category.BOTTOM, Category.TOP]
    assert provider.calls[1]["person"] is provider.calls[0]["returned"]
    assert result is provider.calls[-1]["returned"]


def test_the_sheet_is_ignored():
    """A sheet is the whole outfit on one canvas and `category` is singular, so
    sending it would ask the model to wear every garment on the torso."""
    request = _dressed()
    with_sheet = TryOnRequest(
        person=request.person,
        garments=request.garments,
        prompt=request.prompt,
        sheet=Image.new("RGB", (40, 60), (255, 255, 255)),
    )
    provider = RecordingLocal()

    provider.render(with_sheet)

    assert len(provider.calls) == 2


def test_segmentation_free_is_off_by_default():
    """Upstream defaults it on. A closet cannot tell whether a swap shrinks
    coverage, and the failure it causes -- trousers visible under shorts -- is
    worse than the body-feature preservation it buys."""
    assert FashnLocalTryOnProvider("http://gpu:9000").segmentation_free is False


def test_raw_base64_decodes():
    """The local server returns bare base64, the hosted one a data: URI. One
    decoder serves both, and this pins the half without the prefix."""
    buf = io.BytesIO()
    Image.new("RGB", (4, 6), (10, 20, 30)).save(buf, format="PNG")
    raw = base64.b64encode(buf.getvalue()).decode()

    assert _decode(raw).size == (4, 6)


# --- what startup says about a broken tier ---------------------------------


def _boot(tmp_path, caplog, **kwargs):
    from fastapi.testclient import TestClient

    from digicloset.main import create_app

    settings = Settings(data_dir=tmp_path, debug=True, bg_provider_priority="opencv", **kwargs)
    with caplog.at_level("WARNING"), TestClient(create_app(settings)):
        pass
    return caplog.text


def test_a_ui_format_export_is_named_at_startup(tmp_path, caplog):
    """README and .env.example both promise this by name. It has to be true."""
    _write_workflow(tmp_path / "workflows" / "tryon" / "ui-export.json", tokens=())

    text = _boot(tmp_path, caplog, comfyui_url="http://comfy:8188")

    assert "try-on provider comfyui:ui-export is unavailable" in text
    assert "Save (API Format)" in text


def test_a_url_missing_its_scheme_is_named_at_startup(tmp_path, caplog):
    text = _boot(tmp_path, caplog, fashn_local_url="192.168.0.194:9000")

    assert "try-on provider fashn-local is unavailable" in text
    assert "scheme" in text


def test_a_key_no_provider_answers_to_is_named(tmp_path, caplog):
    """The chain skips unknown keys, so a stale image or a typo is invisible --
    indistinguishable from the provider being tried and failing."""
    text = _boot(tmp_path, caplog, tryon_provider_priority="fashn,nonesuch,chatgpt")

    assert "try-on provider nonesuch is listed in TRYON_PROVIDER_PRIORITY" in text


def test_an_untouched_install_warns_about_no_tier_in_particular(tmp_path, caplog):
    """The empty-chain error covers it. Naming four dormant tiers on every boot
    is noise, and noise is what stops the real line being read."""
    text = _boot(tmp_path, caplog)

    # Not `"is unavailable"`: the empty-chain error owns that phrase.
    assert "try-on provider" not in text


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
