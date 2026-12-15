# Copyright (c) 2021-2026, Abilian SAS & TCA
#
# SPDX-License-Identifier: AGPL-3.0-only

"""A PR agency whose own Business Wall is no longer ACTIVE carries no
partnership mandate on its clients' walls."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import TYPE_CHECKING

import sqlalchemy as sa

from app.enums import BWRoleType, BWStatus, BWType, InvitationStatus
from app.models.auth import User
from app.models.organisation import Organisation
from app.modules.bw.bw_activation.bw_cancellation import close_business_wall_locally
from app.modules.bw.bw_activation.models import (
    BusinessWall,
    Partnership,
    PartnershipStatus,
    RoleAssignment,
)
from app.modules.bw.bw_activation.user_utils import (
    get_manageable_business_walls_for_user,
    is_pr_agency,
    user_has_pr_partnership_on_bw,
)

if TYPE_CHECKING:
    from sqlalchemy.orm import Session


def _mk_user_org_bw(
    db_session: Session, name: str, bw_type: str
) -> tuple[User, Organisation, BusinessWall]:
    unique = uuid.uuid4().hex[:8]
    org = Organisation(name=f"{name} {unique}")
    db_session.add(org)
    db_session.flush()
    user = User(email=f"{name.lower()}-{unique}@example.com", active=True)
    user.organisation = org
    user.organisation_id = org.id
    db_session.add(user)
    db_session.flush()
    bw = BusinessWall(
        name=f"BW {name}",
        bw_type=bw_type,
        status=BWStatus.ACTIVE.value,
        owner_id=user.id,
        payer_id=user.id,
        organisation_id=org.id,
    )
    db_session.add(bw)
    db_session.flush()
    org.bw_id = bw.id
    org.bw_active = bw_type
    db_session.flush()
    return user, org, bw


def _agency_and_client(db_session: Session):
    agency_user, _, agency_bw = _mk_user_org_bw(db_session, "Agency", BWType.PR.value)
    _, _, client_bw = _mk_user_org_bw(db_session, "Client", BWType.MEDIA.value)
    db_session.add(
        Partnership(
            business_wall_id=client_bw.id,
            partner_bw_id=str(agency_bw.id),
            status=PartnershipStatus.ACTIVE.value,
            invited_by_user_id=client_bw.owner_id,
            invited_at=datetime.now(UTC),
        )
    )
    db_session.add(
        RoleAssignment(
            business_wall_id=client_bw.id,
            user_id=agency_user.id,
            role_type=BWRoleType.BWPRE.value,
            invitation_status=InvitationStatus.ACCEPTED.value,
        )
    )
    db_session.flush()
    return agency_user, agency_bw, client_bw


def test_active_agency_has_the_mandate(db_session: Session):
    agency_user, _, client_bw = _agency_and_client(db_session)

    assert is_pr_agency(agency_user.organisation)
    assert user_has_pr_partnership_on_bw(agency_user, client_bw)
    assert client_bw in get_manageable_business_walls_for_user(agency_user)


def test_suspended_agency_loses_the_mandate(db_session: Session):
    agency_user, agency_bw, client_bw = _agency_and_client(db_session)
    agency_bw.status = BWStatus.SUSPENDED.value
    db_session.flush()

    assert not is_pr_agency(agency_user.organisation)
    assert not user_has_pr_partnership_on_bw(agency_user, client_bw)
    assert client_bw not in get_manageable_business_walls_for_user(agency_user)


def test_closing_agency_wall_removes_its_client_partnerships_and_roles(
    db_session: Session,
):
    agency_user, agency_bw, client_bw = _agency_and_client(db_session)

    close_business_wall_locally(agency_bw, commit=False)
    db_session.flush()

    partnerships = db_session.scalars(
        sa.select(Partnership).where(Partnership.partner_bw_id == str(agency_bw.id))
    ).all()
    roles = db_session.scalars(
        sa.select(RoleAssignment).where(
            RoleAssignment.business_wall_id == client_bw.id,
            RoleAssignment.user_id == agency_user.id,
        )
    ).all()
    assert partnerships == []
    assert roles == []
