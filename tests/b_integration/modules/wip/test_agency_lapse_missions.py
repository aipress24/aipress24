# Copyright (c) 2026, Abilian SAS & TCA
#
# SPDX-License-Identifier: AGPL-3.0-only

"""An agency member's BWPRe role on a client wall carries missions and
the right to publish for the client only while the agency's own wall is
ACTIVE. Suspended for non-payment, the role stays but grants nothing;
reactivated, it grants again."""

from __future__ import annotations

import uuid
from typing import TYPE_CHECKING

import pytest

from app.enums import BWRoleType, BWStatus, BWType, InvitationStatus
from app.models.auth import User
from app.models.organisation import Organisation
from app.modules.bw.bw_activation.models import (
    BusinessWall,
    PermissionType,
    RoleAssignment,
    RolePermission,
)
from app.modules.bw.bw_activation.user_utils import can_user_publish_for
from app.modules.wip.pr_access import user_has_mission, user_is_acting_as_pr_manager

if TYPE_CHECKING:
    from sqlalchemy.orm import Session


def _org_with_wall(db_session: Session, name: str, bw_type: str):
    unique = uuid.uuid4().hex[:8]
    org = Organisation(name=f"{name} {unique}")
    db_session.add(org)
    db_session.flush()
    owner = User(email=f"{name.lower()}-{unique}@example.com", active=True)
    owner.organisation = org
    owner.organisation_id = org.id
    db_session.add(owner)
    db_session.flush()
    bw = BusinessWall(
        name=f"BW {name}",
        bw_type=bw_type,
        status=BWStatus.ACTIVE.value,
        owner_id=owner.id,
        payer_id=owner.id,
        organisation_id=org.id,
    )
    db_session.add(bw)
    db_session.flush()
    org.bw_id = bw.id
    org.bw_active = bw_type
    db_session.flush()
    return owner, org, bw


@pytest.fixture
def agency_member_on_client(db_session: Session):
    """An agency employee holding a BWPRe role, with the press-release
    mission, on a client's wall, which they have selected."""
    _, agency_org, agency_bw = _org_with_wall(db_session, "Agency", BWType.PR.value)
    _, client_org, client_bw = _org_with_wall(
        db_session, "Client", BWType.LEADERS_EXPERTS.value
    )
    member = User(email=f"pr-{uuid.uuid4().hex[:8]}@example.com", active=True)
    member.organisation = agency_org
    member.organisation_id = agency_org.id
    db_session.add(member)
    db_session.flush()
    assignment = RoleAssignment(
        business_wall_id=client_bw.id,
        user_id=member.id,
        role_type=BWRoleType.BWPRE.value,
        invitation_status=InvitationStatus.ACCEPTED.value,
    )
    db_session.add(assignment)
    db_session.flush()
    db_session.add(
        RolePermission(
            role_assignment_id=assignment.id,
            permission_type=PermissionType.PRESS_RELEASE.value,
            is_granted=True,
        )
    )
    member.selected_bw_id = client_bw.id
    db_session.flush()
    db_session.refresh(client_bw)
    return member, agency_bw, client_bw, client_org


def _rights(member: User, client_bw: BusinessWall, client_org: Organisation):
    def loader(_user):
        return client_bw

    return (
        user_is_acting_as_pr_manager(member, bw_loader=loader),
        user_has_mission(member, PermissionType.PRESS_RELEASE, bw_loader=loader),
        can_user_publish_for(member, client_org.id),
    )


def test_an_active_agency_member_works_for_the_client(
    db_session: Session, agency_member_on_client
):
    member, _, client_bw, client_org = agency_member_on_client

    assert _rights(member, client_bw, client_org) == (True, True, True)


def test_a_lapsed_agency_member_loses_the_client_and_regains_it(
    db_session: Session, agency_member_on_client
):
    member, agency_bw, client_bw, client_org = agency_member_on_client

    agency_bw.status = BWStatus.SUSPENDED.value
    db_session.flush()
    assert _rights(member, client_bw, client_org) == (False, False, False)

    agency_bw.status = BWStatus.ACTIVE.value
    db_session.flush()
    assert _rights(member, client_bw, client_org) == (True, True, True)
