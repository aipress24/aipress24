# Copyright (c) 2021-2026, Abilian SAS & TCA
#
# SPDX-License-Identifier: AGPL-3.0-only

"""Cancelling a Stripe-billed BW stops the subscription at the end of the
paid period: the BW stays active until Stripe ends it, and the dashboard
says until when."""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace
from typing import TYPE_CHECKING

import pytest
import stripe

from app.enums import BWStatus
from app.modules.bw.bw_activation.models import Subscription, SubscriptionStatus
from app.modules.stripe.views.webhook import on_customer_subscription_updated

if TYPE_CHECKING:
    from flask import Flask
    from flask.testing import FlaskClient
    from sqlalchemy.orm import Session

    from app.modules.bw.bw_activation.models import BusinessWall

SUB_ID = "sub_period_end"
PERIOD_END = datetime(2027, 2, 1, tzinfo=UTC)
REQUESTED_AT = datetime(2026, 12, 15, tzinfo=UTC)


def _stripe_subscription(*, cancelling: bool) -> dict:
    """A subscription in the shape of the pinned API version: the period
    end lives on the items."""
    return {
        "id": SUB_ID,
        "object": "subscription",
        "status": "active",
        "cancel_at_period_end": cancelling,
        "cancel_at": int(PERIOD_END.timestamp()) if cancelling else None,
        "canceled_at": int(REQUESTED_AT.timestamp()) if cancelling else None,
        "items": {"data": [{"current_period_end": int(PERIOD_END.timestamp())}]},
    }


@pytest.fixture
def paid_sub(db_session: Session, test_business_wall: BusinessWall) -> Subscription:
    sub = Subscription(
        business_wall_id=test_business_wall.id,
        status=SubscriptionStatus.ACTIVE.value,
        pricing_field="employee_count",
        pricing_tier="1-10",
        monthly_price=10,
        annual_price=100,
        stripe_customer_id="cus_period_end",
        stripe_subscription_id=SUB_ID,
    )
    db_session.add(sub)
    db_session.flush()
    return sub


@pytest.fixture
def stripe_answers(monkeypatch):
    """Stand in for Stripe: `modify` answers with the cancelling
    subscription, and records what it was asked."""
    calls: list[tuple[str, dict]] = []

    def modify(sub_id: str, **params):
        calls.append((sub_id, params))
        return _stripe_subscription(cancelling=True)

    monkeypatch.setattr(
        "app.modules.bw.bw_activation.routes.dashboard.load_stripe_api_key",
        lambda: True,
    )
    monkeypatch.setattr(stripe.Subscription, "modify", modify)
    return calls


class TestCancelRoute:
    def test_the_bw_stays_active_until_the_period_ends(
        self,
        authenticated_owner_client: FlaskClient,
        db_session: Session,
        test_business_wall: BusinessWall,
        paid_sub: Subscription,
        stripe_answers,
    ):
        response = authenticated_owner_client.post("/BW/cancel-subscription")

        assert response.headers["Location"] == "/BW/dashboard"
        assert stripe_answers == [(SUB_ID, {"cancel_at_period_end": True})]
        db_session.expire_all()
        assert test_business_wall.status == BWStatus.ACTIVE.value
        assert paid_sub.status == SubscriptionStatus.ACTIVE.value
        assert paid_sub.expires_at == PERIOD_END
        assert paid_sub.cancelled_at is not None

    def test_a_stripe_failure_changes_nothing(
        self,
        authenticated_owner_client: FlaskClient,
        db_session: Session,
        test_business_wall: BusinessWall,
        paid_sub: Subscription,
        monkeypatch,
    ):
        def refuse(sub_id: str, **params):
            msg = "Stripe unreachable"
            raise stripe.APIConnectionError(msg)

        monkeypatch.setattr(
            "app.modules.bw.bw_activation.routes.dashboard.load_stripe_api_key",
            lambda: True,
        )
        monkeypatch.setattr(stripe.Subscription, "modify", refuse)

        response = authenticated_owner_client.post("/BW/cancel-subscription")

        assert response.headers["Location"] == "/BW/dashboard"
        db_session.expire_all()
        assert test_business_wall.status == BWStatus.ACTIVE.value
        assert paid_sub.cancelled_at is None

    def test_the_dashboard_tells_until_when(
        self,
        app: Flask,
        authenticated_owner_client: FlaskClient,
        paid_sub: Subscription,
        stripe_answers,
    ):
        authenticated_owner_client.post("/BW/cancel-subscription")
        app.config["STRIPE_LIVE_ENABLED"] = True
        try:
            page = authenticated_owner_client.get("/BW/dashboard").text
        finally:
            app.config["STRIPE_LIVE_ENABLED"] = False

        assert "Abonnement résilié." in page
        assert "01/02/2027" in page
        assert "Résilier l&#39;abonnement" not in page


def _updated_event(data: dict):
    return SimpleNamespace(
        id="evt_sub_updated",
        type="customer.subscription.updated",
        data=SimpleNamespace(object=data),
    )


class TestSubscriptionUpdated:
    def test_records_the_next_renewal(self, db_session: Session, paid_sub):
        on_customer_subscription_updated(
            _updated_event(_stripe_subscription(cancelling=False))
        )

        assert paid_sub.expires_at == PERIOD_END
        assert paid_sub.cancelled_at is None

    def test_records_a_cancellation_made_in_the_stripe_portal(
        self, db_session: Session, paid_sub
    ):
        on_customer_subscription_updated(
            _updated_event(_stripe_subscription(cancelling=True))
        )

        assert paid_sub.expires_at == PERIOD_END
        assert paid_sub.cancelled_at == REQUESTED_AT

    def test_resuming_clears_the_cancellation(self, db_session: Session, paid_sub):
        paid_sub.cancelled_at = REQUESTED_AT

        on_customer_subscription_updated(
            _updated_event(_stripe_subscription(cancelling=False))
        )

        assert paid_sub.cancelled_at is None
