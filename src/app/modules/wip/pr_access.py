# Copyright (c) 2021-2026, Abilian SAS & TCA
#
# SPDX-License-Identifier: AGPL-3.0-only

"""Helpers gating access to WIP rooms (Com'room and Newsroom).

Com'room is where any non-journalist organisation publishes press releases.
It is therefore open to every community role except ``PRESS_MEDIA``, whose
members author articles via Newsroom instead.

Newsroom is primarily for ``PRESS_MEDIA`` (journalists), but is also open
to users acting as PR managers for another Business Wall (e.g. for proposing
sujets).
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from typing import TYPE_CHECKING

from werkzeug.exceptions import Forbidden

from app.enums import BWRoleType, BWType, InvitationStatus, ProfileEnum, RoleEnum
from app.modules.bw.bw_activation.models import PermissionType
from app.modules.bw.bw_activation.user_utils import (
    get_selected_business_wall_for_user,
    pr_manager_roles,
    user_has_pr_partnership_on_bw,
)
from app.services.roles import has_role

if TYPE_CHECKING:
    from app.models.auth import User
    from app.modules.bw.bw_activation.models import BusinessWall

# Injectable default loader -- callers in tests can pass a fake.
BWLoader = Callable[["User"], "BusinessWall | None"]

# Community roles that grant access to Com'room. `PRESS_MEDIA` (journalists)
# is intentionally excluded — they use Newsroom.
COMROOM_COMMUNITY_ROLES: frozenset[RoleEnum] = frozenset(
    {
        RoleEnum.ACADEMIC,
        RoleEnum.EXPERT,
        RoleEnum.PRESS_RELATIONS,
        RoleEnum.TRANSFORMER,
    }
)


EVENTROOM_COMMUNITY_ROLES: frozenset[RoleEnum] = frozenset(
    {
        RoleEnum.ACADEMIC,
        RoleEnum.EXPERT,
        RoleEnum.PRESS_MEDIA,
        RoleEnum.PRESS_RELATIONS,
        RoleEnum.TRANSFORMER,
    }
)


_NON_ARTICLE_PROFILES: frozenset[str] = frozenset(
    {
        ProfileEnum.PM_DIR_SYND.name,
        ProfileEnum.PM_DIR_INST.name,
        ProfileEnum.PM_JR_INST.name,
    }
)

_NON_ARTICLE_BW_TYPES: frozenset[str] = frozenset(
    {
        BWType.UNION.value,
        BWType.CORPORATE_MEDIA.value,
    }
)


def _is_union_press_asso_user(user: User) -> bool:
    """True if user is a Press Asso / Union director (PM_DIR_SYND) or
    belongs to an organisation with an active Union BW."""
    profile = getattr(user, "profile", None)
    if getattr(profile, "profile_code", None) == ProfileEnum.PM_DIR_SYND.name:
        return True
    org = getattr(user, "organisation", None)
    return getattr(org, "bw_active", None) == BWType.UNION.value


def user_can_access_comroom(
    user: User,
    *,
    bw_loader: BWLoader = get_selected_business_wall_for_user,
) -> bool:
    """True if `user` may author press releases in Com'room."""
    if not user or user.is_anonymous:
        return False
    if has_role(user, [role.name for role in COMROOM_COMMUNITY_ROLES]):
        return True
    if _is_union_press_asso_user(user):
        return True
    return user_is_acting_as_pr_manager(user, bw_loader=bw_loader)


def user_can_access_eventroom(
    user: User,
    *,
    bw_loader: BWLoader = get_selected_business_wall_for_user,
) -> bool:
    """True if `user` may author events in Eventroom."""
    if not user or user.is_anonymous:
        return False

    if has_role(user, [role.name for role in EVENTROOM_COMMUNITY_ROLES]):
        return True
    return user_is_acting_as_pr_manager(user, bw_loader=bw_loader)


def user_can_access_newsroom(user: User) -> bool:
    """True if `user` may access Newsroom.

    Journalists only. PR managers and Press Asso (`union`) users do not
    have Newsroom access.
    """
    if not user or user.is_anonymous:
        return False
    if _is_union_press_asso_user(user):
        return False
    return has_role(user, [RoleEnum.PRESS_MEDIA])


def user_can_author_articles(user: User) -> bool:
    """True if user may author and publish articles.

    Requires Newsroom access (PRESS_MEDIA, not UNION), and excludes
    Corporate Media (PM_DIR_INST / PM_JR_INST or corporate_media BW),
    which may use Newsroom workflows (sujets, commandes, avis d'enquête)
    but cant publish or monetize articles on NEWS.
    """
    if not user_can_access_newsroom(user):
        return False
    profile = getattr(user, "profile", None)
    if getattr(profile, "profile_code", None) in _NON_ARTICLE_PROFILES:
        return False
    org = getattr(user, "organisation", None)
    return getattr(org, "bw_active", None) not in _NON_ARTICLE_BW_TYPES


