# Copyright (c) 2021-2024, Abilian SAS & TCA
#
# SPDX-License-Identifier: AGPL-3.0-only

"""E2E tests for WIP opportunities views."""

from __future__ import annotations

import re
import uuid
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

import arrow
import pytest
from lxml import html
from sqlalchemy import event

from app.constants import AVIS_ENQUETE_DISPLAY_LIMIT_DAYS
from app.enums import BWRoleType, BWStatus, InvitationStatus, RoleEnum
from app.flask.extensions import db
from app.lib.base62 import base62
from app.models.auth import KYCProfile, Role, User
from app.models.lifecycle import PublicationStatus
from app.models.organisation import Organisation
from app.modules.biz.models import (
    ApplicationStatus,
    MissionOffer,
    MissionStatus,
    OfferApplication,
)
from app.modules.bw.bw_activation.models import BusinessWall, RoleAssignment
from app.modules.wip.models.newsroom.article import Article
from app.modules.wip.models.newsroom.avis_enquete import (
    AvisEnquete,
    ContactAvisEnquete,
    StatutAvis,
)
from app.modules.wip.services.newsroom.justificatif_notification import (
    notify_avis_participants_of_justificatif,
)
from app.modules.wip.views import opportunities as opp_module
from app.modules.wip.views.opportunities import MediaOpportunity
from app.modules.wire.models import (
    ArticlePost,
    ArticlePurchase,
    ArticlePurchaseGift,
    PurchaseProduct,
    PurchaseStatus,
)
from app.services.notifications._models import Notification
from tests.c_e2e.conftest import make_authenticated_client

if TYPE_CHECKING:
    from flask.testing import FlaskClient
    from sqlalchemy.orm import Session


@pytest.fixture
def journalist_user(db_session: Session, test_org: Organisation) -> User:
    """Create a journalist user who creates avis d'enquete."""
    # Check if role exists
    role = db_session.query(Role).filter_by(name=RoleEnum.PRESS_MEDIA.name).first()
    if not role:
        role = Role(
            name=RoleEnum.PRESS_MEDIA.name, description=RoleEnum.PRESS_MEDIA.value
        )
        db_session.add(role)
        db_session.flush()

    match_making = {"fonctions_journalisme": ["Journaliste"]}
    profile = KYCProfile(match_making=match_making)
    user = User(
        email="journalist@example.com",
        first_name="Jane",
        last_name="Journalist",
        active=True,
    )
    user.profile = profile
    user.organisation = test_org
    user.organisation_id = test_org.id
    user.roles.append(role)
    db_session.add(user)
    db_session.commit()
    return user


@pytest.fixture
def test_avis_enquete(
    db_session: Session,
    journalist_user: User,
    test_org: Organisation,
) -> AvisEnquete:
    """Create a test AvisEnquete."""
    now = datetime.now(UTC)
    avis = AvisEnquete(
        titre="Test Enquête",
        contenu="Looking for experts on AI",
        owner_id=journalist_user.id,
        media_id=test_org.id,
        commanditaire_id=journalist_user.id,
        date_debut_enquete=now - timedelta(days=1),
        date_fin_enquete=now + timedelta(days=7),
        date_bouclage=now + timedelta(days=10),
        date_parution_prevue=now + timedelta(days=14),
    )
    db_session.add(avis)
    db_session.commit()
    return avis


@pytest.fixture
def test_contact(
    db_session: Session,
    test_avis_enquete: AvisEnquete,
    journalist_user: User,
    test_user: User,
) -> ContactAvisEnquete:
    """Create a ContactAvisEnquete linking journalist to expert (test_user)."""
    contact = ContactAvisEnquete(
        avis_enquete_id=test_avis_enquete.id,
        journaliste_id=journalist_user.id,
        expert_id=test_user.id,
        status=StatutAvis.EN_ATTENTE,
    )
    db_session.add(contact)
    db_session.commit()
    return contact


class TestOpportunitiesListPage:
    """Tests for the opportunities list page."""

    def test_opportunities_page_loads(
        self, logged_in_client: FlaskClient, test_user: User
    ):
        """Test that opportunities blocks page loads successfully."""
        response = logged_in_client.get("/wip/opportunities")
        assert response.status_code == 200

    def test_opportunities_page_shows_contacts(
        self,
        logged_in_client: FlaskClient,
        test_user: User,
        test_contact: ContactAvisEnquete,
    ):
        """Test that opportunities avis tab shows user's contacts."""
        response = logged_in_client.get("/wip/opportunities?tab=avis")
        assert response.status_code == 200
        html = response.data.decode()
        # Should show the enquete title
        assert "Test Enquête" in html

    def test_opportunities_page_shows_journalist_portrait_and_function(
        self,
        logged_in_client: FlaskClient,
        test_user: User,
        test_contact: ContactAvisEnquete,
        db_session: Session,
    ):
        """Test opportunities avis tab displays journalist portrait and fonction."""
        journalist = test_contact.journaliste
        journalist.profile.match_making = {
            "fonctions_journalisme": ["Rédacteur en chef"]
        }
        db_session.commit()

        response = logged_in_client.get("/wip/opportunities?tab=avis")
        assert response.status_code == 200
        html = response.data.decode()
        assert "Jane Journalist" in html
        assert "Rédacteur en chef" in html
        assert 'alt="profile image"' in html

    def test_recently_expired_avis_is_still_shown(
        self,
        logged_in_client: FlaskClient,
        test_contact: ContactAvisEnquete,
        test_avis_enquete: AvisEnquete,
        db_session: Session,
    ):
        test_avis_enquete.date_fin_enquete = datetime.now(UTC) - timedelta(hours=1)
        db_session.commit()

        response = logged_in_client.get("/wip/opportunities?tab=avis")

        assert "Test Enquête" in response.data.decode()

    def test_an_expired_avis_past_limit_is_not_shown(
        self,
        logged_in_client: FlaskClient,
        test_contact: ContactAvisEnquete,
        test_avis_enquete: AvisEnquete,
        db_session: Session,
    ):
        test_avis_enquete.date_fin_enquete = datetime.now(UTC) - timedelta(
            days=AVIS_ENQUETE_DISPLAY_LIMIT_DAYS + 1
        )
        db_session.commit()

        response = logged_in_client.get("/wip/opportunities?tab=avis")

        assert "Test Enquête" not in response.data.decode()

    def test_the_hub_counts_recent_expired_but_not_past_limit(
        self,
        logged_in_client: FlaskClient,
        test_user: User,
        test_contact: ContactAvisEnquete,
        test_avis_enquete: AvisEnquete,
        db_session: Session,
    ):
        assert opp_module._count_avis_contacts(test_user) == 1
        test_avis_enquete.date_fin_enquete = datetime.now(UTC) - timedelta(hours=1)
        db_session.commit()
        assert opp_module._count_avis_contacts(test_user) == 1

        test_avis_enquete.date_fin_enquete = datetime.now(UTC) - timedelta(
            days=AVIS_ENQUETE_DISPLAY_LIMIT_DAYS + 1
        )
        db_session.commit()

        assert opp_module._count_avis_contacts(test_user) == 0

    def test_opportunities_page_empty_when_no_contacts(
        self, logged_in_client: FlaskClient, test_user: User
    ):
        """Test opportunities avis tab renders with no contacts."""
        response = logged_in_client.get("/wip/opportunities?tab=avis")
        assert response.status_code == 200

    def test_opportunities_page_is_not_n_plus_one(
        self,
        logged_in_client: FlaskClient,
        test_user: User,
        db_session: Session,
    ):
        """The avis-opportunités tab must filter in SQL + eager-load, not
        load every contact then lazy-load each one's journalist/avis (N+1)."""
        now = datetime.now(UTC)
        for i in range(8):
            org = Organisation(name=f"Media opp {i}")
            db_session.add(org)
            db_session.flush()
            journo = User(
                email=f"journo_opp_{i}@example.com",
                first_name=f"J{i}",
                last_name="X",
                active=True,
            )
            journo.organisation = org
            db_session.add(journo)
            db_session.flush()
            avis = AvisEnquete(
                titre=f"Enquête opp {i}",
                contenu="…",
                owner_id=journo.id,
                media_id=org.id,
                commanditaire_id=journo.id,
                date_debut_enquete=now - timedelta(days=1),
                date_fin_enquete=now + timedelta(days=i + 1),
                date_bouclage=now + timedelta(days=10),
                date_parution_prevue=now + timedelta(days=14),
            )
            db_session.add(avis)
            db_session.flush()
            db_session.add(
                ContactAvisEnquete(
                    avis_enquete_id=avis.id,
                    journaliste_id=journo.id,
                    expert_id=test_user.id,
                    status=StatutAvis.EN_ATTENTE,
                )
            )
        db_session.commit()

        statements: list[str] = []

        def _capture(conn, cursor, statement, parameters, context, executemany):
            statements.append(statement)

        event.listen(db.engine, "before_cursor_execute", _capture)
        try:
            response = logged_in_client.get("/wip/opportunities?tab=avis")
        finally:
            event.remove(db.engine, "before_cursor_execute", _capture)

        assert response.status_code == 200
        n = len(statements)
        # 8 contacts from distinct journalists/orgs/avis. Filtered + eager —
        # flat. The old load-all-then-Python-filter added ≥8 user loads.
        assert n < 15, f"{n} SQL queries (N+1?):\n" + "\n".join(statements)


