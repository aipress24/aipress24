# Copyright (c) 2026, Abilian SAS & TCA
#
# SPDX-License-Identifier: AGPL-3.0-only

"""KYC profile updates by a logged-in user, which commit."""

from __future__ import annotations

import sqlalchemy as sa
from flask import g, session as flask_session
from flask_security import login_user
from svcs.flask import container

from app.models.auth import KYCProfile, Role, User
from app.modules.kyc.populate_profile import populate_json_field
from app.modules.kyc.views import _update_current_user_data, update_member
from app.services.sessions import SessionService

PROFILE_JSON_FIELDS = (
    "info_personnelle",
    "info_professionnelle",
    "match_making",
    "info_hobby",
    "business_wall",
)


def test_logged_in_user_minor_kyc_update_is_applied(app, db_session, monkeypatch):
    monkeypatch.setattr(
        "app.modules.kyc.views.generate_roles_map",
        lambda: {"PRESS_MEDIA": Role(name="PRESS_MEDIA")},
    )
    user = User(
        email="kyc-update@example.com",
        gender="F",
        first_name="Ada",
        last_name="Lovelace",
    )
    # A profile that has been through the KYC, as `_clone_with_answers`
    # expects: every survey field present.
    user.profile = KYCProfile(
        profile_id="P002",
        profile_community="PRESS_MEDIA",
        **{name: populate_json_field(name, {}) for name in PROFILE_JSON_FIELDS},
    )
    db_session.add(user)
    db_session.flush()
    session_service = container.get(SessionService)

    with app.test_request_context():
        login_user(user)
        g.user = user
        flask_session["session_id"] = "test-kyc-update-session"
        session_service.set("profile_id", "P002")
        session_service.set(
            "form_raw_results",
            {
                # Same identity, so no moderator validation is needed.
                "civilite": "F",
                "first_name": "Ada",
                "last_name": "Lovelace",
                "tel_mobile": "0601020304",
            },
        )
        assert _update_current_user_data() == ""

    assert db_session.get(User, user.id).tel_mobile == "0601020304"


def test_a_change_of_community_awaits_a_moderator(app, db_session, monkeypatch):
    """A communicant who picks a journalist profile keeps their role.

    The answers are the same, so no survey field is critical: the change
    of community alone must send it to a moderator.
    """
    press_media = Role(name="PRESS_MEDIA")
    press_relations = Role(name="PRESS_RELATIONS")
    monkeypatch.setattr(
        "app.modules.kyc.views.generate_roles_map",
        lambda: {"PRESS_MEDIA": press_media, "PRESS_RELATIONS": press_relations},
    )
    user = User(
        email="kyc-community@example.com",
        gender="F",
        first_name="Ada",
        last_name="Lovelace",
        active=True,
    )
    user.roles.append(press_relations)
    user.profile = KYCProfile(
        profile_id="P010",
        profile_community="COMMUNICANTS",
        **{name: populate_json_field(name, {}) for name in PROFILE_JSON_FIELDS},
    )
    db_session.add(user)
    db_session.flush()

    with app.test_request_context():
        login_user(user)
        g.user = user
        answers = {"civilite": "F", "first_name": "Ada", "last_name": "Lovelace"}
        assert update_member(user, "P003", answers) == ""

    member = db_session.get(User, user.id)
    assert [role.name for role in member.roles] == ["PRESS_RELATIONS"]
    assert member.profile.profile_id == "P010"
    clone = db_session.scalar(sa.select(User).where(User.cloned_user_id == user.id))
    assert clone is not None
    assert not clone.active
    assert [role.name for role in clone.roles] == ["PRESS_MEDIA"]
