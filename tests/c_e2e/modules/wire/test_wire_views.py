# Copyright (c) 2021-2024, Abilian SAS & TCA
#
# SPDX-License-Identifier: AGPL-3.0-only

"""E2E tests for wire views - improving coverage for wire.py."""

from __future__ import annotations

import html
import json
from typing import TYPE_CHECKING
from unittest.mock import patch

import arrow
import pytest

from app.enums import RoleEnum
from app.lib.base62 import base62
from app.models.auth import KYCProfile, Role, User
from app.models.comment import Comment
from app.models.content_alert import ContentAlert
from app.models.lifecycle import PublicationStatus
from app.models.organisation import Organisation
from app.modules.wire.models import ArticlePost
from app.modules.wire.views.item import MAX_SHARE_RECIPIENTS
from app.services.emails.mailers import ShareContentMail
from tests.c_e2e.conftest import make_authenticated_client

if TYPE_CHECKING:
    from flask import Flask
    from flask.testing import FlaskClient
    from sqlalchemy.orm import Session


@pytest.fixture
def press_role(db_session: Session) -> Role:
    """Create a press media role."""
    role = Role(name=RoleEnum.PRESS_MEDIA.name, description=RoleEnum.PRESS_MEDIA.value)
    db_session.add(role)
    db_session.commit()
    return role


@pytest.fixture
def test_org(db_session: Session) -> Organisation:
    """Create test organisation."""
    org = Organisation(name="Test Wire Org")
    db_session.add(org)
    db_session.commit()
    return org


@pytest.fixture
def test_user(db_session: Session, press_role: Role, test_org: Organisation) -> User:
    """Create test user."""
    user = User(email="wire_views_test@example.com")
    user.first_name = "Wire"
    user.last_name = "Tester"
    user.photo = b""
    user.active = True
    user.organisation = test_org
    user.roles.append(press_role)

    profile = KYCProfile(contact_type="PRESSE")
    profile.show_contact_details = {}
    user.profile = profile

    db_session.add(user)
    db_session.add(profile)
    db_session.commit()
    return user


@pytest.fixture
def test_articles(
    db_session: Session, test_user: User, test_org: Organisation
) -> list[ArticlePost]:
    """Create test articles."""
    articles = []
    for i in range(5):
        article = ArticlePost(
            title=f"Test Article {i}",
            content=f"Content for article {i}",
            status=PublicationStatus.PUBLIC,
            publisher=test_org,
            owner=test_user,
            published_at=arrow.now().shift(hours=-i),
            sector="tech",
            topic="news",
        )
        articles.append(article)
        db_session.add(article)

    db_session.commit()
    return articles


@pytest.fixture
def authenticated_client(
    app: Flask, db_session: Session, test_user: User
) -> FlaskClient:
    """Provide authenticated Flask test client."""
    return make_authenticated_client(app, test_user)


class TestWireRedirect:
    """Test wire() redirect view."""

    def test_wire_root_redirects_to_tab(
        self,
        authenticated_client: FlaskClient,
        db_session: Session,
    ):
        """Test /wire/ redirects to active tab."""
        response = authenticated_client.get("/wire/", follow_redirects=False)

        assert response.status_code == 302
        assert "/wire/tab/" in response.location

    def test_wire_root_defaults_to_wall_tab(
        self,
        authenticated_client: FlaskClient,
        db_session: Session,
    ):
        """Test /wire/ defaults to wall tab for new session."""
        response = authenticated_client.get("/wire/", follow_redirects=False)

        assert response.status_code == 302
        # Default tab is 'wall'
        assert "/wire/tab/wall" in response.location


