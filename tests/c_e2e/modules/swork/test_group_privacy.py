# Copyright (c) 2021-2026, Abilian SAS & TCA
#
# SPDX-License-Identifier: AGPL-3.0-only

"""A non-public group is reachable only by its owner and its members.

The group lists show public groups only; the detail page and the
join/leave action must apply the same rule.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from app.models.auth import KYCProfile, User
from app.modules.swork.models import Group
from app.modules.swork.views._common import is_group_member, join_group
from tests.c_e2e.conftest import make_authenticated_client

if TYPE_CHECKING:
    from flask import Flask
    from sqlalchemy.orm import Session


def _member(db_session: Session, email: str) -> User:
    user = User(email=email, first_name="A", last_name=email.split("@", maxsplit=1)[0])
    user.photo = b""
    user.active = True
    profile = KYCProfile(contact_type="PRESSE")
    profile.show_contact_details = {}
    user.profile = profile
    db_session.add_all([user, profile])
    db_session.commit()
    return user


@pytest.fixture
def owner(db_session: Session) -> User:
    return _member(db_session, "private_owner@example.com")


@pytest.fixture
def stranger(db_session: Session) -> User:
    return _member(db_session, "private_stranger@example.com")


def _group(db_session: Session, owner: User, privacy: str) -> Group:
    group = Group(
        name=f"Groupe {privacy}",
        description="Secret plans",
        owner=owner,
        privacy=privacy,
    )
    db_session.add(group)
    db_session.commit()
    return group


@pytest.mark.parametrize("privacy", ["private", "semi-public"])
def test_stranger_cannot_see_non_public_group(
    app: Flask, db_session: Session, owner: User, stranger: User, privacy: str
):
    group = _group(db_session, owner, privacy)
    client = make_authenticated_client(app, stranger)

    response = client.get(f"/swork/groups/{group.id}")

    assert response.status_code == 404


def test_stranger_cannot_join_private_group(
    app: Flask, db_session: Session, owner: User, stranger: User
):
    group = _group(db_session, owner, "private")
    client = make_authenticated_client(app, stranger)

    response = client.post(f"/swork/groups/{group.id}", data={"action": "toggle-join"})

    assert response.status_code == 404
    db_session.expire_all()
    assert not is_group_member(stranger, group)


def test_owner_sees_own_private_group(app: Flask, db_session: Session, owner: User):
    group = _group(db_session, owner, "private")
    client = make_authenticated_client(app, owner)

    response = client.get(f"/swork/groups/{group.id}")

    assert response.status_code == 200
    assert b"Groupe private" in response.data


def test_member_can_see_and_leave_private_group(
    app: Flask, db_session: Session, owner: User, stranger: User
):
    group = _group(db_session, owner, "private")
    join_group(stranger, group)
    db_session.commit()
    client = make_authenticated_client(app, stranger)

    assert client.get(f"/swork/groups/{group.id}").status_code == 200
    response = client.post(f"/swork/groups/{group.id}", data={"action": "toggle-join"})

    assert response.status_code == 200
    db_session.expire_all()
    assert not is_group_member(stranger, group)


def test_stranger_sees_and_joins_public_group(
    app: Flask, db_session: Session, owner: User, stranger: User
):
    group = _group(db_session, owner, "public")
    client = make_authenticated_client(app, stranger)

    assert client.get(f"/swork/groups/{group.id}").status_code == 200
    response = client.post(f"/swork/groups/{group.id}", data={"action": "toggle-join"})

    assert response.status_code == 200
    db_session.expire_all()
    assert is_group_member(stranger, group)