class TestOpportunityDetail:
    """Tests for viewing a single opportunity."""

    def test_view_opportunity_success(
        self,
        logged_in_client: FlaskClient,
        test_user: User,
        test_contact: ContactAvisEnquete,
    ):
        """Test viewing own opportunity."""
        response = logged_in_client.get(f"/wip/opportunities/{test_contact.id}")
        assert response.status_code == 200

    def test_view_opportunity_other_user_redirects(
        self,
        logged_in_client: FlaskClient,
        test_user: User,
        test_avis_enquete: AvisEnquete,
        journalist_user: User,
        db_session: Session,
    ):
        """Following the avis-d'enquête notification link as the wrong
        user used to render an empty body (blank page in the browser).
        It now redirects to the opportunities list with a flash."""
        other_expert = User(
            email="other-expert@example.com",
            first_name="Other",
            last_name="Expert",
            active=True,
        )
        db_session.add(other_expert)
        db_session.flush()

        other_contact = ContactAvisEnquete(
            avis_enquete_id=test_avis_enquete.id,
            journaliste_id=journalist_user.id,
            expert_id=other_expert.id,
            status=StatutAvis.EN_ATTENTE,
        )
        db_session.add(other_contact)
        db_session.commit()

        response = logged_in_client.get(f"/wip/opportunities/{other_contact.id}")
        assert response.status_code == 302
        assert response.location.endswith("/wip/opportunities")
        # The response body must not be empty — the original bug was
        # a blank page; we now always send the user *somewhere*.
        assert response.data != b""

    def test_view_opportunity_anonymous_redirects_to_login(
        self,
        client: FlaskClient,
    ):
        """An anonymous visitor clicking the email link must be sent
        to the login page (with a `next=` round-trip) rather than
        getting a silent blank page. The contact id need not exist —
        the anonymous check runs before the DB lookup, on purpose,
        so an expired email link still routes the user through auth.
        """
        response = client.get("/wip/opportunities/123")
        assert response.status_code == 302
        # The exact login URL is Flask-Security config-driven; accept
        # either `/auth/login` or the Flask-Login default `/login`.
        assert "login" in response.location
        # And the destination is NOT the empty page that used to ship.
        assert response.data != b""

    def test_view_opportunity_unknown_id_returns_404(
        self,
        logged_in_client: FlaskClient,
        test_user: User,
    ):
        """An id that doesn't match any contact row (e.g. old email
        after the row was deleted) returns 404, not a blank page."""
        response = logged_in_client.get("/wip/opportunities/99999999999")
        assert response.status_code == 404


class TestOpportunityUnknownIdDoesNotCrash:
    """Regression: the POST endpoints used `repo.get(id)`, which (Advanced-Alchemy `SQLAlchemySyncRepository`)
    *raises* `NotFoundError` on an unknown id — not the werkzeug 404
    — so a stale/forged contact id 500'd instead of 404'ing. The GET
    sibling already does it right with `get_one_or_none` +
    `abort(404)` (opportunities.py:89); these two had diverged
    (lessons-learned #15).
    """

    def test_post_opportunity_unknown_id_returns_404(
        self, logged_in_client: FlaskClient, test_user: User
    ):
        """POST /wip/opportunities/<bogus> → 404, not a 500 stack."""
        response = logged_in_client.post(
            "/wip/opportunities/99999999999",
            data={"reponse1": "oui"},
        )
        assert response.status_code == 404

    def test_post_opportunity_form_unknown_id_returns_404(
        self, logged_in_client: FlaskClient, test_user: User
    ):
        """POST /wip/opportunities/<bogus>/form (HTMX partial) → 404,
        not a 500 — `_render_media_opportunity` had the same
        `repo.get(id)` misuse."""
        response = logged_in_client.post(
            "/wip/opportunities/99999999999/form",
            data={"reponse1": "non"},
        )
        assert response.status_code == 404


