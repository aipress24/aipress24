# Copyright (c) 2026, Abilian SAS & TCA
#
# SPDX-License-Identifier: AGPL-3.0-only

"""Dates typed in the article form are Paris local time.

The form sends naive datetimes. Saved as they are, `ArrowType` would
read them as UTC and every article date would move by one or two hours.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import arrow
import pytest

from app.enums import BWStatus
from app.flask.routing import url_for
from app.modules.bw.bw_activation.models.business_wall import BusinessWall
from app.modules.wip.models.newsroom.article import Article
from tests.c_e2e.conftest import make_authenticated_client

if TYPE_CHECKING:
    from flask import Flask
    from sqlalchemy.orm import Session

    from app.models.auth import User
    from app.models.organisation import Organisation

_VOCABULARY = {
    "genre": "Angle / Analyse",
    "section": "Actualités / À la une",
    "topic": "Agriculture, alimentation / Agriculture biologique",
    "sector": "Agriculture & alimentation / Agriculture bio, durable & raisonnée",
}


@pytest.fixture
def media_org(db_session: Session, test_user: User, test_org: Organisation):
    bw = BusinessWall(
        bw_type="media",
        status=BWStatus.ACTIVE.value,
        owner_id=test_user.id,
        payer_id=test_user.id,
        organisation_id=test_org.id,
        name="Media BW",
    )
    db_session.add(bw)
    db_session.flush()
    test_org.bw_id = bw.id
    test_org.bw_active = "media"
    db_session.commit()
    return test_org


def test_a_new_article_stores_its_dates_as_paris_time(
    app: Flask,
    db_session: Session,
    test_user: User,
    media_org: Organisation,
    monkeypatch,
) -> None:
    # The test database carries no vocabularies: offer the submitted ones.
    monkeypatch.setattr(
        "app.flask.lib.wtforms.fields.rich_select.get_choices",
        lambda key: [_VOCABULARY.get(key, "France"), "Agence"],
    )
    client = make_authenticated_client(app, test_user)

    response = client.post(
        url_for("ArticlesWipView:post"),
        data={
            "_action": "submit",
            "titre": "Dated article",
            "contenu": "<p>Body</p>",
            **_VOCABULARY,
            "media_id": str(media_org.id),
            "pays_zip_ville": "France",
            "pays_zip_ville_detail": "",
            "copyright": "Agence",
            "date_parution_prevue": "2027-02-15 14:00:00",
        },
        follow_redirects=False,
    )

    assert response.status_code == 302
    db_session.expire_all()
    article = db_session.query(Article).filter_by(titre="Dated article").one()
    assert arrow.get(article.date_parution_prevue).to("UTC").hour == 13
