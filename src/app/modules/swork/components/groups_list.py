# Copyright (c) 2021-2024, Abilian SAS & TCA
#
# SPDX-License-Identifier: AGPL-3.0-only

from __future__ import annotations

from flask_super.registry import register
from sqlalchemy import select
from sqlalchemy.sql.functions import count

from app.flask.extensions import db
from app.flask.sqla import get_multi
from app.modules.swork.common import Directory
from app.modules.swork.models import PUBLIC_PRIVACY, Group
from app.modules.swork.settings import SWORK_LIST_LIMIT

from .base import BaseList, FilterByCity, FilterByDept


@register
class GroupsList(BaseList):
    """Filterable list of public groups."""

    def context(self):
        stmt = select(count(Group.id)).where(Group.privacy == PUBLIC_PRIVACY)
        item_count: int = db.session.scalar(stmt) or 0

        stmt = self.make_stmt()
        groups: list[Group] = list(db.session.scalars(stmt))

        directory = Directory(groups)

        return {
            "directory": directory,
            "count": item_count,
            "filters": self.get_filters(),
        }

    def get_filters(self):
        stmt = select(Group).where(Group.privacy == PUBLIC_PRIVACY)
        groups = get_multi(Group, stmt)
        return make_filters(groups)

    def get_base_statement(self):
        return (
            select(Group)
            .where(Group.privacy == PUBLIC_PRIVACY)
            .order_by(Group.name)
            .limit(SWORK_LIST_LIMIT)
        )

    def search_clause(self, search):
        return Group.name.ilike(f"%{search}%")


def make_filters(groups: list[Group]):
    return [
        FilterByCity(groups),
        FilterByDept(groups),
    ]