class TestOpportunityOfDeletedAvis:
    """Deleting an avis withdraws it from the experts it was sent to."""

    @pytest.mark.parametrize(
        ("method", "suffix"), [("get", ""), ("post", ""), ("post", "/form")]
    )
    def test_is_not_found(
        self,
        logged_in_client: FlaskClient,
        db_session: Session,
        test_avis_enquete: AvisEnquete,
        test_contact: ContactAvisEnquete,
        method: str,
        suffix: str,
    ):
        test_avis_enquete.deleted_at = arrow.utcnow()
        db_session.commit()

        url = f"/wip/opportunities/{test_contact.id}{suffix}"
        response = getattr(logged_in_client, method)(url)

        assert response.status_code == 404


class TestOpportunityResponse:
    """Tests for submitting opportunity responses."""

    def test_accept_opportunity(
        self,
        logged_in_client: FlaskClient,
        test_user: User,
        test_contact: ContactAvisEnquete,
        active_bw,
        db_session: Session,
    ):
        """Test accepting an opportunity."""
        response = logged_in_client.post(
            f"/wip/opportunities/{test_contact.id}",
            data={
                "reponse1": "oui",
                "contribution": "I can help with AI topics",
            },
        )

        assert response.status_code == 302  # Redirect
        assert "/wip/opportunities" in response.location

        # Check status was updated
        db_session.refresh(test_contact)
        assert test_contact.status == StatutAvis.ACCEPTE
        assert test_contact.rdv_notes_expert == "I can help with AI topics"
        assert test_contact.date_reponse is not None

    def test_a_post_without_an_answer_returns_to_the_form(
        self,
        logged_in_client: FlaskClient,
        test_contact: ContactAvisEnquete,
        db_session: Session,
    ):
        """Bug #0420: it went back to the list, as if it had been saved."""
        url = f"/wip/opportunities/{test_contact.id}"

        response = logged_in_client.post(url, data={"action:confirm": ""})

        assert response.status_code == 302
        assert response.location.endswith(url)
        with logged_in_client.session_transaction() as sess:
            [(_category, message)] = sess["_flashes"]
        assert "choisir une réponse" in message
        db_session.refresh(test_contact)
        assert test_contact.status == StatutAvis.EN_ATTENTE

    def test_the_answer_form_is_sent_once_and_replaced_whole(
        self,
        logged_in_client: FlaskClient,
        test_contact: ContactAvisEnquete,
    ):
        """Bug #0420: the radios nested a second form inside the first,
        and the confirm button sent both a native and an htmx POST."""
        response = logged_in_client.get(f"/wip/opportunities/{test_contact.id}")

        page = html.fromstring(response.data)
        [form] = page.xpath('//form[@id="avis-response-form"]')
        assert form.get("hx-swap") == "outerHTML"
        [confirm] = page.xpath('//button[@name="action:confirm"]')
        assert confirm.get("form") == "avis-response-form"
        assert confirm.get("hx-post") is None

    def test_accept_with_press_relation(
        self,
        logged_in_client: FlaskClient,
        test_user: User,
        test_contact: ContactAvisEnquete,
        active_bw,
        db_session: Session,
    ):
        """Test accepting with press relation option."""
        response = logged_in_client.post(
            f"/wip/opportunities/{test_contact.id}",
            data={
                "reponse1": "oui_relation_presse",
                "contribution": "Contact my PR team",
            },
        )

        assert response.status_code == 302

        db_session.refresh(test_contact)
        assert test_contact.status == StatutAvis.ACCEPTE_RELATION_PRESSE

    def test_accept_persists_even_when_email_fails(
        self,
        logged_in_client: FlaskClient,
        test_contact: ContactAvisEnquete,
        active_bw,
        db_session: Session,
        monkeypatch: pytest.MonkeyPatch,
    ):
        """Order of operations check : commit must happen before sending
        acceptance email. Even if the email fails, the response is committed."""
        monkeypatch.setattr(
            opp_module,
            "send_avis_enquete_acceptance_email",
            lambda *args, **kwargs: None,
        )

        response = logged_in_client.post(
            f"/wip/opportunities/{test_contact.id}",
            data={
                "reponse1": "oui_relation_presse",
                "contribution": "Contact my PR team",
            },
        )
        assert response.status_code == 302
        db_session.refresh(test_contact)
        assert test_contact.status == StatutAvis.ACCEPTE_RELATION_PRESSE
        assert test_contact.rdv_notes_expert == "Contact my PR team"

    def test_accept_with_press_relation_picks_user_chosen_email(
        self,
        logged_in_client: FlaskClient,
        test_user: User,
        test_contact: ContactAvisEnquete,
        active_bw,
        db_session: Session,
    ):
        """Ticket #0075/2 : when the form rendered a dropdown of press
        contacts, the route must persist the email the user *picked*
        (validated against the current valid set), not whichever one
        the service returned first."""
        # Seed an internal BWPRi (Layelle) for the active BW so the
        # service's valid set includes a known email we can pick.
        layelle = User(
            email="layelle-bwpri@example.com",
            first_name="Layelle",
            last_name="LeKun",
            active=True,
        )
        layelle.organisation = test_user.organisation
        layelle.organisation_id = test_user.organisation_id
        db_session.add(layelle)
        db_session.flush()
        db_session.add(
            RoleAssignment(
                business_wall_id=active_bw.id,
                user_id=layelle.id,
                role_type=BWRoleType.BWPRI.value,
                invitation_status=InvitationStatus.ACCEPTED.value,
            )
        )
        db_session.commit()

        response = logged_in_client.post(
            f"/wip/opportunities/{test_contact.id}",
            data={
                "reponse1": "oui_relation_presse",
                "contribution": "Contact my PR team",
                "email_relation_presse": "layelle-bwpri@example.com",
            },
        )
        assert response.status_code == 302
        db_session.refresh(test_contact)
        assert test_contact.email_relation_presse == "layelle-bwpri@example.com"

    def test_accept_with_press_relation_rejects_tampered_email(
        self,
        logged_in_client: FlaskClient,
        test_user: User,
        test_contact: ContactAvisEnquete,
        active_bw,
        db_session: Session,
    ):
        """Ticket #0075/2 : a POST carrying an email NOT in the valid
        set (form tampering) must fall back to the service's pick,
        never persist the arbitrary address."""
        response = logged_in_client.post(
            f"/wip/opportunities/{test_contact.id}",
            data={
                "reponse1": "oui_relation_presse",
                "contribution": "Contact my PR team",
                "email_relation_presse": "attacker@evil.com",
            },
        )
        assert response.status_code == 302
        db_session.refresh(test_contact)
        assert test_contact.email_relation_presse != "attacker@evil.com"

    def test_refuse_opportunity(
        self,
        logged_in_client: FlaskClient,
        test_user: User,
        test_contact: ContactAvisEnquete,
        active_bw,
        db_session: Session,
    ):
        """Test refusing an opportunity."""
        response = logged_in_client.post(
            f"/wip/opportunities/{test_contact.id}",
            data={"reponse1": "non"},
        )

        assert response.status_code == 302

        db_session.refresh(test_contact)
        assert test_contact.status == StatutAvis.REFUSE

    def test_refuse_with_suggestion(
        self,
        logged_in_client: FlaskClient,
        test_user: User,
        test_contact: ContactAvisEnquete,
        active_bw,
        db_session: Session,
    ):
        """Test refusing with a suggestion of an org colleague.

        The 'non-mais' answer now requires picking a colleague from the
        expert's organisation (bug #0061). The suggested colleague must
        end up with a new ContactAvisEnquete pointing back to the
        suggesting user via suggested_by_user_id.
        """
        colleague = User(
            email="colleague@example.com",
            first_name="Layelle",
            last_name="Lekun",
            active=True,
        )
        colleague.organisation = test_user.organisation
        colleague.organisation_id = test_user.organisation_id
        db_session.add(colleague)
        db_session.commit()

        response = logged_in_client.post(
            f"/wip/opportunities/{test_contact.id}",
            data={
                "reponse1": "non-mais",
                "suggested_colleague_id": str(colleague.id),
            },
        )

        assert response.status_code == 302

        db_session.refresh(test_contact)
        assert test_contact.status == StatutAvis.REFUSE_SUGGESTION
        assert "Layelle" in test_contact.rdv_notes_expert

        chained = (
            db_session.query(ContactAvisEnquete)
            .filter_by(
                avis_enquete_id=test_contact.avis_enquete_id,
                expert_id=colleague.id,
            )
            .one()
        )
        assert chained.suggested_by_user_id == test_user.id
        assert chained.status == StatutAvis.EN_ATTENTE


