# Copyright (c) 2026, Abilian SAS & TCA
#
# SPDX-License-Identifier: AGPL-3.0-only

"""The level of detail of a member's public profile."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from app.models.auth import KYCProfile, User
from app.modules.kyc.populate_profile import populate_json_field
from tests.c_e2e.conftest import make_authenticated_client

if TYPE_CHECKING:
    from flask import Flask
    from sqlalchemy.orm import Session

PROFILE_JSON_FIELDS = (
    "info_personnelle",
    "info_professionnelle",
    "match_making",
    "info_hobby",
    "business_wall",
)


@pytest.fixture
def member(db_session: Session) -> User:
    user = User(email="level@example.com", active=True, first_name="Ada")
    user.profile = KYCProfile(
        profile_id="P002",
        profile_community="PRESS_MEDIA",
        display_level=1,
        **{name: populate_json_field(name, {}) for name in PROFILE_JSON_FIELDS},
    )
    db_session.add(user)
    db_session.commit()
    return user


def test_the_member_sets_the_level(app: Flask, db_session: Session, member: User):
    client = make_authenticated_client(app, member)

    response = client.post("/kyc/profil_groups/0")

    assert response.status_code == 200
    assert response.json is not None
    assert response.json["kycgroups"]
    db_session.refresh(member.profile)
    assert member.profile.display_level == 0


def test_a_get_does_not_change_the_level(app: Flask, db_session: Session, member: User):
    client = make_authenticated_client(app, member)

    response = client.get("/kyc/profil_groups/0")

    assert response.status_code == 405
    db_session.refresh(member.profile)
    assert member.profile.display_level == 1


def test_an_anonymous_visitor_has_no_level_to_set(app: Flask):
    response = app.test_client().post("/kyc/profil_groups/1")

    assert response.status_code in {302, 401}


def test_the_settings_page_posts_the_level(app: Flask, member: User):
    client = make_authenticated_client(app, member)

    page = client.get("/preferences/profile").get_data(as_text=True)

    assert "method: 'POST'" in page
    assert 'x-ref="levelForm"' in page
