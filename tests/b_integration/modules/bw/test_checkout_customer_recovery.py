# Copyright (c) 2021-2026, Abilian SAS & TCA
#
# SPDX-License-Identifier: AGPL-3.0-only

"""Creating a Checkout session forgets the organisation's Stripe Customer
only when Stripe says that customer does not exist in this mode."""

from __future__ import annotations

from types import SimpleNamespace
from typing import TYPE_CHECKING

import pytest
import stripe

from app.models.organisation import Organisation
from app.modules.bw.bw_activation.routes.stage3 import (
    _create_stripe_checkout_session,
)

if TYPE_CHECKING:
    from sqlalchemy.orm import Session

WRONG_MODE = (
    "No such customer: 'cus_bound'; a similar object exists in live mode, "
    "but a test mode key was used to make this request."
)


class _CheckoutSessions:
    """Stands in for `stripe.checkout.Session`: refuses any request that
    names a customer with `error`, accepts the others."""

    def __init__(self, error: str) -> None:
        self.error = error
        self.created: list[dict] = []

    def create(self, **kwargs):
        if "customer" in kwargs:
            raise stripe.InvalidRequestError(self.error, param="customer")
        self.created.append(kwargs)
        return SimpleNamespace(url="https://checkout.stripe.com/c/pay/x")


def _org(db_session: Session) -> Organisation:
    org = Organisation(name="Bound Org", stripe_customer_id="cus_bound")
    db_session.add(org)
    db_session.flush()
    return org


def _kwargs() -> dict:
    return {"mode": "subscription", "customer": "cus_bound"}


@pytest.mark.parametrize(
    "error", [WRONG_MODE, "Stripe Tax has not been activated on your account."]
)
def test_other_errors_keep_the_customer(db_session: Session, monkeypatch, error):
    org = _org(db_session)
    sessions = _CheckoutSessions(error)
    monkeypatch.setattr(stripe.checkout, "Session", sessions)

    with pytest.raises(stripe.InvalidRequestError):
        _create_stripe_checkout_session(_kwargs(), org, "payer@example.com")

    assert org.stripe_customer_id == "cus_bound"
    assert sessions.created == []


def test_a_missing_customer_is_forgotten_and_checkout_retried(
    db_session: Session, monkeypatch
):
    org = _org(db_session)
    sessions = _CheckoutSessions("No such customer: 'cus_bound'")
    monkeypatch.setattr(stripe.checkout, "Session", sessions)

    _create_stripe_checkout_session(_kwargs(), org, "payer@example.com")

    assert org.stripe_customer_id is None
    [retry] = sessions.created
    assert retry["customer_email"] == "payer@example.com"