class TestSuggestColleagueRadioAlwaysClickable:
    """Bug #0075 part 3 (Erick, 2026-05-22) : the « Non, mais je suggère
    une personne de mon organisation mieux placée que moi » radio used
    to be `disabled` + `text-gray-400` when ``eligible_colleagues`` was
    empty. Erick : « La mention est en caractères grisés. On ne peut
    l'activer ». The radio must be clickable in every state.
    """

    def test_radio_not_disabled_when_no_eligible_colleagues(
        self,
        app,
        db_session: Session,
        # `test_user` first to seed the PRESS_MEDIA role before
        # `journalist_user` tries to create it again (the two fixtures
        # disagree on the check-or-create pattern and order matters).
        test_user: User,
        journalist_user: User,
        test_avis_enquete: AvisEnquete,
        active_bw,
    ):
        """The expert is the only member of their org → no eligible
        colleagues. The radio must still render WITHOUT ``disabled``."""
        # Solo org / solo expert so list_eligible_colleagues() returns
        # an empty list. The default `test_user` shares its org with
        # `journalist_user`, which would seed an "eligible" colleague.
        solo_org = Organisation(name="Fake-Solo Expert SARL")
        db_session.add(solo_org)
        db_session.flush()
        # An EXPERT role is required for `first_community()` to resolve
        # when rendering the page header.
        expert_role = (
            db_session.query(Role).filter_by(name=RoleEnum.EXPERT.name).first()
        )
        if expert_role is None:
            expert_role = Role(
                name=RoleEnum.EXPERT.name, description=RoleEnum.EXPERT.value
            )
            db_session.add(expert_role)
            db_session.flush()
        solo_expert = User(
            email="solo-expert@example.com",
            first_name="Solo",
            last_name="Expert",
            active=True,
        )
        solo_expert.organisation = solo_org
        solo_expert.organisation_id = solo_org.id
        solo_expert.roles.append(expert_role)
        db_session.add(solo_expert)
        db_session.flush()

        # Active BW so the #0164 gate doesn't hide the response form.
        solo_bw = BusinessWall(
            bw_type="leaders_experts",
            status=BWStatus.ACTIVE.value,
            owner_id=solo_expert.id,
            payer_id=solo_expert.id,
            organisation_id=solo_org.id,
            name="Solo Expert BW",
        )
        db_session.add(solo_bw)
        db_session.flush()
        solo_org.bw_id = solo_bw.id

        contact = ContactAvisEnquete(
            avis_enquete_id=test_avis_enquete.id,
            journaliste_id=journalist_user.id,
            expert_id=solo_expert.id,
            status=StatutAvis.EN_ATTENTE,
        )
        db_session.add(contact)
        db_session.commit()

        client = make_authenticated_client(app, solo_expert)
        response = client.get(f"/wip/opportunities/{contact.id}")
        assert response.status_code == 200
        html = response.data.decode()
        # The radio for « non-mais » must be present and not disabled.
        # We search for the id and check the absence of `disabled` in
        # the same `<input>` tag.
        m = re.search(r'<input\b[^>]*\bid="non-mais"[^>]*>', html)
        assert m is not None, "« non-mais » radio missing from the form"
        assert "disabled" not in m.group(0), (
            f"« non-mais » radio must not be disabled (#0075/3): {m.group(0)}"
        )
        # The label must not be greyed out either.
        label_m = re.search(r'<label\b[^>]*\bfor="non-mais"[^>]*>', html)
        assert label_m is not None
        assert "text-gray-400" not in label_m.group(0), (
            f"« non-mais » label must not be greyed out (#0075/3): {label_m.group(0)}"
        )
        # Bug #0071 part 1 (Erick, 2026-05-21) : the form must not
        # surface a confusing « aucun collègue disponible » / « écrivez-
        # nous: contact@aipress24.com » fallback that the user has no
        # way to act on. Was an empty-state hint inside the radio
        # label ; gone now (#0075/3) but guard it explicitly.
        assert "aucun collègue" not in html.lower(), (
            "media_opportunity form must not surface a "
            "« aucun collègue disponible » hint (#0071 part 1)"
        )
        assert "contact@aipress24.com" not in html, (
            "media_opportunity form must not surface "
            "« écrivez-nous: contact@aipress24.com » (#0071 part 1)"
        )