class TestWireTabView:
    """Test WireTabView GET and POST."""

    def test_wire_tab_wall_accessible(
        self,
        authenticated_client: FlaskClient,
        db_session: Session,
    ):
        """Test /wire/tab/wall is accessible."""
        response = authenticated_client.get("/wire/tab/wall")
        assert response.status_code == 200

    def test_wire_tab_agencies_accessible(
        self,
        authenticated_client: FlaskClient,
        db_session: Session,
    ):
        """Test /wire/tab/agencies is accessible."""
        response = authenticated_client.get("/wire/tab/agencies")
        assert response.status_code == 200

    def test_wire_tab_media_accessible(
        self,
        authenticated_client: FlaskClient,
        db_session: Session,
    ):
        """Test /wire/tab/media is accessible."""
        response = authenticated_client.get("/wire/tab/media")
        assert response.status_code == 200

    def test_wire_tab_journalists_accessible(
        self,
        authenticated_client: FlaskClient,
        db_session: Session,
    ):
        """Test /wire/tab/journalists is accessible."""
        response = authenticated_client.get("/wire/tab/journalists")
        assert response.status_code == 200

    def test_wire_tab_com_accessible(
        self,
        authenticated_client: FlaskClient,
        db_session: Session,
    ):
        """Test /wire/tab/com is accessible."""
        response = authenticated_client.get("/wire/tab/com")
        assert response.status_code == 200

    def test_wire_tab_invalid_returns_404(
        self,
        authenticated_client: FlaskClient,
        db_session: Session,
    ):
        """Test invalid tab returns 404."""
        response = authenticated_client.get("/wire/tab/invalid")
        assert response.status_code == 404

    def test_wire_tab_remembers_last_tab(
        self,
        authenticated_client: FlaskClient,
        db_session: Session,
    ):
        """Test that visiting a tab stores it in session."""
        # Visit agencies tab
        authenticated_client.get("/wire/tab/agencies")

        # Redirect from /wire/ should go to agencies
        response = authenticated_client.get("/wire/", follow_redirects=False)
        assert response.status_code == 302
        assert "/wire/tab/agencies" in response.location

    def test_wire_tab_shows_articles(
        self,
        authenticated_client: FlaskClient,
        db_session: Session,
        test_articles: list[ArticlePost],
    ):
        """Test that wire tab shows articles."""
        response = authenticated_client.get("/wire/tab/wall")

        assert response.status_code == 200
        # Check that at least one article title appears
        assert b"Test Article" in response.data


class TestWireTabTagFilter:
    """Test tag filtering via query parameter."""

    def test_tag_query_param_redirects_to_wall(
        self,
        authenticated_client: FlaskClient,
        db_session: Session,
    ):
        """Test ?tag= query parameter redirects to wall tab."""
        response = authenticated_client.get(
            "/wire/tab/agencies?tag=python", follow_redirects=False
        )

        assert response.status_code == 302
        assert "/wire/tab/wall" in response.location


class TestWireTabPost:
    """Test WireTabView POST actions."""

    def test_post_toggle_filter(
        self,
        authenticated_client: FlaskClient,
        db_session: Session,
    ):
        """Test POST with toggle action updates filters."""
        response = authenticated_client.post(
            "/wire/tab/wall",
            data={"action": "toggle", "id": "sector", "value": "tech"},
        )

        assert response.status_code == 200

    def test_post_remove_filter(
        self,
        authenticated_client: FlaskClient,
        db_session: Session,
    ):
        """Test POST with remove action removes filter."""
        # First add a filter
        authenticated_client.post(
            "/wire/tab/wall",
            data={"action": "toggle", "id": "sector", "value": "tech"},
        )

        # Then remove it
        response = authenticated_client.post(
            "/wire/tab/wall",
            data={"action": "remove", "id": "sector", "value": "tech"},
        )

        assert response.status_code == 200

    def test_post_sort_by(
        self,
        authenticated_client: FlaskClient,
        db_session: Session,
    ):
        """Test POST with sort-by action changes sort order."""
        response = authenticated_client.post(
            "/wire/tab/wall",
            data={"action": "sort-by", "value": "views"},
        )

        assert response.status_code == 200

    def test_post_invalid_action_returns_400(
        self,
        authenticated_client: FlaskClient,
        db_session: Session,
    ):
        """Test POST with invalid action returns 400."""
        response = authenticated_client.post(
            "/wire/tab/wall",
            data={"action": "invalid-action"},
        )

        assert response.status_code == 400

    def test_post_invalid_tab_returns_404(
        self,
        authenticated_client: FlaskClient,
        db_session: Session,
    ):
        """Test POST to invalid tab returns 404."""
        response = authenticated_client.post(
            "/wire/tab/invalid",
            data={"action": "toggle", "id": "sector", "value": "tech"},
        )

        assert response.status_code == 404

    def test_post_invalid_filter_id_returns_400(
        self,
        authenticated_client: FlaskClient,
        db_session: Session,
    ):
        """Test POST with unknown filter ID returns 400."""
        response = authenticated_client.post(
            "/wire/tab/wall",
            data={"action": "toggle", "id": "unknown_filter", "value": "test"},
        )

        assert response.status_code == 400


