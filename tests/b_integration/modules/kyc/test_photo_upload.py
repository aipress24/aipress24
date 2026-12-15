# Copyright (c) 2026, Abilian SAS & TCA
#
# SPDX-License-Identifier: AGPL-3.0-only

"""KYC photos are stored only when their bytes are an image we serve."""

from __future__ import annotations

from base64 import b64encode
from io import BytesIO
from types import SimpleNamespace
from typing import TYPE_CHECKING

import fsspec
import pytest
from advanced_alchemy.types.file_object import storages
from advanced_alchemy.types.file_object.backends.fsspec import FSSpecBackend
from flask import g
from flask_wtf import FlaskForm
from PIL import Image
from werkzeug.datastructures import FileStorage

from app.lib.file_object_utils import InvalidImageError
from app.modules.kyc.lib.valid_image import ValidImageField
from app.modules.kyc.views import (
    _image_uploads,
    _parse_valid_form,
    _process_photo_field,
)

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

SVG = b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>'


@pytest.fixture
def media_dir(app, tmp_path: Path) -> Iterator[Path]:
    """Store uploads in a temporary directory instead of S3."""
    original = storages.get_backend("s3")
    storages.register_backend(
        FSSpecBackend(fs=fsspec.filesystem("file"), key="s3", prefix=str(tmp_path))
    )
    yield tmp_path
    storages.register_backend(original)


def _png() -> bytes:
    buffer = BytesIO()
    Image.new("RGB", (2, 2), "red").save(buffer, "PNG")
    return buffer.getvalue()


def _upload(content: bytes, filename: str) -> SimpleNamespace:
    return _field(FileStorage(BytesIO(content), filename=filename))


def _field(data: object) -> SimpleNamespace:
    return SimpleNamespace(type="ValidImageField", name="photo", errors=[], data=data)


def _stored(media_dir: Path) -> list[str]:
    return sorted(path.name for path in media_dir.rglob("*") if path.is_file())


def test_an_image_is_stored_under_the_type_its_bytes_call_for(media_dir):
    raw: dict = {}

    _process_photo_field((_png(), "photo.html"), raw, "photo")

    assert raw["photo"]["content_type"] == "image/png"
    assert [name.endswith(".png") for name in _stored(media_dir)] == [True]


@pytest.mark.parametrize(
    "field",
    [
        _upload(SVG, "photo.jpg"),
        _upload(b"not an image", "photo.png"),
        _field("data:image/svg+xml;base64," + b64encode(SVG).decode()),
        _field("data:image/png;base64,@@not-base64@@"),
    ],
)
def test_bytes_that_are_not_an_image_are_refused(media_dir, field):
    with pytest.raises(InvalidImageError):
        _image_uploads([field])

    assert field.errors
    assert _stored(media_dir) == []


class TwoPhotos(FlaskForm):
    photo = ValidImageField(label="Photo")
    photo_carte_presse = ValidImageField(label="Carte de presse")


def test_one_refused_photo_stores_none_of_the_form(app, db_session, media_dir):
    files = {
        "photo": (BytesIO(_png()), "photo.png"),
        "photo_carte_presse": (BytesIO(b"not an image"), "carte.png"),
    }
    with app.test_request_context(method="POST", data=files):
        g.user = SimpleNamespace(is_authenticated=False)
        form = TwoPhotos()
        assert form.validate_on_submit()

        accepted = _parse_valid_form(form, "P002")

    assert not accepted
    assert form.photo_carte_presse.errors
    assert _stored(media_dir) == []