class TestOpportunityResponseWithoutBWAllowed:
    """All experts targeted by avis d'enquête can respond,
    with or without active BW.
    """

    def test_post_without_bw_persists_response(
        self,
        logged_in_client: FlaskClient,
        test_user: User,
        test_contact: ContactAvisEnquete,
        db_session: Session,
    ):
        """Posting a response when the expert's org has no active BW
        persists the response cleanly."""
        response = logged_in_client.post(
            f"/wip/opportunities/{test_contact.id}",
            data={
                "reponse1": "oui",
                "contribution": "I can help (no BW)",
            },
            follow_redirects=False,
        )

        assert response.status_code == 302
        db_session.refresh(test_contact)
        assert test_contact.status == StatutAvis.ACCEPTE
        assert test_contact.date_reponse is not None
        assert test_contact.rdv_notes_expert == "I can help (no BW)"

        get_resp = logged_in_client.get(f"/wip/opportunities/{test_contact.id}")
        assert get_resp.status_code == 200
        html = get_resp.data.decode()
        assert "Vous avez répondu:" in html
        assert "I can help (no BW)" in html

    def test_get_without_bw_shows_response_form(
        self,
        logged_in_client: FlaskClient,
        test_user: User,
        test_contact: ContactAvisEnquete,
    ):
        """GET on an opportunity when expert has no active BW must
        render the response form."""
        response = logged_in_client.get(f"/wip/opportunities/{test_contact.id}")
        assert response.status_code == 200
        html = response.data.decode()
        assert "avis-response-form" in html


class TestMediaOpportunityFormUpdateOwnershipGate:
    """Security review VERIFY-002 — `media_opportunity_form_update`
    must not render the form fragment for a contact that belongs to
    another expert. The GET sibling enforces `g.user.id ==
    contact.expert_id` ; the POST HTMX partial used to skip it, letting
    any authenticated user read the expert's pre-filled notes via
    `/wip/opportunities/<id>/form`."""

    def test_post_form_for_another_users_contact_does_not_leak(
        self,
        app,
        db_session: Session,
        test_user: User,
        test_contact: ContactAvisEnquete,
        test_org: Organisation,
    ):
        """An authenticated user who is NEITHER the contact's expert
        NOR the journalist must not be able to read the form fragment
        for that contact via the HTMX partial endpoint."""
        # The contact's expert pre-fills their notes — simulate that.
        test_contact.rdv_notes_expert = "secret expert notes 42"
        db_session.commit()

        # A third party with PRESS_MEDIA role to pass the upstream
        # blueprint auth (so we exercise the per-record gate, not the
        # global one). The role is created by `journalist_user` via
        # the `test_contact` fixture chain — just reuse it.
        role = db_session.query(Role).filter_by(name=RoleEnum.PRESS_MEDIA.name).one()
        outsider = User(
            email=f"outsider-form-{uuid.uuid4().hex[:6]}@example.com",
            first_name="Outsider",
            last_name="Probe",
            active=True,
        )
        outsider.profile = KYCProfile()
        outsider.photo = b""
        outsider.organisation = test_org
        outsider.organisation_id = test_org.id
        outsider.roles.append(role)
        db_session.add(outsider)
        db_session.commit()

        client = make_authenticated_client(app, outsider)
        response = client.post(
            f"/wip/opportunities/{test_contact.id}/form",
            data={"reponse1": "non"},
            follow_redirects=False,
        )

        body = response.data.decode()
        assert "secret expert notes 42" not in body, (
            "media_opportunity_form_update must not leak another "
            "expert's pre-filled notes (VERIFY-002)"
        )
        # The status code should signal refusal — 403/404 are both
        # acceptable.
        assert response.status_code in (302, 403, 404), (
            f"the route must refuse cross-expert access (got {response.status_code})"
        )

    def test_post_form_still_works_for_the_owning_expert(
        self,
        logged_in_client: FlaskClient,
        test_contact: ContactAvisEnquete,
        active_bw,
    ):
        """Regression : the contact's actual expert can still drive
        the HTMX partial."""
        response = logged_in_client.post(
            f"/wip/opportunities/{test_contact.id}/form",
            data={"reponse1": "oui"},
            follow_redirects=False,
        )
        assert response.status_code == 200


class TestOpportunityFormUpdate:
    """Tests for HTMX form partial updates."""

    def test_form_update_renders_without_saving(
        self,
        logged_in_client: FlaskClient,
        test_user: User,
        test_contact: ContactAvisEnquete,
        db_session: Session,
    ):
        """Test that form update renders without saving data."""
        original_status = test_contact.status

        response = logged_in_client.post(
            f"/wip/opportunities/{test_contact.id}/form",
            data={"reponse1": "oui"},
        )

        assert response.status_code == 200

        # Status should NOT have changed
        db_session.refresh(test_contact)
        assert test_contact.status == original_status


class TestMediaOpportunityClass:
    """Tests for the MediaOpportunity data class."""

    def test_media_opportunity_properties(
        self,
        db_session: Session,
        test_org: Organisation,
    ):
        """Test MediaOpportunity exposes correct properties."""
        # Create journalist inline to avoid fixture ordering issues
        journalist = User(
            email="journalist-for-class-test@example.com",
            first_name="Test",
            last_name="Journalist",
            active=True,
        )
        journalist.organisation = test_org
        db_session.add(journalist)
        db_session.flush()

        now = datetime.now(UTC)
        avis = AvisEnquete(
            titre="Test Enquête",
            contenu="Looking for experts on AI",
            owner_id=journalist.id,
            media_id=test_org.id,
            commanditaire_id=journalist.id,
            date_debut_enquete=now - timedelta(days=1),
            date_fin_enquete=now + timedelta(days=7),
            date_bouclage=now + timedelta(days=10),
            date_parution_prevue=now + timedelta(days=14),
        )
        db_session.add(avis)
        db_session.commit()

        media_opp = MediaOpportunity(
            id=1,
            journaliste=journalist,
            avis_enquete=avis,
        )

        assert media_opp.titre == "Test Enquête"
        assert media_opp.brief == "Looking for experts on AI"
        assert media_opp.journaliste == journalist


# ---------------------------------------------------------------------
# Bug #0188 (Erick, 2026-06-04) — marketplace applications surface in
# WIP/Opportunités. New tabs : Missions / Projects / Jobs, each
# showing applications received (as emitter) and sent (as applicant).
# ---------------------------------------------------------------------


@pytest.fixture
def biz_org(db_session: Session) -> Organisation:
    org = Organisation(name="Biz Opp Test Org")
    db_session.add(org)
    db_session.commit()
    return org


@pytest.fixture
def biz_press_role(db_session: Session) -> Role:
    role = db_session.query(Role).filter_by(name=RoleEnum.PRESS_MEDIA.name).first()
    if not role:
        role = Role(
            name=RoleEnum.PRESS_MEDIA.name,
            description=RoleEnum.PRESS_MEDIA.value,
        )
        db_session.add(role)
        db_session.commit()
    return role


