# Copyright (c) 2021-2024, Abilian SAS & TCA
#
# SPDX-License-Identifier: AGPL-3.0-only

"""Shared components for swork views."""

from __future__ import annotations

from typing import TYPE_CHECKING, cast

import sqlalchemy as sa
from attr import define
from flask import g
from sqlalchemy.orm import selectinload
from werkzeug.exceptions import NotFound

from app.flask.extensions import db
from app.flask.lib.view_model import ViewModel
from app.flask.routing import url_for
from app.flask.sqla import get_obj
from app.models.auth import User
from app.models.lifecycle import PublicationStatus
from app.modules.swork.models import PUBLIC_PRIVACY, Group, group_members_table


def card_load_options():
    """Loader options for what a member card reads: profile, org, roles."""
    return (
        selectinload(User.profile),
        selectinload(User.organisation),
        selectinload(User.roles),
    )


# Lazy imports to avoid circular import
# from app.services.social_graph import adapt
# from app.modules.wire.models import ArticlePost

if TYPE_CHECKING:
    from app.modules.swork.masked_fields import MaskFields
    from app.modules.wire.models import ArticlePost


# Member page tabs
MEMBER_TABS = [
    {"id": "profile", "label": "Profil"},
    {"id": "publications", "label": "Publications"},
    {"id": "messages", "label": "Messages"},
    # Ticket #0195 — Press Book : the articles for which the member
    # owns a PAID JUSTIFICATIF (« l'article va figurer à la rubrique
    # « Press Book » sur votre Profil »).
    {"id": "press-book", "label": "Press Book"},
    # {"id": "activities", "label": "Activités"},
    # {"id": "groups", "label": "Groupes"},
    {"id": "followees", "label": "Abonnements"},
    {"id": "followers", "label": "Abonnés"},
]

# Group page tabs
GROUP_TABS = [
    {"id": "wall", "label": "Wall"},
    {"id": "description", "label": "Description"},
    {"id": "members", "label": "Membres"},
]

# Fields that can be masked based on contact type
MASK_FIELDS = {
    "email": "email",
    "mobile": "tel_mobile",
    "email_relation_presse": "email_relation_presse",
}


@define
class PostVM(ViewModel):
    """ViewModel for ArticlePost."""

    def extra_attrs(self):
        article = cast("ArticlePost", self._model)

        if article.published_at:
            age = article.published_at.humanize(locale="fr")
        else:
            age = "(not set)"

        return {
            "author": UserVM(article.owner),
            "age": age,
            "summary": article.subheader,
            "likes": article.like_count,
            "replies": article.comment_count,
            "views": article.view_count,
        }


@define
class FollowerCardVM(ViewModel):
    """Light VM for a follower / followee card.

    Its `extra_attrs` is empty on purpose : the card templates (`m_user_list`,
    `member--aside.j2`) read only plain `User` fields/methods — `full_name`,
    `fonction`, `organisation_name`, `organisation`, `photo_image_signed_url`,
    `first_community` — which resolve via `__getattr__` on the wrapped User,
    and `url_for(vm)` unwraps to the User. No social-graph fan-out per card.
    """


@define
class UserVM(ViewModel):
    """ViewModel for User."""

    @property
    def user(self):
        return cast("User", self._model)

    def get_banner_url(self) -> str:
        return self.user.cover_image_signed_url()

    def extra_attrs(self):
        from app.modules.bw.bw_activation.user_utils import (
            get_business_wall_for_user,
        )
        from app.services.social_graph import adapt

        user = self.user

        # Resolve the active Business Wall for the organisation/user so the
        # member page can display and link to the BW when one exists.
        org = user.organisation
        active_bw = get_business_wall_for_user(user)
        # Fix for existing data where Organisation may not be
        # updated by joining a BW
        if org is None and active_bw is not None:
            org = active_bw.get_organisation()

        org_name = ""
        if active_bw and active_bw.name:
            org_name = active_bw.name
        elif org and org.name:
            org_name = org.name
        else:
            org_name = user.organisation_name

        return {
            "name": user.full_name,
            "fonction": user.fonction,
            "organisation_name": org_name,
            "organisation_url": url_for(org) if org else None,
            "image_url": user.photo_image_signed_url(),
            "is_following": adapt(g.user).is_following(user),
            "banner_url": self.get_banner_url(),
        }

    @property
    def followers(self) -> list:
        return self._lazy("followers", self.get_followers)

    @property
    def followees(self) -> list:
        return self._lazy("followees", self.get_followees)

    @property
    def posts(self) -> list:
        return self._lazy("posts", self.get_posts)

    @property
    def groups(self) -> list:
        return self._lazy("groups", self.get_groups)

    def get_groups(self) -> list[Group]:
        c = group_members_table.c
        stmt1 = sa.select(c.group_id).where(c.user_id == self.user.id)
        ids = db.session.scalars(stmt1)

        stmt2 = (
            sa.select(Group)
            .where(Group.id.in_(ids))
            .where(Group.privacy == PUBLIC_PRIVACY)
            .order_by(Group.name)
        )
        return list(db.session.scalars(stmt2))

    def get_followers(
        self, limit: int | None = None, order_by=None
    ) -> list[FollowerCardVM]:
        """The followers, by decreasing karma unless `order_by` says otherwise."""
        from app.services.social_graph import adapt

        followers: list[User] = adapt(self.user).get_followers(
            order_by=-User.karma if order_by is None else order_by,
            limit=limit,
            options=card_load_options(),
        )
        # Light cards, NOT recursive UserVMs : a follower card reads only plain
        # User fields (name / job_title / org / photo), so wrapping each in a
        # full UserVM (which would re-load that follower's own followers /
        # posts / groups) was the N+1 explosion. The card's job_title / org /
        # community-badge fields are eager-loaded above so they don't N+1.
        return FollowerCardVM.from_many(followers)

    def get_followees(self, limit: int | None = None) -> list[FollowerCardVM]:
        from app.services.social_graph import adapt

        followees: list[User] = adapt(self.user).get_followees(
            order_by=-User.karma, limit=limit, options=card_load_options()
        )
        return FollowerCardVM.from_many(followees)

    def get_posts(self) -> list[PostVM]:
        from sqlalchemy.orm import selectinload

        from app.modules.wip.models.comroom import Communique
        from app.modules.wire.models import ArticlePost

        # Fetch articles
        articles = list(
            db.session.scalars(
                sa.select(ArticlePost)
                .where(*self._public_posts_of(ArticlePost))
                .options(
                    selectinload(ArticlePost.owner),
                    selectinload(ArticlePost.publisher),
                )
                .order_by(ArticlePost.published_at.desc())
            )
        )

        # Fetch communiqués (press releases)
        communiques = list(
            db.session.scalars(
                sa.select(Communique)
                .where(*self._public_posts_of(Communique))
                .options(
                    selectinload(Communique.owner),
                    selectinload(Communique.publisher),
                )
                .order_by(Communique.published_at.desc())
            )
        )

        # Combine and sort by published_at (most recent first)
        all_posts = articles + communiques
        all_posts.sort(key=lambda p: p.published_at or p.created_at, reverse=True)

        return PostVM.from_many(all_posts)

    def count_posts(self) -> int:
        """Number of the posts `get_posts` returns, counted in the database."""
        from app.modules.wip.models.comroom import Communique
        from app.modules.wire.models import ArticlePost

        return sum(
            db.session.scalar(
                sa.select(sa.func.count())
                .select_from(model)
                .where(*self._public_posts_of(model))
            )
            or 0
            for model in (ArticlePost, Communique)
        )

    def _public_posts_of(self, model) -> list[sa.ColumnElement[bool]]:
        return [
            model.owner_id == self.user.id,
            model.status == PublicationStatus.PUBLIC,
        ]


