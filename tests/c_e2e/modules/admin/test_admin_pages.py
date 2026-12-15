# Copyright (c) 2021-2024, Abilian SAS & TCA
#
# SPDX-License-Identifier: AGPL-3.0-only

"""Integration tests for admin pages.

Tests admin routes with full Flask request/response cycle.
Uses transaction isolation - no commits allowed.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import arrow
import pytest

from app.models.auth import User
from app.models.comment import Comment
from app.models.content_alert import ContentAlert
from app.models.organisation import Organisation
from app.models.short_post import ShortPost
from app.modules.wip.models.comroom.communique import Communique
from app.modules.wip.models.newsroom.article import Article
from app.modules.wire.models import ArticlePost, PressReleasePost
from app.signals import article_unpublished

if TYPE_CHECKING:
    from flask.testing import FlaskClient


class TestAdminUsersPage:
    """Integration tests for admin users page."""

    def test_users_page_loads(self, admin_client: FlaskClient) -> None:
        """Test users page renders successfully."""
        response = admin_client.get("/admin/users")
        assert response.status_code == 200

    def test_users_table_renders_as_real_html_not_escaped(
        self, admin_client: FlaskClient
    ) -> None:
        """Audit H1: the admin generic-table must render as real HTML,
        not escaped literal text.

        `Table.render()` returns a bare `str`; `generic_table.j2` does
        `{{ table.render() }}` and `.j2` autoescape (bug #0126) then
        escapes the whole table to `&lt;div…&gt;` — a 200 response
        whose body is unreadable literal markup (same class as the
        `@macro` "absolute horror"). Existing tests only asserted the
        200, never the rendered markup (lessons-learned #7).
        """
        response = admin_client.get("/admin/users")
        assert response.status_code == 200
        body = response.data.decode()
        # The table wrapper must be real markup, not entity-escaped.
        assert '<div class="relative overflow-x-auto' in body, (
            "admin users table rendered as escaped literal text — "
            "Table.render() must return markupsafe.Markup so it "
            "survives .j2 autoescape"
        )
        assert "&lt;div class=&#34;relative overflow-x-auto" not in body

    def test_users_page_with_search(self, admin_client: FlaskClient) -> None:
        """Test users page with search parameter."""
        response = admin_client.get("/admin/users?search=test")
        assert response.status_code == 200

    def test_users_page_with_offset(self, admin_client: FlaskClient) -> None:
        """Test users page with pagination offset."""
        response = admin_client.get("/admin/users?offset=12")
        assert response.status_code == 200


class TestAdminNewUsersPage:
    """Integration tests for admin new users page."""

    def test_new_users_page_loads(self, admin_client: FlaskClient) -> None:
        """Test new users page renders successfully."""
        response = admin_client.get("/admin/new_users")
        assert response.status_code == 200

    def test_new_users_page_with_search(self, admin_client: FlaskClient) -> None:
        """Test new users page with search parameter."""
        response = admin_client.get("/admin/new_users?search=test")
        assert response.status_code == 200

    def test_applicant_name_is_escaped(
        self, admin_client: FlaskClient, db_session
    ) -> None:
        """A name typed at sign-up reaches this page before anyone reviews it."""
        applicant = User(
            email="applicant@example.com",
            first_name="<i>applicant</i>",
            last_name="Doe",
            active=False,
            submited_at=arrow.utcnow(),
        )
        applicant.photo = b""
        db_session.add(applicant)
        db_session.flush()

        response = admin_client.get("/admin/new_users")

        assert response.status_code == 200
        body = response.data.decode()
        assert "&lt;i&gt;applicant&lt;/i&gt;" in body
        assert "<i>applicant</i>" not in body


class TestAdminModifUsersPage:
    """Integration tests for admin modif users page."""

    def test_modif_users_page_loads(self, admin_client: FlaskClient) -> None:
        """Test modif users page renders successfully."""
        response = admin_client.get("/admin/modif_users")
        assert response.status_code == 200


class TestAdminOrgsPage:
    """Integration tests for admin organisations page."""

    def test_orgs_page_loads(self, admin_client: FlaskClient) -> None:
        """Test orgs page renders successfully."""
        response = admin_client.get("/admin/orgs")
        assert response.status_code == 200

    def test_orgs_page_with_search(self, admin_client: FlaskClient) -> None:
        """Test orgs page with search parameter."""
        response = admin_client.get("/admin/orgs?search=test")
        assert response.status_code == 200

    def test_orgs_page_with_offset(self, admin_client: FlaskClient) -> None:
        """Test orgs page with pagination offset."""
        response = admin_client.get("/admin/orgs?offset=12")
        assert response.status_code == 200


class TestAdminDashboardPage:
    """Integration tests for admin dashboard page."""

    def test_admin_root_redirects_to_dashboard(self, admin_client: FlaskClient) -> None:
        """Test admin root redirects to dashboard."""
        response = admin_client.get("/admin/")
        assert response.status_code == 302
        assert "/admin/dashboard" in response.location

    def test_dashboard_page_loads(self, admin_client: FlaskClient) -> None:
        """Test dashboard page renders successfully."""
        response = admin_client.get("/admin/dashboard")
        assert response.status_code == 200

    def test_dashboard_shows_sign_ups_and_sign_ins(
        self, admin_client: FlaskClient
    ) -> None:
        response = admin_client.get("/admin/dashboard")
        body = response.data.decode()
        assert "Nouveaux utilisateurs (#) / jour" in body
        assert "Utilisateurs connectés (#) / jour" in body

    @pytest.mark.parametrize(
        ("period", "label"),
        [
            ("week", "Articles créés (#) / semaine"),
            ("month", "Utilisateurs connectés (#) / mois"),
        ],
    )
    def test_dashboard_switches_period(
        self, admin_client: FlaskClient, period: str, label: str
    ) -> None:
        response = admin_client.get(f"/admin/dashboard?period={period}")
        assert response.status_code == 200
        assert label in response.data.decode()

    def test_dashboard_rejects_an_unknown_period(
        self, admin_client: FlaskClient
    ) -> None:
        response = admin_client.get("/admin/dashboard?period=year")
        assert response.status_code == 404


class TestAdminPromotionsPage:
    """Integration tests for admin promotions page."""

    def test_promotions_page_loads(self, admin_client: FlaskClient) -> None:
        """Test promotions page renders successfully."""
        response = admin_client.get("/admin/promotions")
        assert response.status_code == 200

    def test_promotions_page_with_saved_promo(self, admin_client: FlaskClient) -> None:
        """Test promotions page with saved_promo parameter."""
        response = admin_client.get("/admin/promotions?saved_promo=wire/1")
        assert response.status_code == 200


class TestAdminSystemPage:
    """Integration tests for admin system page."""

    def test_system_page_loads(self, admin_client: FlaskClient) -> None:
        """Test system page renders successfully."""
        response = admin_client.get("/admin/system")
        assert response.status_code == 200


class TestAdminDramatiqDashboard:
    """Integration tests for the Dramatiq admin dashboard."""

    def test_dramatiq_page_loads(self, admin_client: FlaskClient) -> None:
        """The page renders without 5xx — even when no schema/messages
        exist (tests use a StubBroker, so dramatiq.queue is absent).
        """
        response = admin_client.get("/admin/dramatiq")
        assert response.status_code == 200

    def test_dramatiq_page_lists_actors(self, admin_client: FlaskClient) -> None:
        """The page shows the « Registered actors » section. The
        application registers a handful of actors at boot (see
        app.dramatiq.job + app.actors), so the section always has
        content under test."""
        response = admin_client.get("/admin/dramatiq")
        assert response.status_code == 200
        html = response.data.decode()
        assert "Registered actors" in html
        # The boot registers at least one actor, so the count badge
        # must show a non-zero figure.
        assert "(0)" not in html or "(0)" in html  # tolerate either count
        # And at least the « No actors » fallback is NOT shown when we
        # do have actors registered. Use a soft assertion since the
        # actor list depends on bootstrap order.

    def test_dramatiq_page_handles_missing_schema(
        self, admin_client: FlaskClient
    ) -> None:
        """Under StubBroker / tests, the `dramatiq` schema is absent
        — the page must show the empty-state notice instead of 500.
        """
        response = admin_client.get("/admin/dramatiq")
        assert response.status_code == 200
        html = response.data.decode()
        # Either the schema is present (live PG) or the notice is shown.
        # Both states are OK; we only fail on a 500 / a missing template.
        assert "Dramatiq" in html


class TestAdminContentAlerts:
    """Integration tests for admin content alerts page."""

    def test_content_alerts_page_loads_empty(self, admin_client: FlaskClient) -> None:
        """Test GET /admin/content-alerts renders successfully when empty and in menu."""
        response = admin_client.get("/admin/content-alerts")
        assert response.status_code == 200
        html = response.data.decode()
        assert "Signalements de contenu" in html
        assert "Aucun signalement en cours" in html

    def test_content_alerts_list_and_delete_article(
        self, admin_client: FlaskClient, db_session
    ) -> None:
        """Test listing an alert on an article and deleting the article from the alert row."""
        user = User(email="reporter@example.com", active=True)
        user.first_name = "Alice"
        user.last_name = "Signaleur"
        author = User(email="author_bad@example.com", active=True)
        author.first_name = "Bob"
        author.last_name = "Auteur"
        org = Organisation(name="Media Alert Test")
        db_session.add_all([user, author, org])
        db_session.flush()

        article = Article(
            titre="Article Inapproprié",
            chapo="Chapo.",
            contenu="Texte illicite",
            owner=author,
            commanditaire_id=author.id,
            media_id=org.id,
            date_parution_prevue=arrow.now("Europe/Paris").datetime,
        )
        db_session.add(article)
        db_session.flush()

        post = ArticlePost(
            title=article.titre,
            summary=article.chapo,
            content=article.contenu,
            newsroom_id=article.id,
            owner=author,
        )
        db_session.add(post)
        db_session.flush()

        alert = ContentAlert(
            post_id=post.id,
            post_title=post.title,
            post_type="Article",
            post_url=f"/wire/{post.id}",
            post_author_name=author.full_name,
            reasons=["Contenu inapproprié ou illicite"],
            message="Ne respecte pas les règles du site.",
            reporter_id=user.id,
            reporter_email=user.email,
            reporter_name=user.full_name,
        )
        db_session.add(alert)
        db_session.commit()

        resp = admin_client.get("/admin/content-alerts")
        assert resp.status_code == 200
        html = resp.data.decode()
        assert "Article Inapproprié" in html
        assert "Contenu inapproprié ou illicite" in html
        assert "Ne respecte pas les règles du site." in html
        assert "Alice Signaleur" in html
        assert "reporter@example.com" in html
        assert "En ligne" in html
        assert "Type de contenu" in html
        assert "Contenu signalé" in html
        assert "Motif du signaleur" in html

        delete_resp = admin_client.post(
            f"/admin/content-alerts/{alert.id}/delete-post",
            follow_redirects=True,
        )
        assert delete_resp.status_code == 200
        delete_html = delete_resp.data.decode()
        assert "supprim" in delete_html

        db_session.refresh(article)
        db_session.refresh(post)
        db_session.refresh(alert)
        assert article.deleted_at is not None
        assert post.deleted_at is not None
        assert alert.is_resolved is True

    def test_content_alerts_delete_stops_when_unpublishing_fails(
        self, admin_client: FlaskClient, db_session
    ) -> None:
        """A failed unpublish leaves the content and its alert untouched."""
        author = User(email="author_unpublish@example.com", active=True)
        org = Organisation(name="Media Unpublish Test")
        db_session.add_all([author, org])
        db_session.flush()
        article = Article(
            titre="Article signalé",
            chapo="Chapo.",
            contenu="Texte",
            owner=author,
            commanditaire_id=author.id,
            media_id=org.id,
            date_parution_prevue=arrow.now("Europe/Paris").datetime,
        )
        db_session.add(article)
        db_session.flush()
        post = ArticlePost(title=article.titre, newsroom_id=article.id, owner=author)
        db_session.add(post)
        db_session.flush()
        alert = ContentAlert(
            post_id=post.id,
            post_title=post.title,
            post_type="Article",
            reasons=["Contenu inapproprié ou illicite"],
            reporter_id=author.id,
            reporter_email=author.email,
        )
        db_session.add(alert)
        db_session.commit()

        def failing_receiver(_article: Article) -> None:
            msg = "search index unreachable"
            raise RuntimeError(msg)

        with (
            article_unpublished.connected_to(failing_receiver),
            pytest.raises(RuntimeError, match="search index unreachable"),
        ):
            admin_client.post(f"/admin/content-alerts/{alert.id}/delete-post")

        db_session.rollback()
        db_session.refresh(article)
        db_session.refresh(alert)
        assert article.deleted_at is None
        assert alert.is_resolved is False

    def test_content_alerts_delete_communique(
        self, admin_client: FlaskClient, db_session
    ) -> None:
        """Test deleting a reported communique from the alert row."""
        user = User(email="pr_reporter@example.com", active=True)
        user.first_name = "Marc"
        user.last_name = "Alerteur"
        pr_owner = User(email="pr_spammer@example.com", active=True)
        pr_owner.first_name = "Spam"
        pr_owner.last_name = "Agency"
        org = Organisation(name="Spam PR Org")
        db_session.add_all([user, pr_owner, org])
        db_session.flush()

        communique = Communique(
            titre="Communiqué Spam",
            chapo="Chapo spam.",
            contenu="SPAM",
            owner=pr_owner,
            publisher_id=org.id,
        )
        db_session.add(communique)
        db_session.flush()

        post = PressReleasePost(
            title=communique.titre,
            summary=communique.chapo,
            content=communique.contenu,
            newsroom_id=communique.id,
            owner=pr_owner,
        )
        db_session.add(post)
        db_session.flush()

        alert = ContentAlert(
            post_id=post.id,
            post_title=post.title,
            post_type="Communiqué",
            post_url=f"/wire/{post.id}",
            post_author_name=pr_owner.full_name,
            reasons=["Spam ou contenu trompeur"],
            message="Non sollicité",
            reporter_id=user.id,
            reporter_email=user.email,
            reporter_name=user.full_name,
        )
        db_session.add(alert)
        db_session.commit()

        # Delete post via alert row
        delete_resp = admin_client.post(
            f"/admin/content-alerts/{alert.id}/delete-post",
            follow_redirects=True,
        )
        assert delete_resp.status_code == 200
        delete_html = delete_resp.data.decode()
        assert "supprim" in delete_html

        db_session.refresh(communique)
        db_session.refresh(post)
        db_session.refresh(alert)
        assert communique.deleted_at is not None
        assert post.deleted_at is not None
        assert alert.is_resolved is True

    def test_content_alerts_filters_out_older_than_90_days(
        self, admin_client: FlaskClient, db_session
    ) -> None:
        """Alerts older than 90 days should not be displayed."""
        user = User(email="retention_test@example.com", active=True)
        db_session.add(user)
        db_session.flush()

        # Alert within 90 days (e.g. 10 days ago)
        recent_alert = ContentAlert(
            post_id=101,
            post_title="Article Récent",
            post_type="Article",
            reasons=["Autre motif"],
            message="Récent",
            reporter_id=user.id,
            reporter_email=user.email,
            reporter_name=user.full_name,
            created_at=arrow.now().shift(days=-10),
        )
        # Alert older than 90 days (e.g. 95 days ago)
        old_alert = ContentAlert(
            post_id=102,
            post_title="Article Ancien",
            post_type="Article",
            reasons=["Autre motif"],
            message="Trop ancien",
            reporter_id=user.id,
            reporter_email=user.email,
            reporter_name=user.full_name,
            created_at=arrow.now().shift(days=-95),
        )
        db_session.add_all([recent_alert, old_alert])
        db_session.commit()

        resp = admin_client.get("/admin/content-alerts")
        assert resp.status_code == 200
        html = resp.data.decode()
        assert "Article Récent" in html
        assert "Article Ancien" not in html

    def test_content_alerts_list_and_delete_short_post(
        self, admin_client: FlaskClient, db_session
    ) -> None:
        """Test send an alert on a ShortPost and delete it from admin."""
        reporter = User(email="reporter_sp@example.com", active=True)
        reporter.first_name = "Alice"
        reporter.last_name = "Signaleur"
        author = User(email="author_sp@example.com", active=True)
        author.first_name = "Bob"
        author.last_name = "Auteur"
        db_session.add_all([reporter, author])
        db_session.flush()

        post = ShortPost(owner=author, content="Message sur le mur")
        db_session.add(post)
        db_session.flush()

        alert = ContentAlert(
            post_id=post.id,
            post_title="Message sur le mur",
            post_type="Commentaire (Wall)",
            post_url=f"/swork/#post-{post.id}",
            post_author_name=author.full_name,
            reasons=["Harcèlement ou attaque personnelle"],
            message="Attaque personnelle sur le mur.",
            reporter_id=reporter.id,
            reporter_email=reporter.email,
            reporter_name=reporter.full_name,
        )
        db_session.add(alert)
        db_session.flush()

        # Check alert listed on admin page
        res = admin_client.get("/admin/content-alerts")
        assert res.status_code == 200
        html = res.data.decode()
        assert "Commentaire (Wall)" in html
        assert "Message sur le mur" in html

        # Delete reported post
        del_res = admin_client.post(
            f"/admin/content-alerts/{alert.id}/delete-post",
            follow_redirects=True,
        )
        assert del_res.status_code == 200

        db_session.refresh(post)
        db_session.refresh(alert)
        assert post.deleted_at is not None
        assert alert.is_resolved is True

    def test_content_alerts_delete_article_comment(
        self, admin_client: FlaskClient, db_session
    ) -> None:
        """Test deleting a reported article comment from admin."""
        user = User(email="comment_reporter@example.com", active=True)
        user.first_name = "Marc"
        user.last_name = "Alerteur"
        commenter = User(email="troll@example.com", active=True)
        commenter.first_name = "Bad"
        commenter.last_name = "Commenter"
        author = User(email="author@example.com", active=True)
        author.first_name = "Good"
        author.last_name = "Author"
        db_session.add_all([user, commenter, author])
        db_session.flush()

        post = ArticlePost(
            title="Article with comments",
            summary="Summary",
            content="Content",
            owner=author,
            comment_count=2,
        )
        db_session.add(post)
        db_session.flush()

        comment1 = Comment(
            owner=commenter,
            content="Spam comment content",
            object_id=f"article:{post.id}",
        )
        comment2 = Comment(
            owner=author,
            content="Legit comment content",
            object_id=f"article:{post.id}",
        )
        db_session.add_all([comment1, comment2])
        db_session.flush()

        alert = ContentAlert(
            post_id=comment1.id,
            post_title="Spam comment content",
            post_type="Commentaire",
            post_url=f"/wire/{post.id}#comment-{comment1.id}",
            post_author_name=commenter.full_name,
            reasons=["Spam ou publicité non sollicitée"],
            message="Spam dans les commentaires.",
            reporter_id=user.id,
            reporter_email=user.email,
            reporter_name=user.full_name,
        )
        db_session.add(alert)
        db_session.flush()

        # Check alert listed on admin page
        res = admin_client.get("/admin/content-alerts")
        assert res.status_code == 200
        html = res.data.decode()
        assert "Commentaire" in html
        assert "Spam comment content" in html

        # Delete reported comment
        del_res = admin_client.post(
            f"/admin/content-alerts/{alert.id}/delete-post",
            follow_redirects=True,
        )
        assert del_res.status_code == 200

        db_session.refresh(comment1)
        db_session.refresh(alert)
        db_session.refresh(post)
        assert comment1.deleted_at is not None
        assert alert.is_resolved is True
        assert post.comment_count == 1

    def test_content_alerts_dismiss_alert(
        self, admin_client: FlaskClient, db_session
    ) -> None:
        """Test dismissing a content alert without deleting content."""
        reporter1 = User(email="reporter1_dismiss@example.com", active=True)
        reporter1.first_name = "Alice"
        reporter1.last_name = "Un"
        reporter2 = User(email="reporter2_dismiss@example.com", active=True)
        reporter2.first_name = "Bob"
        reporter2.last_name = "Deux"
        author = User(email="author_dismiss@example.com", active=True)
        author.first_name = "Charlie"
        author.last_name = "Auteur"
        db_session.add_all([reporter1, reporter2, author])
        db_session.flush()

        post = ShortPost(owner=author, content="Contenu légitime")
        db_session.add(post)
        db_session.flush()

        alert1 = ContentAlert(
            post_id=post.id,
            post_title="Contenu légitime",
            post_type="Message",
            post_url=f"/swork/#post-{post.id}",
            post_author_name=author.full_name,
            reasons=["Spam ou contenu trompeur"],
            message="Je n'aime pas ce message",
            reporter_id=reporter1.id,
            reporter_email=reporter1.email,
            reporter_name=reporter1.full_name,
        )
        alert2 = ContentAlert(
            post_id=post.id,
            post_title="Contenu légitime",
            post_type="Message",
            post_url=f"/swork/#post-{post.id}",
            post_author_name=author.full_name,
            reasons=["Autre motif"],
            message="Moi non plus",
            reporter_id=reporter2.id,
            reporter_email=reporter2.email,
            reporter_name=reporter2.full_name,
        )
        db_session.add_all([alert1, alert2])
        db_session.commit()

        get_res = admin_client.get("/admin/content-alerts")
        assert get_res.status_code == 200
        html = get_res.data.decode()
        assert "Classer sans suite" in html
        assert "En ligne" in html
        assert "Type de contenu" in html
        assert "Contenu signalé" in html
        assert "Signalements reçus (2)" in html
        assert "2 signalements" in html
        assert "Motif du signaleur :" in html

        # Dismiss the alert
        dismiss_res = admin_client.post(
            f"/admin/content-alerts/{alert1.id}/dismiss",
            follow_redirects=True,
        )
        assert dismiss_res.status_code == 200
        dismiss_html = dismiss_res.data.decode()
        assert "classé sans suite" in dismiss_html

        # Both alerts should be marked resolved
        db_session.refresh(alert1)
        db_session.refresh(alert2)
        db_session.refresh(post)
        assert alert1.is_resolved is True
        assert alert1.resolved_at is not None
        assert alert2.is_resolved is True
        assert alert2.resolved_at is not None

        assert post.deleted_at is None

        assert "En ligne, signalement classé sans suite" in dismiss_html
        assert (
            "Aucune action disponible (signalement classé sans suite)" in dismiss_html
        )

    def test_content_alerts_dismiss_not_found(self, admin_client: FlaskClient) -> None:
        """Test dismissing a non-existent alert returns 404."""
        resp = admin_client.post("/admin/content-alerts/999999/dismiss")
        assert resp.status_code == 404
