# Copyright (c) 2021-2026, Abilian SAS & TCA
#
# SPDX-License-Identifier: AGPL-3.0-only

"""Who may see a mission: Journalism missions are for journalists only.

One rule, in two forms: a predicate for a mission already loaded, and
query filters for a list. Every surface that shows missions uses one or
the other.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import sqlalchemy as sa

from app.enums import RoleEnum
from app.modules.biz.models import MissionCategory, MissionOffer
from app.services.roles import has_role

if TYPE_CHECKING:
    from flask_security.core import AnonymousUser

    from app.models.auth import User


def is_journalists_only(mission: MissionOffer) -> bool:
    """A Journalism mission, which only journalists may see."""
    return mission.category == MissionCategory.JOURNALISME


def may_see_mission(user: User | AnonymousUser, mission: MissionOffer) -> bool:
    """Whether `user` may see `mission` (status aside)."""
    return not is_journalists_only(mission) or has_role(user, RoleEnum.PRESS_MEDIA)


def visible_missions_filters(
    user: User | AnonymousUser,
) -> list[sa.ColumnElement[bool]]:
    """Query filters keeping the missions `user` may see (status aside)."""
    if has_role(user, RoleEnum.PRESS_MEDIA):
        return []
    return [
        sa.or_(
            MissionOffer.category.is_(None),
            MissionOffer.category != MissionCategory.JOURNALISME,
        )
    ]
