# Copyright (c) 2021-2026, Abilian SAS & TCA
#
# SPDX-License-Identifier: AGPL-3.0-only

"""A checkout that would give an organisation a second paid subscription
changes nothing locally: the wall keeps the subscription it has."""

from __future__ import annotations

import uuid
from typing import TYPE_CHECKING

from app.enums import BWStatus, BWType
from app.models.auth import User
from app.models.organisation import Organisation
from app.modules.bw.bw_activation.activate_bw import activate_bw_from_checkout
from app.modules.bw.bw_activation.models import (
    BusinessWall,
    Subscription,
    SubscriptionStatus,
)

if TYPE_CHECKING:
    from sqlalchemy.orm import Session


def _org(db_session: Session) -> tuple[User, Organisation]:
    suffix = uuid.uuid4().hex[:8]
    org = Organisation(name=f"Dup {suffix}")
    db_session.add(org)
    db_session.flush()
    owner = User(email=f"dup-{suffix}@example.com", active=True)
    db_session.add(owner)
    db_session.flush()
    return owner, org


def _wall(
    db_session: Session,
    owner: User,
    org: Organisation,
    *,
    status: str,
    sub_status: str,
    stripe_sub_id: str | None,
) -> BusinessWall:
    bw = BusinessWall(
        name="Dup BW",
        bw_type=BWType.PR.value,
        status=status,
        owner_id=owner.id,
        payer_id=owner.id,
        organisation_id=org.id,
    )
    db_session.add(bw)
    db_session.flush()
    db_session.add(
        Subscription(
            business_wall_id=bw.id,
            status=sub_status,
            stripe_subscription_id=stripe_sub_id,
            pricing_field="stripe",
            pricing_tier="t",
            monthly_price=0,
            annual_price=0,
        )
    )
    db_session.flush()
    return bw


def test_a_second_checkout_for_an_active_wall_keeps_the_first_subscription(
    db_session: Session,
):
    owner, org = _org(db_session)
    bw = _wall(
        db_session,
        owner,
        org,
        status=BWStatus.ACTIVE.value,
        sub_status=SubscriptionStatus.ACTIVE.value,
        stripe_sub_id="sub_first",
    )
    org.bw_id = bw.id
    db_session.flush()

    activate_bw_from_checkout(
        bw=bw,
        customer_id="cus_x",
        subscription_id="sub_second",
        checkout_session_id="cs_second",
    )
    db_session.flush()

    assert bw.subscription.stripe_subscription_id == "sub_first"
    assert bw.subscription.stripe_checkout_session_id is None


def test_a_checkout_for_a_second_wall_of_the_organisation_changes_nothing(
    db_session: Session,
):
    owner, org = _org(db_session)
    active_bw = _wall(
        db_session,
        owner,
        org,
        status=BWStatus.ACTIVE.value,
        sub_status=SubscriptionStatus.ACTIVE.value,
        stripe_sub_id="sub_active",
    )
    org.bw_id = active_bw.id
    draft = _wall(
        db_session,
        owner,
        org,
        status=BWStatus.DRAFT.value,
        sub_status=SubscriptionStatus.PENDING.value,
        stripe_sub_id=None,
    )

    activate_bw_from_checkout(
        bw=draft,
        customer_id="cus_y",
        subscription_id="sub_duplicate",
        checkout_session_id="cs_duplicate",
    )
    db_session.flush()

    assert draft.status == BWStatus.DRAFT.value
    assert draft.subscription.status == SubscriptionStatus.PENDING.value
    assert draft.subscription.stripe_subscription_id is None
    assert org.stripe_customer_id is None
    assert org.bw_id == active_bw.id