class TestWireContentShare:
    """Test content share button and modal views."""

    def test_post_card_renders_share_icon_and_counter(
        self,
        authenticated_client: FlaskClient,
        test_articles: list[ArticlePost],
    ):
        response = authenticated_client.get("/wire/tab/wall")
        assert response.status_code == 200
        html = response.data.decode()
        assert "share_modal" in html
        assert "Partager ce contenu" in html

    def test_share_modal_endpoint(
        self,
        authenticated_client: FlaskClient,
        test_articles: list[ArticlePost],
    ):
        post = test_articles[0]
        response = authenticated_client.get(f"/wire/{post.id}/share_modal")
        assert response.status_code == 200
        html = response.data.decode()
        assert "content-share-modal" in html
        assert "Partager cette publication" in html
        assert post.title in html

    def test_share_counts_only_the_mails_sent(
        self,
        authenticated_client: FlaskClient,
        db_session: Session,
        test_articles: list[ArticlePost],
        monkeypatch: pytest.MonkeyPatch,
    ):
        post = test_articles[0]
        initial_count = post.share_count

        def send(mail: ShareContentMail) -> None:
            if mail.recipient == "share2@example.com":
                msg = "SMTP down"
                raise OSError(msg)

        monkeypatch.setattr(ShareContentMail, "send", send)
        response = authenticated_client.post(
            f"/wire/{post.id}/share",
            data={"recipient_emails": "share1@example.com\nshare2@example.com"},
        )

        assert response.status_code == 200
        toast = json.loads(response.headers["HX-Trigger"])["showToast"]
        assert "1 destinataire" in toast
        assert "1 envoi" in toast
        db_session.expire_all()
        refreshed = db_session.get(ArticlePost, post.id)
        assert refreshed is not None
        assert refreshed.share_count == initial_count + 1

    def test_share_refuses_too_many_recipients(
        self,
        authenticated_client: FlaskClient,
        db_session: Session,
        test_articles: list[ArticlePost],
        monkeypatch: pytest.MonkeyPatch,
    ):
        post = test_articles[0]
        sent: list[str] = []
        monkeypatch.setattr(
            ShareContentMail, "send", lambda mail: sent.append(mail.recipient)
        )
        emails = [f"reader{n}@example.com" for n in range(MAX_SHARE_RECIPIENTS + 1)]

        response = authenticated_client.post(
            f"/wire/{post.id}/share", data={"recipient_emails": "\n".join(emails)}
        )

        assert response.status_code == 400
        assert sent == []
        db_session.expire_all()
        assert db_session.get(ArticlePost, post.id).share_count == 0

    def test_post_share_count_column(
        self,
        authenticated_client: FlaskClient,
        db_session: Session,
        test_articles: list[ArticlePost],
    ):
        post = test_articles[0]
        assert post.share_count == 0
        post.share_count = 5
        db_session.commit()

        # Check refreshed from DB
        db_session.expire_all()
        refreshed = db_session.get(ArticlePost, post.id)
        assert refreshed is not None
        assert refreshed.share_count == 5

    def test_wall_sort_by_shares(
        self,
        authenticated_client: FlaskClient,
        db_session: Session,
        test_articles: list[ArticlePost],
    ):
        test_articles[0].share_count = 10
        test_articles[1].share_count = 50
        db_session.commit()

        response = authenticated_client.post(
            "/wire/tab/wall",
            data={"action": "sort-by", "value": "shares"},
        )
        assert response.status_code == 200