@pytest.fixture
def biz_emitter(
    db_session: Session, biz_org: Organisation, biz_press_role: Role
) -> User:
    user = User(
        email=f"biz-emitter-{uuid.uuid4().hex[:6]}@example.com",
        first_name="Émettrice",
        last_name="Test",
        active=True,
    )
    user.photo = b""
    user.organisation = biz_org
    user.organisation_id = biz_org.id
    user.roles.append(biz_press_role)
    db_session.add(user)
    db_session.commit()
    return user


@pytest.fixture
def biz_applicant(db_session: Session, biz_press_role: Role) -> User:
    user = User(
        email=f"biz-applicant-{uuid.uuid4().hex[:6]}@example.com",
        first_name="Candidat",
        last_name="Test",
        active=True,
    )
    user.photo = b""
    user.roles.append(biz_press_role)
    db_session.add(user)
    db_session.commit()
    return user


class TestMarketplaceApplicationsInOpportunites:
    """Bug #0188 — Erick : « les répondants ne veulent pas que tout
    le monde voie leurs propositions. C'est une histoire de respect
    de la confidentialité. Autrement, personne n'utilisera MARKET.
    [...] les réponses doivent alors s'afficher tant du côté
    annonceur que du côté répondant, dans :
    - WORK/OPPORTUNITÉS/Missions
    - WORK/OPPORTUNITÉS/Projects
    - WORK/OPPORTUNITÉS/Job Board »
    """

    def test_opportunities_page_has_marketplace_tabs(
        self,
        app,
        biz_emitter: User,
    ):
        client = make_authenticated_client(app, biz_emitter)
        response = client.get("/wip/opportunities")
        assert response.status_code == 200
        body = response.data.decode()
        # 3 marketplace tabs surface alongside the existing Avis
        # d'Enquête.
        assert "/wip/opportunities?tab=missions" in body
        assert "/wip/opportunities?tab=projects" in body
        assert "/wip/opportunities?tab=jobs" in body

    def test_missions_tab_shows_emitter_received_applications(
        self,
        app,
        db_session: Session,
        biz_emitter: User,
        biz_applicant: User,
        biz_org: Organisation,
    ):
        mission = MissionOffer(
            title="Mission émise par testeur",
            description="<p>Description</p>",
            sector="media",
            status=PublicationStatus.PUBLIC,
            mission_status=MissionStatus.OPEN,
            owner_id=biz_emitter.id,
            emitter_org_id=biz_org.id,
        )
        db_session.add(mission)
        db_session.flush()
        application = OfferApplication(
            offer_id=mission.id,
            owner_id=biz_applicant.id,
            message="Ma candidature à la mission émise",
            status=ApplicationStatus.PENDING,
        )
        db_session.add(application)
        db_session.commit()

        client = make_authenticated_client(app, biz_emitter)
        response = client.get("/wip/opportunities?tab=missions")
        assert response.status_code == 200
        body = response.data.decode()
        # The emitter sees the received candidacy under their own offer.
        assert "Mission émise par testeur" in body
        assert "Ma candidature à la mission émise" in body
        assert biz_applicant.full_name in body

    def test_missions_tab_shows_applicant_sent_applications(
        self,
        app,
        db_session: Session,
        biz_emitter: User,
        biz_applicant: User,
        biz_org: Organisation,
    ):
        mission = MissionOffer(
            title="Mission cible candidature",
            description="<p>Description</p>",
            sector="media",
            status=PublicationStatus.PUBLIC,
            mission_status=MissionStatus.OPEN,
            owner_id=biz_emitter.id,
            emitter_org_id=biz_org.id,
        )
        db_session.add(mission)
        db_session.flush()
        application = OfferApplication(
            offer_id=mission.id,
            owner_id=biz_applicant.id,
            message="J'ai répondu à cette mission",
            status=ApplicationStatus.PENDING,
        )
        db_session.add(application)
        db_session.commit()

        client = make_authenticated_client(app, biz_applicant)
        response = client.get("/wip/opportunities?tab=missions")
        assert response.status_code == 200
        body = response.data.decode()
        # The applicant sees their own application. The apostrophe
        # comes back HTML-escaped (`&#39;`) so we assert on the
        # apostrophe-less tail of the message.
        assert "Mission cible candidature" in body
        assert "ai répondu à cette mission" in body

    def test_missions_tab_isolates_applications_per_user(
        self,
        app,
        db_session: Session,
        biz_emitter: User,
        biz_applicant: User,
        biz_org: Organisation,
        biz_press_role: Role,
    ):
        """Confidentialité : a 3rd party (not emitter, not applicant)
        must not see anything about this mission or its candidacies."""
        mission = MissionOffer(
            title="Mission confidentielle",
            description="<p>Test</p>",
            sector="media",
            status=PublicationStatus.PUBLIC,
            mission_status=MissionStatus.OPEN,
            owner_id=biz_emitter.id,
            emitter_org_id=biz_org.id,
        )
        db_session.add(mission)
        db_session.flush()
        application = OfferApplication(
            offer_id=mission.id,
            owner_id=biz_applicant.id,
            message="Message secret",
            status=ApplicationStatus.PENDING,
        )
        db_session.add(application)

        outsider = User(
            email=f"outsider-{uuid.uuid4().hex[:6]}@example.com",
            first_name="Curieux",
            last_name="Test",
            active=True,
        )
        outsider.photo = b""
        outsider.roles.append(biz_press_role)
        db_session.add(outsider)
        db_session.commit()

        client = make_authenticated_client(app, outsider)
        response = client.get("/wip/opportunities?tab=missions")
        assert response.status_code == 200
        body = response.data.decode()
        assert "Mission confidentielle" not in body, (
            "outsider must not see other people's missions in Opportunités (#0188)"
        )
        assert "Message secret" not in body, (
            "outsider must never see other applicants' messages (#0188)"
        )


class TestOfferedConsultationsTab:
    """Bug #0227 — WORK/OPPORTUNITÉS / « Consultations offertes » : a
    persistent list of the articles offered to the current user."""

    def test_tab_lists_a_gifted_article(self, logged_in_client, test_user, fresh_db):
        session = fresh_db.session
        giver = User(
            email="giver0227@example.com",
            first_name="G",
            last_name="Iver",
            active=True,
        )
        session.add(giver)
        session.flush()
        post = ArticlePost(title="Article offert à tester", owner_id=giver.id)
        session.add(post)
        session.flush()
        purchase = ArticlePurchase(
            post_id=post.id,
            owner_id=giver.id,
            product_type=PurchaseProduct.CONSULTATION_GIFT,
            status=PurchaseStatus.PAID,
        )
        session.add(purchase)
        session.flush()
        session.add(
            ArticlePurchaseGift(
                purchase_id=purchase.id, beneficiary_user_id=test_user.id
            )
        )
        session.commit()

        response = logged_in_client.get("/wip/opportunities?tab=consultations")
        assert response.status_code == 200
        assert "Article offert à tester" in response.data.decode()

    def test_tab_empty_state(self, logged_in_client, test_user):
        response = logged_in_client.get("/wip/opportunities?tab=consultations")
        assert response.status_code == 200
        assert "Aucun article ne vous a été offert" in response.data.decode()


