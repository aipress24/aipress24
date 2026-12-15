# Copyright (c) 2021-2026, Abilian SAS & TCA
#
# SPDX-License-Identifier: AGPL-3.0-only

"""A member page reads what it shows: counts for the tab labels, the
followers sample on the full page only, the press book on its own tab."""

from __future__ import annotations

from typing import TYPE_CHECKING

import arrow
import pytest
from sqlalchemy import event

from app.flask.extensions import db
from app.models.auth import KYCProfile, User
from app.models.lifecycle import PublicationStatus
from app.modules.wire.models import ArticlePost
from app.services.social_graph import adapt
from tests.c_e2e.conftest import make_authenticated_client

if TYPE_CHECKING:
    from flask import Flask
    from sqlalchemy.orm import Session

# The query listing every follower of a member.
FOLLOWERS_LIST_MARK = (
    "SELECT soc_following_users.follower_id \nFROM soc_following_users \n"
    "WHERE soc_following_users.followee_id = ?"
)
# A read of the member's own articles or communiqués.
POSTS_MARKS = ("cnt_base.owner_id = ?", "crm_communique.owner_id = ?")


def _member(db_session: Session, email: str) -> User:
    user = User(email=email, first_name="M", last_name=email[:6], active=True)
    user.photo = b""
    profile = KYCProfile(
        contact_type="PRESSE", profile_id="P001", profile_community="PRESS_MEDIA"
    )
    profile.show_contact_details = {}
    user.profile = profile
    db_session.add_all([user, profile])
    db_session.flush()
    return user


@pytest.fixture
def setting(app: Flask, db_session: Session):
    viewer = _member(db_session, "reads-viewer@example.com")
    target = _member(db_session, "reads-target@example.com")
    for i in range(6):
        adapt(_member(db_session, f"reads-f{i}@example.com")).follow(target)
    for i in range(4):
        db_session.add(
            ArticlePost(
                title=f"Article {i}",
                content="x",
                status=PublicationStatus.PUBLIC,
                owner_id=target.id,
                published_at=arrow.utcnow(),
            )
        )
    db_session.commit()
    return make_authenticated_client(app, viewer), target


def _statements(client, url: str, **kw) -> tuple[str, list[str]]:
    statements: list[str] = []

    def _capture(conn, cursor, statement, parameters, context, executemany):
        statements.append(statement)

    event.listen(db.engine, "before_cursor_execute", _capture)
    try:
        response = client.get(url, **kw)
    finally:
        event.remove(db.engine, "before_cursor_execute", _capture)
    assert response.status_code == 200
    return response.get_data(as_text=True), statements


def test_tab_fragment_counts_without_loading_lists(setting):
    client, target = setting

    html, statements = _statements(
        client,
        f"/swork/members/{target.id}?tab=profile",
        headers={"HX-Request": "true"},
    )

    assert "Publications (4)" in html
    assert not [s for s in statements if FOLLOWERS_LIST_MARK in s]
    post_reads = [s for s in statements if any(m in s for m in POSTS_MARKS)]
    assert post_reads
    assert all("count(" in s.lower() for s in post_reads), post_reads


def test_full_page_shows_a_followers_sample(setting):
    client, target = setting

    html, _ = _statements(client, f"/swork/members/{target.id}")

    assert html.count("reads-f") == 0  # emails are never shown
    assert html.count('class="py-4"') == 5