class TestWireCommentAlert:
    """Test content reporting for article comments in wire."""

    def test_comment_alert_modal_anonymous_denied(self, app: Flask) -> None:
        """Anonymous users cannot access comment alert modal."""
        client = app.test_client()
        response = client.get("/wire/comments/123/alert_modal")
        assert response.status_code in (401, 403, 302)

    def test_comment_alert_modal_renders(
        self,
        authenticated_client: FlaskClient,
        db_session: Session,
        test_user: User,
        test_articles: list[ArticlePost],
    ) -> None:
        """Test GET /wire/comments/<id>/alert_modal renders with comment text."""
        article = test_articles[0]
        comment = Comment(
            owner=test_user,
            content="Commentaire inacceptable sur cet article",
            object_id=f"article:{article.id}",
        )
        db_session.add(comment)
        db_session.commit()

        response = authenticated_client.get(f"/wire/comments/{comment.id}/alert_modal")
        assert response.status_code == 200
        html = response.data.decode()
        assert "Signaler ce contenu" in html
        assert "Commentaire inacceptable sur cet article" in html
        assert f"/wire/comments/{comment.id}/alert" in html
        assert "Motifs du signalement" in html
        assert "Détails" in html

    def test_comment_alert_modal_404_on_invalid_comment(
        self,
        authenticated_client: FlaskClient,
    ) -> None:
        """Non-existent comment returns 404."""
        response = authenticated_client.get("/wire/comments/999999999/alert_modal")
        assert response.status_code == 404

    def test_comment_alert_submit_validation(
        self,
        authenticated_client: FlaskClient,
        db_session: Session,
        test_user: User,
        test_articles: list[ArticlePost],
    ) -> None:
        """Test validation on comment alert submission."""
        article = test_articles[0]
        comment = Comment(
            owner=test_user,
            content="Commentaire spam",
            object_id=f"article:{article.id}",
        )
        db_session.add(comment)
        db_session.commit()

        # No reasons -> 400
        res = authenticated_client.post(f"/wire/comments/{comment.id}/alert", data={})
        assert res.status_code == 400

        # Only 'autre' but empty message -> 400
        res = authenticated_client.post(
            f"/wire/comments/{comment.id}/alert",
            data={"reasons": "autre", "message": ""},
        )
        assert res.status_code == 400

    def test_comment_alert_submit_success(
        self,
        authenticated_client: FlaskClient,
        db_session: Session,
        test_user: User,
        test_articles: list[ArticlePost],
    ) -> None:
        """Test successful comment alert submission creates ContentAlert and sends email."""
        article = test_articles[0]
        comment = Comment(
            owner=test_user,
            content="Propos haineux dans ce commentaire",
            object_id=f"article:{article.id}",
        )
        db_session.add(comment)
        db_session.commit()

        with patch("app.services.emails.base.EmailMessage") as mock_email:
            res = authenticated_client.post(
                f"/wire/comments/{comment.id}/alert",
                data={
                    "reasons": "alert05",
                    "message": "Commentaire diffamatoire",
                },
            )
            assert res.status_code == 200

            alert = db_session.query(ContentAlert).filter_by(post_id=comment.id).first()
            assert alert is not None
            assert alert.post_type == "Commentaire"
            assert alert.post_title == "Propos haineux dans ce commentaire"
            assert "Propos haineux ou discriminatoires" in alert.reasons
            assert alert.message == "Commentaire diffamatoire"
            assert alert.reporter_email == test_user.email
            assert f"comment-{comment.id}" in alert.post_url

            # Verify email sent
            mock_email.assert_called_once()
            _, kwargs = mock_email.call_args
            assert kwargs["to"] == ["contact@aipress24.com"]
            assert "Signalement de contenu" in kwargs["subject"]
            assert "Commentaire" in kwargs["body"]
            assert "Propos haineux dans ce commentaire" in kwargs["body"]

    def test_article_comments_excludes_deleted_comment(
        self,
        authenticated_client: FlaskClient,
        db_session: Session,
        test_user: User,
        test_articles: list[ArticlePost],
    ) -> None:
        """Deleted comments should not appear on the article page."""
        article = test_articles[0]
        active_comment = Comment(
            owner=test_user,
            content="Commentaire visible",
            object_id=f"article:{article.id}",
        )
        deleted_comment = Comment(
            owner=test_user,
            content="Commentaire masque supprime",
            object_id=f"article:{article.id}",
            deleted_at=arrow.now().datetime,
        )
        db_session.add_all([active_comment, deleted_comment])
        db_session.commit()

        b62_id = base62.encode(article.id)
        res = authenticated_client.get(f"/wire/{b62_id}")
        assert res.status_code == 200
        html = res.data.decode()
        assert "Commentaire visible" in html
        assert "Commentaire masque supprime" not in html
        assert f'id="comment-{active_comment.id}"' in html
        assert f'hx-get="/wire/comments/{active_comment.id}/alert_modal"' in html

    def test_article_view_displays_copyright_default(
        self,
        authenticated_client: FlaskClient,
        test_articles: list[ArticlePost],
    ) -> None:
        """Article without explicit copyright."""
        article = test_articles[0]
        b62_id = base62.encode(article.id)
        res = authenticated_client.get(f"/wire/{b62_id}")
        assert res.status_code == 200
        html = res.data.decode()
        assert "Copyright" in html
        assert "Tous droits réservés" in html

    def test_article_view_displays_copyright_creative_commons(
        self,
        authenticated_client: FlaskClient,
        db_session: Session,
        test_user: User,
        test_org: Organisation,
    ) -> None:
        """Article with CC copyright displays full CC notice."""
        cc_article = ArticlePost(
            title="Article CC BY-NC-ND",
            content="Content CC",
            status=PublicationStatus.PUBLIC,
            publisher=test_org,
            owner=test_user,
            published_at=arrow.now(),
            sector="tech",
            topic="news",
            copyright="cc-by-nd",
        )
        db_session.add(cc_article)
        db_session.commit()

        b62_id = base62.encode(cc_article.id)
        res = authenticated_client.get(f"/wire/{b62_id}")
        assert res.status_code == 200
        html_text = res.data.decode()
        assert "Copyright" in html_text
        expected_cc = (
            "Licence Creative Commons CC BY-NC-ND 4.0 : consultation et partage gratuits ; "
            "citer l'auteur et l'éditeur, ne pas le modifier, pas d'utilisation commerciale"
        )
        unescaped = html.unescape(html_text)
        assert expected_cc in unescaped
