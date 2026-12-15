# Copyright (c) 2021-2026, Abilian SAS & TCA
#
# SPDX-License-Identifier: AGPL-3.0-only

"""Closing a Business Wall marks it CANCELLED; SUSPENDED is left to
non-payment, which a later payment can undo."""

from __future__ import annotations

from typing import TYPE_CHECKING

from app.enums import BWStatus, BWType
from app.models.auth import User
from app.models.organisation import Organisation
from app.modules.bw.bw_activation.bw_cancellation import (
    close_business_wall_locally,
    reopen_business_wall,
)
from app.modules.bw.bw_activation.models import (
    BusinessWall,
    Subscription,
    SubscriptionStatus,
)
from app.modules.bw.bw_activation.user_utils import find_finalizable_bw_for_user

if TYPE_CHECKING:
    from sqlalchemy.orm import Session


def _paid_bw(db_session: Session) -> tuple[User, BusinessWall]:
    org = Organisation(name="Closing Org")
    db_session.add(org)
    db_session.flush()
    owner = User(email="closing-owner@example.com", active=True)
    owner.organisation = org
    owner.organisation_id = org.id
    db_session.add(owner)
    db_session.flush()
    bw = BusinessWall(
        name="Closing BW",
        bw_type=BWType.PR.value,
        status=BWStatus.ACTIVE.value,
        owner_id=owner.id,
        payer_id=owner.id,
        organisation_id=org.id,
    )
    db_session.add(bw)
    db_session.flush()
    db_session.add(
        Subscription(
            business_wall_id=bw.id,
            pricing_field="stripe",
            pricing_tier="t",
            monthly_price=0,
            annual_price=0,
            status=SubscriptionStatus.ACTIVE.value,
            stripe_subscription_id="sub_closing",
        )
    )
    org.bw_id = bw.id
    owner.selected_bw_id = bw.id
    db_session.flush()
    return owner, bw


def test_closing_marks_the_wall_cancelled(db_session: Session):
    owner, bw = _paid_bw(db_session)

    close_business_wall_locally(bw, commit=False)
    db_session.flush()

    assert bw.status == BWStatus.CANCELLED.value
    assert find_finalizable_bw_for_user(owner) is None


def test_a_closed_wall_can_be_reopened(db_session: Session):
    _owner, bw = _paid_bw(db_session)
    close_business_wall_locally(bw, commit=False)

    assert reopen_business_wall(bw)
    assert bw.status == BWStatus.ACTIVE.value