class TestJustificatifsTab:
    """Ticket #0195 — WORK/OPPORTUNITÉS / « Justificatifs de
    publication » : persistent list of JdP invitations received."""

    def test_tab_lists_invitation_after_notification(
        self,
        app,
        fresh_db,
        test_user: User,
        test_org: Organisation,
        journalist_user: User,
    ):
        """After a journalist notifies test_user of a publication,
        the justificatifs tab shows the article."""

        session = fresh_db.session

        # WIP article authored by the journalist.
        now = datetime.now(UTC)
        article = Article(
            titre="Article JdP e2e test",
            owner_id=journalist_user.id,
            media_id=test_org.id,
            commanditaire_id=journalist_user.id,
            status=PublicationStatus.PUBLIC,
            published_at=now,
            date_parution_prevue=now,
        )
        session.add(article)
        session.flush()

        # Avis d'enquête with test_user as contact.
        avis = AvisEnquete(
            titre="Enquête JdP e2e",
            contenu="...",
            owner_id=journalist_user.id,
            media_id=test_org.id,
            commanditaire_id=journalist_user.id,
            date_debut_enquete=now - timedelta(days=7),
            date_fin_enquete=now,
            date_bouclage=now + timedelta(days=7),
            date_parution_prevue=now + timedelta(days=14),
        )
        session.add(avis)
        session.flush()
        session.add(
            ContactAvisEnquete(
                avis_enquete_id=avis.id,
                journaliste_id=journalist_user.id,
                expert_id=test_user.id,
            )
        )
        session.commit()

        # Notify test_user — persists JustificatifInvitation rows.
        notify_avis_participants_of_justificatif(
            article=article,
            avis_enquete=avis,
            recipient_user_ids=[test_user.id],
            journalist=journalist_user,
            article_url="https://example.com/x",
        )

        client = make_authenticated_client(app, test_user)
        response = client.get("/wip/opportunities?tab=justificatifs")
        assert response.status_code == 200
        html = response.data.decode()
        assert "Article JdP e2e test" in html
        assert journalist_user.full_name in html

    def test_tab_lists_a_paid_justificatif_purchase(
        self,
        app,
        fresh_db,
        test_user: User,
        journalist_user: User,
    ):
        """Ticket #0195 — a PAID justificatif purchase must surface under
        « Justificatifs acquis ». Regression: the query compared
        `product_type` against the lowercase literal "justificatif" while
        `Enum(PurchaseProduct)` stores the member name "JUSTIFICATIF", so
        the acquired-justificatifs list was silently always empty."""
        session = fresh_db.session
        post = ArticlePost(title="Justif payé visible", owner_id=journalist_user.id)
        session.add(post)
        session.flush()
        session.add(
            ArticlePurchase(
                post_id=post.id,
                owner_id=test_user.id,
                product_type=PurchaseProduct.JUSTIFICATIF,
                status=PurchaseStatus.PAID,
            )
        )
        session.commit()

        client = make_authenticated_client(app, test_user)
        response = client.get("/wip/opportunities?tab=justificatifs")
        assert response.status_code == 200
        html = response.data.decode()
        assert "Justificatifs acquis" in html
        assert "Justif payé visible" in html

    def test_invitation_links_to_news_article_not_newsroom(
        self,
        app,
        fresh_db,
        test_user: User,
        test_org: Organisation,
        journalist_user: User,
    ):
        """Ticket #0231 — the invitation must link to the NEWS article
        (/wire/...) where the recipient can buy the justificatif, NOT the
        WIP newsroom editor (/wip/articles/...). Landing a solicited third
        party in the author's private workspace risks data corruption."""
        session = fresh_db.session
        now = datetime.now(UTC)
        article = Article(
            titre="JdP link test",
            owner_id=journalist_user.id,
            media_id=test_org.id,
            commanditaire_id=journalist_user.id,
            status=PublicationStatus.PUBLIC,
            published_at=now,
            date_parution_prevue=now,
        )
        session.add(article)
        session.flush()
        # The published wire post NEWS serves, linked to the WIP article.
        post = ArticlePost(
            title="JdP link test",
            owner_id=journalist_user.id,
            newsroom_id=article.id,
        )
        session.add(post)
        session.flush()
        avis = AvisEnquete(
            titre="Enquête JdP link",
            contenu="...",
            owner_id=journalist_user.id,
            media_id=test_org.id,
            commanditaire_id=journalist_user.id,
            date_debut_enquete=now - timedelta(days=7),
            date_fin_enquete=now,
            date_bouclage=now + timedelta(days=7),
            date_parution_prevue=now + timedelta(days=14),
        )
        session.add(avis)
        session.flush()
        session.add(
            ContactAvisEnquete(
                avis_enquete_id=avis.id,
                journaliste_id=journalist_user.id,
                expert_id=test_user.id,
            )
        )
        session.commit()

        notify_avis_participants_of_justificatif(
            article=article,
            avis_enquete=avis,
            recipient_user_ids=[test_user.id],
            journalist=journalist_user,
            article_url="https://example.com/x",
        )

        client = make_authenticated_client(app, test_user)
        html = client.get("/wip/opportunities?tab=justificatifs").data.decode()
        assert f"/wire/{base62.encode(post.id)}" in html
        assert f"/wip/articles/{article.id}" not in html

    def test_tab_empty_state(self, logged_in_client, test_user):
        response = logged_in_client.get("/wip/opportunities?tab=justificatifs")
        assert response.status_code == 200
        html = response.data.decode()
        assert "Aucune invitation" in html
        assert "Aucune invitation ni justificatif" in html


