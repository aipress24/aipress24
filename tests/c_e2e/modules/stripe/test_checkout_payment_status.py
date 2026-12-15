# Copyright (c) 2021-2026, Abilian SAS & TCA
#
# SPDX-License-Identifier: AGPL-3.0-only

"""A subscription Checkout activates its BW only once paid: a session
completed with a payment still pending (an async method) waits for
`checkout.session.async_payment_succeeded`."""

from __future__ import annotations

import uuid
from types import SimpleNamespace
from typing import TYPE_CHECKING

from app.enums import BWStatus, BWType
from app.models.auth import User
from app.models.organisation import Organisation
from app.modules.bw.bw_activation.models import BusinessWall
from app.modules.stripe.views.webhook import on_received_event

if TYPE_CHECKING:
    from sqlalchemy.orm import Session


def _draft(db_session: Session) -> BusinessWall:
    suffix = uuid.uuid4().hex[:8]
    org = Organisation(name=f"Async {suffix}")
    db_session.add(org)
    db_session.flush()
    owner = User(email=f"async-{suffix}@example.com", active=True)
    db_session.add(owner)
    db_session.flush()
    bw = BusinessWall(
        bw_type=BWType.PR.value,
        status=BWStatus.DRAFT.value,
        owner_id=owner.id,
        payer_id=owner.id,
        organisation_id=org.id,
    )
    db_session.add(bw)
    db_session.flush()
    return bw


def _event(event_type: str, bw: BusinessWall, payment_status: str):
    payload = {
        "id": "cs_async",
        "mode": "subscription",
        "client_reference_id": str(bw.id),
        "customer": "cus_async",
        "subscription": "sub_async",
        "payment_status": payment_status,
        "metadata": {},
    }
    return SimpleNamespace(
        id=f"evt_{event_type}", type=event_type, data=SimpleNamespace(object=payload)
    )


def test_an_unpaid_completed_session_leaves_the_wall_draft(db_session: Session):
    bw = _draft(db_session)

    on_received_event(_event("checkout.session.completed", bw, "unpaid"))

    assert bw.status == BWStatus.DRAFT.value


def test_the_async_payment_success_activates_the_wall(db_session: Session):
    bw = _draft(db_session)
    on_received_event(_event("checkout.session.completed", bw, "unpaid"))

    on_received_event(_event("checkout.session.async_payment_succeeded", bw, "paid"))

    assert bw.status == BWStatus.ACTIVE.value
