# Copyright (c) 2021-2026, Abilian SAS & TCA
#
# SPDX-License-Identifier: AGPL-3.0-only

"""Tests for admin delete-bws view."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest
import stripe

from app.enums import BWStatus
from app.models.auth import User
from app.models.organisation import Organisation
from app.modules.admin.views.delete_bws import (
    StripeCancellationError,
    _cancel_stripe_subscriptions,
    _remove_all_bw,
)
from app.modules.bw.bw_activation.models import BusinessWall
from app.modules.bw.bw_activation.models.subscription import Subscription


class TestRemoveAllBw:
    """Test suite for the _remove_all_bw helper."""

    def test_remove_all_bw_deletes_records(self, db_session):
        """_remove_all_bw deletes all BusinessWalls and clears org fields."""
        org = Organisation(name="Test Org")
        user = User(email="test@example.com", organisation=org)
        db_session.add_all([org, user])
        db_session.flush()

        bw = BusinessWall(
            bw_type="media",
            status=BWStatus.ACTIVE.value,
            owner_id=int(user.id),
            payer_id=int(user.id),
            organisation_id=int(org.id),
            name="Test BW",
        )
        db_session.add(bw)
        org.bw_id = bw.id
        org.bw_active = "media"
        org.bw_name = "Test BW"
        db_session.commit()

        try:
            deleted_count = _remove_all_bw()

            assert deleted_count == 1
            assert db_session.query(BusinessWall).count() == 0
            assert user.selected_bw_id is None
            assert org.bw_id is None
            assert org.bw_active is None
            assert org.bw_name == ""
        finally:
            # _remove_all_bw commits; clean up the test user/org explicitly.
            db_session.delete(user)
            db_session.delete(org)
            db_session.commit()

    def test_remove_all_bw_no_records(self, db_session):
        """_remove_all_bw is a no-op when no BusinessWalls exist."""
        assert db_session.query(BusinessWall).count() == 0
        deleted_count = _remove_all_bw()
        assert deleted_count == 0


class TestCancelStripeSubscriptions:
    """Test suite for Stripe subscription cancellation."""

    def test_cancel_stripe_subscriptions_refuses_without_key(
        self, db_session, app, monkeypatch
    ):
        """A linked subscription cannot be cancelled without a Stripe key."""
        # `monkeypatch.setitem`, not a bare assignment: `app` is
        # session-scoped, so a plain write leaked `sk_test_dummy` into
        # every later test. It went unnoticed while
        # `cancel_stripe_subscription` swallowed the resulting « Invalid
        # API Key » and reported success anyway.
        monkeypatch.setitem(app.config, "STRIPE_SECRET_KEY", None)
        org = Organisation(name="Stripe Org")
        user = User(email="stripe@example.com", organisation=org)
        db_session.add_all([org, user])
        db_session.flush()

        bw = BusinessWall(
            bw_type="media",
            status=BWStatus.ACTIVE.value,
            owner_id=int(user.id),
            payer_id=int(user.id),
            organisation_id=int(org.id),
            name="Stripe BW",
        )
        db_session.add(bw)
        db_session.flush()

        sub = Subscription(
            business_wall_id=bw.id,
            status="active",
            pricing_field="stripe",
            pricing_tier="via_pricing_table",
            monthly_price=0,
            annual_price=0,
            stripe_subscription_id="sub_test_123",
        )
        db_session.add(sub)
        db_session.commit()

        try:
            with pytest.raises(StripeCancellationError):
                _cancel_stripe_subscriptions()
        finally:
            db_session.delete(sub)
            db_session.delete(bw)
            db_session.delete(user)
            db_session.delete(org)
            db_session.commit()

    def test_cancel_stripe_subscriptions_calls_stripe(
        self, db_session, app, monkeypatch
    ):
        """When Stripe is configured, it cancels linked subscriptions."""
        monkeypatch.setitem(app.config, "STRIPE_SECRET_KEY", "sk_test_dummy")
        org = Organisation(name="Stripe Org")
        user = User(email="stripe@example.com", organisation=org)
        db_session.add_all([org, user])
        db_session.flush()

        bw = BusinessWall(
            bw_type="media",
            status=BWStatus.ACTIVE.value,
            owner_id=int(user.id),
            payer_id=int(user.id),
            organisation_id=int(org.id),
            name="Stripe BW",
        )
        db_session.add(bw)
        db_session.flush()

        sub = Subscription(
            business_wall_id=bw.id,
            status="active",
            pricing_field="stripe",
            pricing_tier="via_pricing_table",
            monthly_price=0,
            annual_price=0,
            stripe_subscription_id="sub_test_456",
        )
        db_session.add(sub)
        db_session.commit()

        try:
            with patch("app.modules.admin.views.delete_bws.stripe") as mock_stripe:
                mock_stripe.Subscription = MagicMock()
                mock_stripe.Subscription.delete = MagicMock(
                    return_value={"id": "sub_test_456"}
                )
                cancelled = _cancel_stripe_subscriptions()
                assert cancelled == 1
                mock_stripe.Subscription.delete.assert_called_once_with("sub_test_456")
        finally:
            db_session.delete(sub)
            db_session.delete(bw)
            db_session.delete(user)
            db_session.delete(org)
            db_session.commit()


def _bw_with_stripe_subscription(db_session, sub_id: str) -> BusinessWall:
    org = Organisation(name="Billed Org")
    user = User(email="billed@example.com", organisation=org)
    db_session.add_all([org, user])
    db_session.flush()
    bw = BusinessWall(
        bw_type="media",
        status=BWStatus.ACTIVE.value,
        owner_id=int(user.id),
        payer_id=int(user.id),
        organisation_id=int(org.id),
        name="Billed BW",
    )
    db_session.add(bw)
    db_session.flush()
    db_session.add(
        Subscription(
            business_wall_id=bw.id,
            status="active",
            pricing_field="stripe",
            pricing_tier="via_pricing_table",
            monthly_price=0,
            annual_price=0,
            stripe_subscription_id=sub_id,
        )
    )
    db_session.flush()
    return bw


class TestRemoveAllBwKeepsBilledWalls:
    """Local walls stay while Stripe may still bill for them."""

    def test_refuses_without_stripe_key(self, db_session, app, monkeypatch):
        monkeypatch.setitem(app.config, "STRIPE_SECRET_KEY", None)
        bw = _bw_with_stripe_subscription(db_session, "sub_no_key")

        with pytest.raises(StripeCancellationError):
            _remove_all_bw()

        assert db_session.get(BusinessWall, bw.id) is not None

    def test_refuses_when_a_cancellation_fails(self, db_session, app, monkeypatch):
        monkeypatch.setitem(app.config, "STRIPE_SECRET_KEY", "sk_test_dummy")

        def refuse(sub_id: str) -> None:
            msg = f"No such subscription: {sub_id}"
            raise stripe.InvalidRequestError(msg, param="id")

        monkeypatch.setattr(stripe.Subscription, "delete", refuse)
        bw = _bw_with_stripe_subscription(db_session, "sub_refused")

        with pytest.raises(StripeCancellationError, match="sub_refused"):
            _remove_all_bw()

        assert db_session.get(BusinessWall, bw.id) is not None
