# Copyright (c) 2021-2026, Abilian SAS & TCA
#
# SPDX-License-Identifier: AGPL-3.0-only

"""The groups directory: search by postcode, place filters, count, members."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from flask import g
from sqlalchemy import event

from app.flask.extensions import db
from app.models.auth import KYCProfile, User
from app.modules.swork.components.base import FilterByCity, FilterByDept
from app.modules.swork.components.groups_list import GroupsList
from app.modules.swork.models import Group
from app.modules.swork.views._common import join_group
from app.modules.swork.views.group import GroupVM

if TYPE_CHECKING:
    from flask import Flask
    from sqlalchemy.orm import Session


@pytest.fixture
def owner(db_session: Session) -> User:
    user = User(email="groups_list_owner@example.com", first_name="G", last_name="O")
    db_session.add(user)
    db_session.flush()
    return user


def _group(db_session: Session, owner: User, name: str, **kw) -> Group:
    group = Group(name=name, owner=owner, privacy=kw.pop("privacy", "public"), **kw)
    db_session.add(group)
    db_session.flush()
    return group


def _names(stmt) -> list[str]:
    return [group.name for group in db.session.scalars(stmt)]


def test_search_by_postcode_finds_the_group(
    app: Flask, db_session: Session, owner: User
):
    _group(db_session, owner, "Paris", zip_code="75001")
    _group(db_session, owner, "Lyon", zip_code="69001")

    with app.test_request_context():
        groups_list = GroupsList()
        groups_list.search = "75001"
        assert _names(groups_list.make_stmt()) == ["Paris"]


@pytest.mark.parametrize(
    ("filter_class", "values"),
    [(FilterByCity, ("Paris", "Lyon")), (FilterByDept, ("75", "69"))],
)
def test_place_filters_narrow_the_list(
    app: Flask, db_session: Session, owner: User, filter_class, values
):
    paris, lyon = values
    attr = "city" if filter_class is FilterByCity else "dept_code"
    _group(db_session, owner, "Paris", **{attr: paris})
    _group(db_session, owner, "Lyon", **{attr: lyon})

    with app.test_request_context():
        groups_list = GroupsList()
        place_filter = next(
            f for f in groups_list.filters if isinstance(f, filter_class)
        )
        index = place_filter.options.index(paris)
        groups_list.filter_states[place_filter.id][str(index)] = True
        assert _names(groups_list.make_stmt()) == ["Paris"]


def test_count_leaves_out_non_public_groups(
    app: Flask, db_session: Session, owner: User
):
    _group(db_session, owner, "Public")
    _group(db_session, owner, "Private", privacy="private")

    with app.test_request_context():
        ctx = GroupsList().context()

    assert ctx["count"] == 1


def test_every_filter_offered_narrows_the_list(app: Flask, db_session: Session):
    """No facet is shown that does nothing when ticked."""
    with app.test_request_context():
        filter_ids = {f.id for f in GroupsList().get_filters()}
    assert filter_ids == {"city", "dept"}


def test_group_members_load_their_cards_in_bounded_queries(
    app: Flask, db_session: Session, owner: User
):
    group = _group(db_session, owner, "Crowd")
    for i in range(12):
        profile = KYCProfile(contact_type="PRESSE")
        profile.show_contact_details = {}
        member = User(email=f"crowd{i}@example.com", first_name="M", last_name=str(i))
        member.profile = profile
        db_session.add_all([member, profile])
        db_session.flush()
        join_group(member, group)
    db_session.flush()
    db_session.expire_all()

    statements: list[str] = []

    def _capture(conn, cursor, statement, parameters, context, executemany):
        statements.append(statement)

    with app.test_request_context():
        g.user = owner
        vm = GroupVM(group)
        event.listen(db.engine, "before_cursor_execute", _capture)
        try:
            members = vm.get_members()
            for member in members:  # what group/main.j2 reads per member
                _ = member.full_name
                _ = member.fonction
        finally:
            event.remove(db.engine, "before_cursor_execute", _capture)

    assert len(members) == 12
    assert len(statements) < 6, "\n".join(statements)
