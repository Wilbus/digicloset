"""Turning an HTTP failure into something worth reading.

httpx's raise_for_status() produces "Client error '429 Too Many Requests' for
url ..." plus a link to MDN, which describes the status code rather than the
problem. The provider almost always said something far more useful in the body
-- "You have no credits remaining", "invalid API key", "that model is retired" --
and that is the sentence the user needs, since a try-on failure surfaces to them
as one line next to a Retry button.
"""

from __future__ import annotations

import httpx

# Where each API puts its explanation. Checked in order; the first string found
# wins. OpenAI nests under "error", FASHN returns {"error": ...} flat or as an
# object, ComfyUI puts validation failures under "error"/"node_errors".
_MESSAGE_KEYS = ("message", "error", "detail", "msg")


def raise_for_api_error(resp: httpx.Response, provider: str) -> None:
    """Raise with the API's own words when it failed, else return."""
    if not resp.is_error:
        return

    detail = _explanation(resp)
    status = f"HTTP {resp.status_code}"
    raise RuntimeError(f"{status}: {detail}" if detail else status)


def _explanation(resp: httpx.Response) -> str:
    try:
        body = resp.json()
    except ValueError:
        # Not JSON: a proxy error page, say. A short prefix beats nothing, but a
        # whole HTML document in a UI string helps no one.
        text = " ".join(resp.text.split())
        return text[:200] if text else ""

    return _dig(body) or ""


def _dig(value: object, depth: int = 0) -> str:
    """Find the first human sentence in a nested error object."""
    if depth > 3:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        for item in value:
            if found := _dig(item, depth + 1):
                return found
        return ""
    if isinstance(value, dict):
        for key in _MESSAGE_KEYS:
            if key in value and (found := _dig(value[key], depth + 1)):
                return found
    return ""
