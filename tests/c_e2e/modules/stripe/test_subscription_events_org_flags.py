# Copyright (c) 2021-2026, Abilian SAS & TCA
#
# SPDX-License-Identifier: AGPL-3.0-only

"""Subscription lifecycle events leave `Organisation.active` and
`Organisation.bw_active` alone: activation and closing write the BW link,
the admin owns `active`, and BW status carries the payment state."""

from __future__ import annotations

import uuid
from types import SimpleNamespace
from typing import TYPE_CHECKING

import pytest

from app.enums import BWStatus, BWType
from app.models.auth import User
from app.models.organisation import Organisation
from app.modules.bw.bw_activation.models import (
    BusinessWall,
    Subscription,
    SubscriptionStatus,
)
from app.modules.stripe.views.webhook import on_customer_subscription_updated
from app.services.stripe import _client
from tests.a_unit.services.stripe._fake_client import FakeStripeClient

if TYPE_CHECKING:
    from sqlalchemy.orm import Session


@pytest.fixture
def stub_stripe(monkeypatch):
    """Answer any Stripe read the handler makes, without the network: the
    product is the media one, which MICRO walls also buy."""
    fake = FakeStripeClient(
        customers={"cus_flags": {"email": "payer@example.com"}},
        products={
            "prod_media": SimpleNamespace(
                name="BW4Media", metadata={"reference": "BW4Media"}
            )
        },
    )
    monkeypatch.setattr(_client, "_default_client", fake)


def _micro_wall(db_session: Session, *, org_active: bool) -> tuple[Organisation, str]:
    suffix = uuid.uuid4().hex[:8]
    org = Organisation(name=f"Micro {suffix}", active=org_active)
    db_session.add(org)
    db_session.flush()
    owner = User(email=f"micro-{suffix}@example.com", active=True)
    db_session.add(owner)
    db_session.flush()
    bw = BusinessWall(
        bw_type=BWType.MICRO.value,
        status=BWStatus.ACTIVE.value,
        owner_id=owner.id,
        payer_id=owner.id,
        organisation_id=org.id,
    )
    db_session.add(bw)
    db_session.flush()
    sub_id = f"sub_{suffix}"
    db_session.add(
        Subscription(
            business_wall_id=bw.id,
            stripe_subscription_id=sub_id,
            status=SubscriptionStatus.ACTIVE.value,
            pricing_field="stripe",
            pricing_tier="t",
            monthly_price=0,
            annual_price=0,
        )
    )
    org.bw_id = bw.id
    org.bw_active = BWType.MICRO.value
    db_session.flush()
    return org, sub_id


def _updated_event(sub_id: str, status: str):
    payload = {
        "id": sub_id,
        "object": "subscription",
        "customer": "cus_flags",
        "status": status,
        "metadata": {},
        "items": {
            "data": [
                {
                    "plan": {"id": "price_media", "product": "prod_media"},
                    "current_period_start": 0,
                    "current_period_end": 0,
                }
            ]
        },
    }
    return SimpleNamespace(
        id="evt_flags",
        type="customer.subscription.updated",
        data=SimpleNamespace(object=payload),
    )


@pytest.mark.usefixtures("stub_stripe")
def test_past_due_keeps_the_organisation_active_and_typed(db_session: Session):
    org, sub_id = _micro_wall(db_session, org_active=True)

    on_customer_subscription_updated(_updated_event(sub_id, "past_due"))

    db_session.refresh(org)
    assert org.active is True
    assert org.bw_active == BWType.MICRO.value


@pytest.mark.usefixtures("stub_stripe")
def test_renewal_does_not_undo_an_admin_deactivation(db_session: Session):
    org, sub_id = _micro_wall(db_session, org_active=False)

    on_customer_subscription_updated(_updated_event(sub_id, "active"))

    db_session.refresh(org)
    assert org.active is False
    assert org.bw_active == BWType.MICRO.value