def filter_email_mobile(user: User, target_user: User) -> MaskFields:
    """Return list of field names to be masked according to the logged user contact type.

    "contact_type" of the logged user can be from PRESSE to ETUDIANT.
    If this method does not find a mode (email) in the permitted list,
    the mode *may* be still allowed as FOLLOWEE contact type, in a later stage.
    """
    from app.modules.swork.masked_fields import MaskFields
    from app.services.social_graph import SocialUser, adapt

    mask_fields = MaskFields()

    # Without both profiles there is no contact type or consent to read.
    if not user.profile or not target_user.profile:
        for field in MASK_FIELDS.values():
            mask_fields.add_field(field)
        mask_fields.add_message("profile missing")
        return mask_fields

    contact_type = user.profile.contact_type
    user_allow = target_user.profile.show_contact_details

    for mode, field in MASK_FIELDS.items():
        key = f"{mode}_{contact_type}"
        if not user_allow.get(key):
            mask_fields.add_field(field)
            mask_fields.add_message(f"{mode} not allowed for {contact_type}")

    # Check followee permissions
    if not mask_fields.masked:
        mask_fields.add_message("no field masked")
        return mask_fields

    member_is_follower = None
    for mode in ("email", "mobile"):
        if MASK_FIELDS[mode] not in mask_fields.masked:
            mask_fields.add_message(f"{mode} already allowed")
            continue
        key_mode = f"{mode}_FOLLOWEE"
        if not user_allow.get(key_mode):
            mask_fields.add_message(f"{mode}: followees not allowed")
            continue
        if member_is_follower is None:
            member_user: SocialUser = adapt(target_user)
            member_is_follower = member_user.is_following(user)
        if not member_is_follower:
            mask_fields.add_message(f"{mode}: member is not a follower")
            continue
        mask_fields.remove_field(MASK_FIELDS[mode])
        mask_fields.add_message(f"{mode}: allowed because followee")

    return mask_fields


def get_visible_group(id: str, user: User) -> Group:
    """The group, if the user may see it: it is public, or theirs, or they
    belong to it. Any other group answers `NotFound`, as if it did not exist.
    """
    group = get_obj(id, Group)
    if (
        group.privacy == PUBLIC_PRIVACY
        or group.owner_id == user.id
        or is_group_member(user, group)
    ):
        return group
    raise NotFound


def is_group_member(user: User, group: Group) -> bool:
    """Check if user is a member of the group."""
    table = group_members_table
    c = table.c
    stmt = sa.select(table).where(c.user_id == user.id, c.group_id == group.id)
    rows = db.session.execute(stmt)
    return len(list(rows)) == 1


def join_group(user: User, group: Group) -> None:
    """Add user to group."""
    from app.services.activity_stream import ActivityType, post_activity

    table = group_members_table
    stmt = sa.insert(table).values(user_id=user.id, group_id=group.id)
    db.session.execute(stmt)
    post_activity(ActivityType.Join, user, group)


def leave_group(user: User, group: Group) -> None:
    """Remove user from group."""
    from app.services.activity_stream import ActivityType, post_activity

    table = group_members_table
    c = table.c
    stmt = sa.delete(table).where(c.user_id == user.id, c.group_id == group.id)
    db.session.execute(stmt)
    post_activity(ActivityType.Leave, user, group)
