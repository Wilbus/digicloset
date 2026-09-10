"""Shared fixtures-adjacent helpers.

`upload` and `ready_item` were both defined in whichever test module needed
them first and imported across from there; `ready_item` had drifted into two
slightly different copies. They live here now so there is one of each.
"""

from __future__ import annotations

from conftest import make_photo


def upload(client, data=None, filename="IMG_4821.jpg", key=None):
    files = {"file": (filename, make_photo() if data is None else data, "image/jpeg")}
    payload = {"upload_key": key} if key else None
    return client.post("/api/items", files=files, data=payload)


def ready_item(client, drain, category: str = "top", fg=(40, 90, 180)) -> str:
    """Upload, cut out, and file a garment -- i.e. one the builder can use."""
    item_id = upload(client, data=make_photo(fg=fg)).json()["id"]
    drain()
    client.patch(f"/api/items/{item_id}", json={"category": category})
    return item_id
