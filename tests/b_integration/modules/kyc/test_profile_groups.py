# Copyright (c) 2026, Abilian SAS & TCA
#
# SPDX-License-Identifier: AGPL-3.0-only

"""What a member's profile shows: to other members, and to moderators."""

from __future__ import annotations

from typing import TYPE_CHECKING

from app.models.auth import KYCProfile, User
from app.modules.kyc.populate_profile import populate_json_field
from app.modules.kyc.survey_model import get_survey_fields
from app.modules.kyc.views import MASKED_DATA, admin_info_context, public_info_context
from app.modules.swork.masked_fields import MaskFields

if TYPE_CHECKING:
    from sqlalchemy.orm import Session

PROFILE_JSON_FIELDS = (
    "info_personnelle",
    "info_professionnelle",
    "match_making",
    "info_hobby",
    "business_wall",
)


def _member(db_session: Session, *, display_level: int) -> User:
    user = User(
        email="profile-groups@example.com",
        first_name="Ada",
        last_name="Lovelace",
        gender="F",
        tel_mobile="0601020304",
        email_secours="backup@example.com",
    )
    user.profile = KYCProfile(
        profile_id="P002",
        display_level=display_level,
        **{name: populate_json_field(name, {}) for name in PROFILE_JSON_FIELDS},
    )
    db_session.add(user)
    db_session.flush()
    return user


def _shown(context: dict) -> dict[str, str]:
    """Field name -> value, as the page lists them."""
    names = {field.id: field.name for field in get_survey_fields()}
    return {names[field_id]: value for field_id, value in context["results"].items()}


def test_members_see_the_level_the_member_chose(db_session: Session):
    user = _member(db_session, display_level=0)
    masks = MaskFields()
    masks.add_field("tel_mobile")
    masks.add_message("masqué")

    context = public_info_context(user, masks)

    shown = _shown(context)
    assert shown["first_name"] == "Ada"
    assert shown["tel_mobile"] == MASKED_DATA
    assert "civilite" not in shown  # not a level-0 field
    assert "email_secours" not in shown
    assert context["masked_story"] == "masqué"


def test_moderators_see_every_field(db_session: Session):
    user = _member(db_session, display_level=0)

    context = admin_info_context(user)

    shown = _shown(context)
    assert shown["first_name"] == "Ada"
    assert shown["tel_mobile"] == "0601020304"
    assert shown["email_secours"] == "backup@example.com"
    assert "civilite" in shown
    assert "masked_story" not in context
