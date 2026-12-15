# Copyright (c) 2021-2024, Abilian SAS & TCA
#
# SPDX-License-Identifier: AGPL-3.0-only

from __future__ import annotations

from typing import ClassVar

import sqlalchemy as sa
from sqlalchemy.orm import Mapped, mapped_column

from app.models.auth import User
from app.models.base import Base
from app.models.mixins import Addressable, IdMixin, LifeCycleMixin, Owned
from app.services.html_sanitize import SanitizedHTML

# The one privacy value that lists a group and lets anyone open and join it.
PUBLIC_PRIVACY = "public"


class Group(IdMixin, Owned, LifeCycleMixin, Addressable, Base):
    __tablename__ = "soc_group"

    name: Mapped[str] = mapped_column(index=True)
    privacy: Mapped[str] = mapped_column(default="private")
    # Description — Quill-rendered HTML; sanitize on write.
    description: Mapped[str] = mapped_column(SanitizedHTML, default="")

    logo_url: Mapped[str] = mapped_column(default="")
    cover_image_url: Mapped[str] = mapped_column(default="")

    num_members: Mapped[int] = mapped_column(default=0)
    num_posts: Mapped[int] = mapped_column(default=0)

    class AdminMeta:
        list_fields: ClassVar = ["name", "num_members", "karma"]


group_members_table = sa.Table(
    "soc_group_members",
    Base.metadata,
    sa.Column(
        "user_id",
        sa.Integer,
        sa.ForeignKey(User.id, onupdate="CASCADE", ondelete="CASCADE"),
    ),
    sa.Column(
        "group_id",
        sa.BigInteger,
        sa.ForeignKey(Group.id, onupdate="CASCADE", ondelete="CASCADE"),
    ),
    sa.Column("role", sa.UnicodeText, nullable=False, default="member"),
    sa.UniqueConstraint("user_id", "group_id"),
)

group_exclusions_table = sa.Table(
    "soc_group_exclusions",
    Base.metadata,
    sa.Column(
        "user_id",
        sa.Integer,
        sa.ForeignKey(User.id, onupdate="CASCADE", ondelete="CASCADE"),
    ),
    sa.Column(
        "group_id",
        sa.BigInteger,
        sa.ForeignKey(Group.id, onupdate="CASCADE", ondelete="CASCADE"),
    ),
    sa.UniqueConstraint("user_id", "group_id"),
)
