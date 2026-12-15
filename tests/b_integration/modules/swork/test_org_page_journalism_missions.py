# Copyright (c) 2021-2026, Abilian SAS & TCA
#
# SPDX-License-Identifier: AGPL-3.0-only

"""Journalism missions on an organisation page are shown to journalists only,
as on the marketplace and on the mission's own page."""

from __future__ import annotations

import uuid
from typing import TYPE_CHECKING

import pytest

from app.enums import BWStatus, InvitationStatus, RoleEnum
from app.models.auth import Role, User
from app.models.lifecycle import PublicationStatus
from app.models.organisation import Organisation
from app.modules.biz.models import (
    ApplicationStatus,
    MissionCategory,
    MissionOffer,
    OfferApplication,
)
from app.modules.bw.bw_activation.models import BusinessWall, RoleAssignment
from app.modules.swork.views.organisation import OrgVM

if TYPE_CHECKING:
    from flask import Flask
    from sqlalchemy.orm import Session


def _user(db_session: Session, *roles: Role) -> User:
    user = User(email=f"u-{uuid.uuid4().hex[:8]}@example.com", active=True)
    user.roles.extend(roles)
    db_session.add(user)
    db_session.flush()
    return user


@pytest.fixture
def press_role(db_session: Session) -> Role:
    role = db_session.query(Role).filter_by(name=RoleEnum.PRESS_MEDIA.name).first()
    if role is None:
        role = Role(name=RoleEnum.PRESS_MEDIA.name, description="press")
        db_session.add(role)
        db_session.flush()
    return role


@pytest.fixture
def org_and_member(db_session: Session) -> tuple[Organisation, User]:
    owner = _user(db_session)
    member = _user(db_session)
    org = Organisation(name=f"Org {uuid.uuid4().hex[:6]}")
    db_session.add(org)
    db_session.flush()
    bw = BusinessWall(
        bw_type="media",
        status=BWStatus.ACTIVE.value,
        owner_id=owner.id,
        payer_id=owner.id,
        organisation_id=org.id,
        name=org.name,
    )
    db_session.add(bw)
    db_session.flush()
    org.bw_id = bw.id
    db_session.add(
        RoleAssignment(
            business_wall_id=bw.id,
            user_id=member.id,
            role_type="BWMi",
            invitation_status=InvitationStatus.ACCEPTED.value,
        )
    )
    db_session.flush()
    return org, member


def _missions(db_session: Session, org: Organisation, member: User) -> None:
    for category in (MissionCategory.JOURNALISME, MissionCategory.COMMUNICATION):
        mission = MissionOffer(
            owner=member,
            title=f"Mission {category.value}",
            category=category,
            status=PublicationStatus.PUBLIC,
            emitter_org_id=org.id,
        )
        db_session.add(mission)
        db_session.flush()
        db_session.add(
            OfferApplication(
                offer_id=mission.id,
                owner_id=member.id,
                status=ApplicationStatus.SELECTED,
            )
        )
    db_session.flush()


def test_non_journalist_sees_no_journalism_mission(
    app: Flask, db_session: Session, org_and_member
):
    org, member = org_and_member
    _missions(db_session, org, member)
    reader = _user(db_session)

    with app.test_request_context():
        vm = OrgVM(org)
        emitted = [m.title for m in vm.get_missions_emises(reader)]
        won = [m.title for m in vm.get_missions_remportees(reader)]

    assert emitted == ["Mission communication"]
    assert won == ["Mission communication"]


def test_journalist_sees_journalism_missions(
    app: Flask, db_session: Session, org_and_member, press_role: Role
):
    org, member = org_and_member
    _missions(db_session, org, member)
    reader = _user(db_session, press_role)

    with app.test_request_context():
        vm = OrgVM(org)
        emitted = {m.title for m in vm.get_missions_emises(reader)}
        won = {m.title for m in vm.get_missions_remportees(reader)}

    expected = {"Mission journalisme", "Mission communication"}
    assert emitted == expected
    assert won == expected