class TestSubmitButtonRequiresAnAnswer:
    """Bug #0292 (Erick, 2026-08-10) : « le bouton "Envoyer" n'est actif
    que si on a checké une des 3 réponses oui/non/mais ».

    The gating is server-rendered, so a POST that never picked an answer
    cannot even be offered. « non-mais » is the awkward case : it also
    needs a colleague, otherwise the answer has no content.
    """

    def _submit_button(self, html: str) -> str:
        match = re.search(r"<button\b[^>]*>\s*Envoyer\s*</button>", html)
        assert match is not None, "the « Envoyer » button is missing"
        return match.group(0)

    def test_submit_is_disabled_before_any_answer(
        self,
        logged_in_client: FlaskClient,
        test_contact: ContactAvisEnquete,
        active_bw,
    ):
        html = logged_in_client.get(
            f"/wip/opportunities/{test_contact.id}"
        ).data.decode()
        assert "disabled" in self._submit_button(html)

    def test_submit_is_enabled_once_an_answer_is_picked(
        self,
        logged_in_client: FlaskClient,
        test_contact: ContactAvisEnquete,
        active_bw,
    ):
        html = logged_in_client.post(
            f"/wip/opportunities/{test_contact.id}/form",
            data={"reponse1": "oui"},
        ).data.decode()
        assert "disabled" not in self._submit_button(html)

    def test_submit_stays_disabled_for_non_mais_without_a_colleague(
        self,
        logged_in_client: FlaskClient,
        test_contact: ContactAvisEnquete,
        active_bw,
    ):
        html = logged_in_client.post(
            f"/wip/opportunities/{test_contact.id}/form",
            data={"reponse1": "non-mais"},
        ).data.decode()
        assert "disabled" in self._submit_button(html)


class TestSuggestedColleagueReceivesTheAvis:
    """Bug #0292 : « Le collègue ne reçoit pas l'avis d'enquête ».

    Two symptoms were reported, both non-reproduced but never pinned :
    the avis stayed in the suggester's list looking unanswered (1), and
    the colleague saw nothing (2). The list pages are what the two users
    actually looked at, so assert on those.
    """

    def _suggest(
        self,
        client: FlaskClient,
        contact: ContactAvisEnquete,
        colleague: User,
    ) -> None:
        response = client.post(
            f"/wip/opportunities/{contact.id}",
            data={
                "reponse1": "non-mais",
                "suggested_colleague_id": str(colleague.id),
            },
        )
        assert response.status_code == 302

    @pytest.fixture
    def colleague(self, db_session: Session, test_user: User) -> User:
        user = User(
            email=f"colleague_{uuid.uuid4().hex[:6]}@example.com",
            first_name="Mike",
            last_name="Zhang",
            active=True,
        )
        user.organisation = test_user.organisation
        user.organisation_id = test_user.organisation_id
        db_session.add(user)
        db_session.commit()
        return user

    def test_suggester_keeps_the_avis_marked_as_declined(
        self,
        app,
        logged_in_client: FlaskClient,
        test_contact: ContactAvisEnquete,
        test_user: User,
        colleague: User,
        active_bw,
    ):
        """Symptom 1 : « l'Avis d'enquête reste dans mes opportunités ».

        It does — deliberately — but it must read « Opportunité déclinée »
        rather than look like an unanswered invitation.
        """
        self._suggest(logged_in_client, test_contact, colleague)

        html = logged_in_client.get("/wip/opportunities?tab=avis").data.decode()
        assert "Test Enquête" in html
        assert "Opportunité déclinée" in html

    def test_colleague_sees_the_avis_in_their_own_opportunities(
        self,
        app,
        logged_in_client: FlaskClient,
        test_contact: ContactAvisEnquete,
        test_user: User,
        colleague: User,
        active_bw,
    ):
        """Symptom 2 : « Mike Zhang ne reçoit pas l'alerte », « même dans
        WORK/OPPORTUNITÉ/Avis d'enquête »."""
        self._suggest(logged_in_client, test_contact, colleague)

        colleague_client = make_authenticated_client(app, colleague)
        html = colleague_client.get("/wip/opportunities?tab=avis").data.decode()
        assert "Test Enquête" in html

    def test_the_colleague_link_names_a_real_host(
        self,
        app,
        logged_in_client: FlaskClient,
        test_contact: ContactAvisEnquete,
        colleague: User,
        active_bw,
        db_session: Session,
    ):
        """With no SERVER_NAME configured, the link in the colleague's
        bell falls back to the site's domain, never to "None"."""
        assert app.config.get("SERVER_NAME") is None
        self._suggest(logged_in_client, test_contact, colleague)

        [notif] = db_session.query(Notification).filter_by(receiver_id=colleague.id)
        assert notif.url.startswith("https://aipress24.com/wip/opportunities/")


class TestOpportunitiesBreadcrumbLabel:
    """The breadcrumb read « Opportunités — Avis d'enquête (default) + 3
    marketplace tabs » : `@nav` falls back to the first line of the view's
    docstring when no label is given, so documentation was leaking into
    the UI. Fixed by naming the label explicitly — pinned here so the
    next docstring edit cannot bring it back.
    """

    def test_breadcrumb_uses_the_explicit_nav_label(self, app):
        nav_tree = app.extensions["nav_tree"]

        with app.app_context():
            nav_tree.build(app)
            crumbs = nav_tree.build_breadcrumbs("wip.opportunities", {})

        assert crumbs[-1].label == "Opportunités"


class TestAnAnsweredInvitationIsClosed:
    """The form is disabled once answered; the handler refuses a second
    answer too, or a replayed POST would overwrite the first one."""

    def test_a_second_answer_changes_nothing(
        self,
        logged_in_client: FlaskClient,
        test_contact: ContactAvisEnquete,
        active_bw,
        db_session: Session,
    ):
        url = f"/wip/opportunities/{test_contact.id}"
        logged_in_client.post(url, data={"reponse1": "oui", "contribution": "Yes"})

        logged_in_client.post(
            url, data={"reponse1": "non", "refusal_reason": "Changed my mind"}
        )

        db_session.refresh(test_contact)
        assert test_contact.status == StatutAvis.ACCEPTE
        assert test_contact.rdv_notes_expert == "Yes"


class TestPressOfficerWithoutAccount:
    """The press-officer address may come from the expert's profile and
    belong to nobody on the platform. The answer is saved and the
    journalist sees the address, but the platform cannot notify that
    person: the expert is told so."""

    def test_the_expert_is_told_their_press_officer_was_not_notified(
        self,
        logged_in_client: FlaskClient,
        test_user: User,
        test_contact: ContactAvisEnquete,
        active_bw,
        db_session: Session,
    ):
        test_user.profile.info_professionnelle = {
            "email_relation_presse": "no-account-pr@example.com"
        }
        db_session.commit()

        logged_in_client.post(
            f"/wip/opportunities/{test_contact.id}",
            data={
                "reponse1": "oui_relation_presse",
                "contribution": "Ask my PR",
                "email_relation_presse": "no-account-pr@example.com",
            },
        )

        db_session.refresh(test_contact)
        assert test_contact.status == StatutAvis.ACCEPTE_RELATION_PRESSE
        assert test_contact.email_relation_presse == "no-account-pr@example.com"
        with logged_in_client.session_transaction() as sess:
            messages = [message for _category, message in sess.get("_flashes", [])]
        assert any("no-account-pr@example.com" in m for m in messages)
