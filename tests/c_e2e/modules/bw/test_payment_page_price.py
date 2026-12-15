# Copyright (c) 2021-2026, Abilian SAS & TCA
#
# SPDX-License-Identifier: AGPL-3.0-only

"""Rendering the live payment page creates nothing at Stripe."""

from __future__ import annotations

from types import SimpleNamespace
from typing import TYPE_CHECKING

import pytest
import stripe
from flask import session
from flask_login import login_user

from app.enums import ProfileEnum
from app.models.auth import KYCProfile, User
from app.models.organisation import Organisation

if TYPE_CHECKING:
    from flask.testing import FlaskClient
    from sqlalchemy.orm import Session

STAGE3 = "app.modules.bw.bw_activation.routes.stage3"

# A tiered price as `Product.list(expand=["data.default_price"])` returns
# it: Stripe leaves `tiers` out unless asked for them.
TIERED_PRICE = {
    "id": "price_pr",
    "billing_scheme": "tiered",
    "tiers_mode": "volume",
    "currency": "eur",
    "unit_amount": None,
}


@pytest.fixture
def client_without_bw(app, db_session: Session) -> FlaskClient:
    """A press director whose organisation has no Business Wall yet."""
    org = Organisation(name="Org Without BW")
    db_session.add(org)
    db_session.flush()
    user = User(email="no-bw-director@example.com", active=True)
    user.organisation = org
    user.organisation_id = org.id
    db_session.add(user)
    db_session.flush()
    db_session.add(
        KYCProfile(
            user_id=user.id,
            profile_id="profile_no_bw",
            profile_code=ProfileEnum.PM_DIR.value,
            profile_label="Dirigeant Presse",
            info_personnelle={"metier_principal_detail": ["Director"]},
            match_making={"fonctions_journalisme": ["Directeur de publication"]},
        )
    )
    db_session.flush()
    client = app.test_client()
    with app.test_request_context():
        login_user(user)
        with client.session_transaction() as sess:
            sess.update(session)
    return client


class _CheckoutSessions:
    def __init__(self) -> None:
        self.created: list[dict] = []

    def create(self, **kwargs):
        self.created.append(kwargs)
        return SimpleNamespace(amount_subtotal=4200, url="https://x.invalid")


def _retrieve_price(price_id: str, **kwargs):
    assert kwargs.get("expand") == ["tiers"]
    return TIERED_PRICE | {"tiers": [{"up_to": None, "unit_amount": 1500}]}


def test_tiered_price_is_shown_without_a_checkout_session(
    client_without_bw: FlaskClient,
    app,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sessions = _CheckoutSessions()
    product = {
        "id": "prod_pr",
        "name": "BW4PR",
        "description": "",
        "default_price": TIERED_PRICE,
    }
    monkeypatch.setitem(app.config, "STRIPE_LIVE_ENABLED", True)
    monkeypatch.setitem(app.config, "STRIPE_PUBLIC_KEY", "pk_test_dummy")
    monkeypatch.setattr(f"{STAGE3}.load_stripe_api_key", lambda: True)
    monkeypatch.setattr(f"{STAGE3}.allowed_bw_product_list", lambda _t: [product])
    monkeypatch.setattr(stripe.checkout, "Session", sessions)
    monkeypatch.setattr(stripe.Price, "retrieve", _retrieve_price)
    client_without_bw.post("/BW/select-subscription/pr")
    client_without_bw.post(
        "/BW/submit-contacts",
        data={
            "owner_first_name": "Jean",
            "owner_last_name": "Dupont",
            "owner_email": "jean@example.com",
            "owner_phone": "+33612345678",
            "same_as_owner": "on",
        },
    )
    client_without_bw.post(
        "/BW/set_pricing/pr", data={"client_count": "2", "cgv_accepted": "on"}
    )

    response = client_without_bw.get("/BW/payment/pr")

    assert response.status_code == 200
    assert sessions.created == []
    assert "Prix (hors taxes) : 15.00 EUR" in response.get_data(as_text=True)
