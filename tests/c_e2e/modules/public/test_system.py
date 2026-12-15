# Copyright (c) 2026, Abilian SAS & TCA
#
# SPDX-License-Identifier: AGPL-3.0-only
"""The public `/system/*` routes."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from flask.testing import FlaskClient


def test_bootstrap_is_not_served_over_http(client: FlaskClient) -> None:
    """Seeding runs from `flask bootstrap`, never from an anonymous GET."""
    assert client.get("/system/boot").status_code == 404
