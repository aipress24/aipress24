# Copyright (c) 2021-2026, Abilian SAS & TCA
#
# SPDX-License-Identifier: AGPL-3.0-only

"""Joining an organisation makes the user a member of its Business Wall
and leaves the role invitations they have answered, or not yet answered,
as they are."""

from __future__ import annotations

from typing import TYPE_CHECKING

import sqlalchemy as sa

from app.enums import BWRoleType, BWStatus, InvitationStatus
from app.models.auth import KYCProfile, User
from app.models.organisation import Organisation
from app.modules.admin.invitations import add_invited_users
from app.modules.bw.bw_activation.models import BusinessWall, RoleAssignment
from app.modules.preferences.views.invitations import InvitationsView

if TYPE_CHECKING:
    from flask import Flask
    from sqlalchemy.orm import Session


def test_join_keeps_a_rejected_manager_role_rejected(app: Flask, db_session: Session):
    with app.test_request_context():
        owner = User(email="join-owner@example.com", active=True)
        org = Organisation(name="Join Org")
        db_session.add_all([owner, org])
        db_session.flush()
        bw = BusinessWall(
            name="Join BW",
            bw_type="media",
            owner_id=owner.id,
            payer_id=owner.id,
            organisation_id=org.id,
            status=BWStatus.ACTIVE.value,
        )
        db_session.add(bw)
        org.bw_id = bw.id
        user = User(email="join-member@example.com", active=True)
        db_session.add(user)
        db_session.flush()
        db_session.add(KYCProfile(user_id=user.id))
        db_session.add(
            RoleAssignment(
                business_wall_id=bw.id,
                user_id=user.id,
                role_type=BWRoleType.BWMI.value,
                invitation_status=InvitationStatus.REJECTED.value,
            )
        )
        add_invited_users(user.email, org.id, bw_id=bw.id)
        db_session.flush()

        InvitationsView()._join_organisation(user, str(org.id))

        rows = db_session.execute(
            sa.select(RoleAssignment.role_type, RoleAssignment.invitation_status)
            .where(RoleAssignment.business_wall_id == bw.id)
            .where(RoleAssignment.user_id == user.id)
        )
        statuses = dict(rows.tuples().all())
        assert user.organisation_id == org.id
        assert statuses == {
            BWRoleType.BWMI.value: InvitationStatus.REJECTED.value,
            "": InvitationStatus.ACCEPTED.value,
        }
