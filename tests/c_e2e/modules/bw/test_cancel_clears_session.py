# Copyright (c) 2021-2026, Abilian SAS & TCA
#
# SPDX-License-Identifier: AGPL-3.0-only

"""Cancelling the subscription leaves the activation funnel in its cleared
state: no BW, no KYC suggestion, and none of the dropped BW's payer or
pricing details for the next activation to reuse."""

from __future__ import annotations

from typing import TYPE_CHECKING

from app.modules.bw.bw_activation.utils import _CLEARED_STATE

if TYPE_CHECKING:
    from flask.testing import FlaskClient

    from app.modules.bw.bw_activation.models import BusinessWall


def test_cancel_leaves_the_cleared_funnel_state(
    authenticated_owner_client: FlaskClient,
    test_business_wall: BusinessWall,
) -> None:
    with authenticated_owner_client.session_transaction() as sess:
        sess["bw_id"] = str(test_business_wall.id)
        sess["payer_email"] = "old-payer@example.com"
        sess["pricing_value"] = 12

    response = authenticated_owner_client.post("/BW/cancel-subscription")

    assert response.headers["Location"] == "/wire/tab/wall"
    with authenticated_owner_client.session_transaction() as sess:
        assert {key: sess.get(key) for key in _CLEARED_STATE} == _CLEARED_STATE
        assert "payer_email" not in sess