_COMMANDE_PROFILES: frozenset[str] = frozenset(
    {
        ProfileEnum.PM_DIR.name,
        ProfileEnum.PM_DIR_INST.name,
        ProfileEnum.PM_JR_CP_SAL.name,
        ProfileEnum.PM_JR_PIG.name,
        ProfileEnum.PM_JR_CP_ME.name,
        ProfileEnum.PM_JR_ME.name,
    }
)


def user_sees_commandes_tile(
    user: User,
    *,
    bw_loader: BWLoader = get_selected_business_wall_for_user,
) -> bool:
    """True if the Newsroom shows `user` the Commandes tile.

    The commande routes themselves stay open to every journalist: the
    application does not filter who places a commande
    (`notes/specs/cycle-sujet-commande.md`, §1).
    """
    if not user_can_access_newsroom(user):
        return False
    profile = getattr(user, "profile", None)
    if getattr(profile, "profile_code", None) not in _COMMANDE_PROFILES:
        return False
    bw = bw_loader(user)
    return bw is not None and bw.bw_type != BWType.UNION.value


def user_is_acting_as_pr_manager(
    user: User,
    *,
    bw_loader: BWLoader = get_selected_business_wall_for_user,
) -> bool:
    """True if `user` is currently acting as PR manager for another BW.

    A user is "acting as PR manager" if they have selected a Business Wall
    that is not their own and they have a PR manager role (BWPRI or BWPRE)
    on that Business Wall.
    """
    if not user or user.is_anonymous:
        return False
    if not user.is_managing_another_bw:
        return False

    # Check if user has PR role on the selected BW
    bw = bw_loader(user)
    if not bw:
        return False

    return _bw_grants_pr_manager_role(
        bw, user.id, pr_manager_roles(user)
    ) or user_has_pr_partnership_on_bw(user, bw)


_PR_ROLES = (BWRoleType.BWPRI.value, BWRoleType.BWPRE.value)


def _bw_grants_pr_manager_role(bw, user_id, pr_roles: Iterable[str]) -> bool:
    """Pure check: does the BW have an accepted `pr_roles` assignment for user_id?"""
    accepted = InvitationStatus.ACCEPTED.value
    for assignment in bw.role_assignments:
        if (
            assignment.user_id == user_id
            and assignment.invitation_status == accepted
            and assignment.role_type in pr_roles
        ):
            return True
    return False


def user_has_mission(
    user: User,
    mission: PermissionType,
    *,
    bw_loader: BWLoader = get_selected_business_wall_for_user,
) -> bool:
    """True if `user` has the specified mission on the currently selected BW.

    Always True for BW owners. For others, checks the active RoleAssignment
    and its granted permissions.
    """
    if not user or user.is_anonymous:
        return False

    bw = bw_loader(user)
    if not bw:
        return False

    lapsed = set(_PR_ROLES) - set(pr_manager_roles(user))
    if _bw_grants_mission(bw, user.id, mission, ignored_roles=lapsed):
        return True
    return user_has_pr_partnership_on_bw(user, bw) and bool(
        (getattr(bw, "missions", None) or {}).get(mission.value, False)
    )


def _bw_grants_mission(
    bw, user_id, mission: PermissionType, *, ignored_roles: Iterable[str] = ()
) -> bool:
    """Pure check: BW owners have all missions; otherwise check the accepted
    assignments whose role is not in `ignored_roles`."""
    if bw.owner_id == user_id:
        return True

    accepted = InvitationStatus.ACCEPTED.value
    for assignment in bw.role_assignments:
        if (
            assignment.user_id == user_id
            and assignment.invitation_status == accepted
            and assignment.role_type not in ignored_roles
        ):
            for perm in assignment.permissions:
                if perm.permission_type == mission.value and perm.is_granted:
                    return True

    return False


def pr_manager_missing_mission(
    bws: Iterable[BusinessWall], user_id: int, mission: PermissionType
) -> bool:
    """True if `user_id` is a PR manager on `bws` but none grants `mission`.

    Reproduces the room ``before_request`` gate (acting as a PR manager without
    the granular mission) for a caller that targets an organisation's Business
    Wall(s) *directly*, rather than the session-selected one — the public API's
    on-behalf publish path. If the user holds a PR-manager role (``BWPRi`` /
    ``BWPRe``) on any of the org's Business Walls, they must also hold `mission`
    on at least one of them; reaching the org purely via ownership or an agency
    partnership (no PR-manager role) returns ``False`` (no mission required),
    matching the portal — where only a *delegated* PR manager is mission-gated.
    """
    role_bws = [bw for bw in bws if _bw_grants_pr_manager_role(bw, user_id, _PR_ROLES)]
    return bool(role_bws) and not any(
        _bw_grants_mission(bw, user_id, mission) for bw in role_bws
    )


def check_mission(
    user: User,
    mission: PermissionType,
    *,
    bw_loader: BWLoader = get_selected_business_wall_for_user,
) -> None:
    """Abort with 403 if `user` is an acting PR manager without `mission`."""
    if user_is_acting_as_pr_manager(user, bw_loader=bw_loader) and not user_has_mission(
        user, mission, bw_loader=bw_loader
    ):
        raise Forbidden
