# Copyright (c) 2021-2026, Abilian SAS & TCA
#
# SPDX-License-Identifier: AGPL-3.0-only

"""Who reaches an offer that is not public, and what a re-rendered deposit
form does with the values it echoes back."""

from __future__ import annotations

import uuid
from typing import TYPE_CHECKING

import pytest

from app.enums import RoleEnum
from app.models.auth import Role, User
from app.models.lifecycle import PublicationStatus
from app.models.organisation import Organisation
from app.modules.biz.models import MissionStatus, ProjectOffer
from tests.c_e2e.conftest import make_authenticated_client

if TYPE_CHECKING:
    from flask import Flask
    from sqlalchemy.orm import Session

# Closes the quoted JS string in an Alpine `x-data` expression.
PAYLOAD = "x';alert(1);//"


@pytest.fixture
def press_role(db_session: Session) -> Role:
    role = Role(name=RoleEnum.PRESS_MEDIA.name, description=RoleEnum.PRESS_MEDIA.value)
    db_session.add(role)
    db_session.commit()
    return role


def _user(db_session: Session, role: Role, org: Organisation | None = None) -> User:
    user = User(email=f"offer_{uuid.uuid4().hex[:8]}@example.com", active=True)
    user.photo = b""
    user.organisation = org
    user.roles.append(role)
    db_session.add(user)
    db_session.commit()
    return user


@pytest.fixture
def org(db_session: Session) -> Organisation:
    org = Organisation(name="Offer Access Org")
    db_session.add(org)
    db_session.commit()
    return org


def _project(db_session: Session, owner: User, status: PublicationStatus):
    project = ProjectOffer(
        title="Projet retiré",
        description="Une description suffisamment longue.",
        status=status,
        mission_status=MissionStatus.OPEN,
        owner_id=owner.id,
    )
    db_session.add(project)
    db_session.commit()
    return project


@pytest.mark.parametrize(
    "status", [PublicationStatus.REJECTED, PublicationStatus.ARCHIVED]
)
def test_owner_reaches_applications_of_a_non_public_offer(
    app: Flask, db_session: Session, press_role: Role, status: PublicationStatus
):
    owner = _user(db_session, press_role)
    project = _project(db_session, owner, status)
    client = make_authenticated_client(app, owner)

    response = client.get(f"/biz/projects/{project.id}/applications")

    assert response.status_code == 200
    assert b"Projet retir" in response.data


def test_other_member_does_not_reach_a_non_public_offer(
    app: Flask, db_session: Session, press_role: Role
):
    owner = _user(db_session, press_role)
    project = _project(db_session, owner, PublicationStatus.REJECTED)
    client = make_authenticated_client(app, _user(db_session, press_role))

    assert client.get(f"/biz/projects/{project.id}").status_code == 404


def test_echoed_category_cannot_break_out_of_alpine_expression(
    app: Flask, db_session: Session, press_role: Role, org: Organisation
):
    client = make_authenticated_client(app, _user(db_session, press_role, org))

    response = client.post(
        "/biz/projects/new",
        data={"title": "", "description": "", "project_category": PAYLOAD},
    )

    html = response.get_data(as_text=True)
    assert response.status_code == 200
    assert "x-data='{ category: " in html
    assert "x&#39;;alert(1)" not in html
