# Copyright (c) 2021-2024, Abilian SAS & TCA
#
# SPDX-License-Identifier: AGPL-3.0-only

"""Integration tests for Business Wall activation routes.

These tests verify the Flask route handlers work correctly.
"""

from __future__ import annotations

import uuid
from types import SimpleNamespace
from typing import TYPE_CHECKING

import pytest
import stripe
from flask import Flask, session
from flask_security import login_user

from app.enums import BWRoleType, BWStatus, InvitationStatus, ProfileEnum
from app.models.auth import KYCProfile, User
from app.models.organisation import Organisation
from app.modules.bw.bw_activation.models import (
    BusinessWall,
    RoleAssignment,
    Subscription,
    SubscriptionStatus,
)

if TYPE_CHECKING:
    from flask.testing import FlaskClient
    from sqlalchemy.orm import Session


def _unique_email() -> str:
    return f"test_{uuid.uuid4().hex[:8]}@example.com"


# =============================================================================
# Fixtures
# =============================================================================


@pytest.fixture
def test_org(db_session: Session) -> Organisation:
    """Create a test organisation."""
    org = Organisation(name="Test Media Org")
    db_session.add(org)
    db_session.flush()
    return org


@pytest.fixture
def test_user_media(db_session: Session, test_org: Organisation) -> User:
    """Create a test user with media profile."""
    user = User(
        email=_unique_email(),
        first_name="Media",
        last_name="Director",
        active=True,
    )
    user.organisation = test_org
    user.organisation_id = test_org.id
    db_session.add(user)
    db_session.flush()

    # KYCProfile requires complete JSON fields for metier_fonction to work
    profile = KYCProfile(
        user_id=user.id,
        profile_id="profile_media",
        profile_code=ProfileEnum.PM_DIR.value,
        profile_label="Dirigeant Presse",
        info_personnelle={"metier_principal_detail": ["Director"]},
        match_making={"fonctions_journalisme": ["Directeur de publication"]},
    )
    db_session.add(profile)
    db_session.flush()
    return user


@pytest.fixture
def authenticated_client(
    app: Flask,
    db,
    test_user_media: User,
) -> FlaskClient:
    """Create a test client logged in as test user."""
    client = app.test_client()
    with app.test_request_context():
        login_user(test_user_media)
        with client.session_transaction() as sess:
            for key, value in session.items():
                sess[key] = value
    return client


@pytest.fixture
def test_business_wall(
    db_session: Session,
    test_org: Organisation,
    test_user_media: User,
) -> BusinessWall:
    """Create a test Business Wall."""
    bw = BusinessWall(
        bw_type="media",
        status=BWStatus.ACTIVE.value,
        is_free=True,
        owner_id=test_user_media.id,
        payer_id=test_user_media.id,
        organisation_id=test_org.id,
    )
    db_session.add(bw)
    db_session.flush()

    owner_role = RoleAssignment(
        business_wall_id=bw.id,
        user_id=test_user_media.id,
        role_type=BWRoleType.BW_OWNER.value,
        invitation_status=InvitationStatus.ACCEPTED.value,
    )
    db_session.add(owner_role)
    db_session.flush()
    return bw


# =============================================================================
# Stage 1: Subscription Confirmation Routes
# =============================================================================


class TestStage1Routes:
    """Tests for Stage 1 routes (subscription confirmation)."""

    def test_index_redirects_to_confirm_subscription(
        self,
        authenticated_client: FlaskClient,
    ) -> None:
        """Index should redirect to confirm subscription for new users."""
        response = authenticated_client.get("/BW/")

        # Should redirect (302 or 303)
        assert response.status_code in (302, 303)
        assert "confirm-subscription" in response.headers.get("Location", "")

    def test_confirm_subscription_renders(
        self,
        authenticated_client: FlaskClient,
    ) -> None:
        """Confirm subscription page should render successfully."""
        response = authenticated_client.get("/BW/confirm-subscription")

        assert response.status_code == 200

    def test_select_subscription_sets_session(
        self,
        authenticated_client: FlaskClient,
    ) -> None:
        """Select subscription should set session and redirect."""
        response = authenticated_client.post(
            "/BW/select-subscription/media",
            follow_redirects=False,
        )

        assert response.status_code in (302, 303)

        # Check session was updated
        with authenticated_client.session_transaction() as sess:
            assert sess.get("bw_type") == "media"
            assert sess.get("bw_type_confirmed") is True

    def test_select_subscription_invalid_type_redirects(
        self,
        authenticated_client: FlaskClient,
    ) -> None:
        """Invalid BW type should redirect to confirm subscription."""
        response = authenticated_client.post(
            "/BW/select-subscription/invalid_type",
            follow_redirects=False,
        )

        assert response.status_code in (302, 303)
        assert "confirm-subscription" in response.headers.get("Location", "")


# =============================================================================
# Stage 2: Contact Nomination Routes
# =============================================================================


class TestStage2Routes:
    """Tests for Stage 2 routes (contact nomination)."""

    def test_nominate_contacts_requires_confirmed_type(
        self,
        authenticated_client: FlaskClient,
    ) -> None:
        """Nominate contacts should redirect if type not confirmed."""
        response = authenticated_client.get("/BW/nominate-contacts")

        assert response.status_code in (302, 303)
        assert "confirm-subscription" in response.headers.get("Location", "")

    def test_nominate_contacts_renders_with_confirmed_type(
        self,
        authenticated_client: FlaskClient,
    ) -> None:
        """Nominate contacts should render when type is confirmed."""
        # First confirm the type
        authenticated_client.post("/BW/select-subscription/media")

        response = authenticated_client.get("/BW/nominate-contacts")

        assert response.status_code == 200

    def test_submit_contacts_stores_data(
        self,
        authenticated_client: FlaskClient,
    ) -> None:
        """Submit contacts should store data in session."""
        # First confirm the type
        authenticated_client.post("/BW/select-subscription/media")

        response = authenticated_client.post(
            "/BW/submit-contacts",
            data={
                "owner_first_name": "Jean",
                "owner_last_name": "Dupont",
                "owner_email": "jean@example.com",
                "owner_phone": "+33612345678",
                "same_as_owner": "on",
            },
            follow_redirects=False,
        )

        assert response.status_code in (302, 303)

        with authenticated_client.session_transaction() as sess:
            assert sess.get("owner_first_name") == "Jean"
            assert sess.get("owner_last_name") == "Dupont"
            assert sess.get("contacts_confirmed") is True
            # Payer should be same as owner
            assert sess.get("payer_first_name") == "Jean"

    def test_submit_contacts_different_payer(
        self,
        authenticated_client: FlaskClient,
    ) -> None:
        """Submit contacts should handle different payer."""
        authenticated_client.post("/BW/select-subscription/media")

        response = authenticated_client.post(
            "/BW/submit-contacts",
            data={
                "owner_first_name": "Jean",
                "owner_last_name": "Dupont",
                "owner_email": "jean@example.com",
                "owner_phone": "+33612345678",
                "payer_first_name": "Marie",
                "payer_last_name": "Martin",
                "payer_email": "marie@example.com",
                "payer_phone": "+33698765432",
            },
            follow_redirects=False,
        )

        assert response.status_code in (302, 303)

        with authenticated_client.session_transaction() as sess:
            assert sess.get("owner_first_name") == "Jean"
            assert sess.get("payer_first_name") == "Marie"


# =============================================================================
# Stage 3: Activation Routes (Free types use the unified checkout funnel)
# =============================================================================


class TestStage3FreeRoutes:
    """Tests for Stage 3 routes (free types use the unified pricing/payment flow)."""

    def test_pricing_page_for_free_type_requires_contacts(
        self,
        authenticated_client: FlaskClient,
    ) -> None:
        """Pricing page for a free type should redirect if contacts not confirmed."""
        authenticated_client.post("/BW/select-subscription/media")

        response = authenticated_client.get("/BW/pricing/media")

        assert response.status_code in (302, 303)
        assert "nominate-contacts" in response.headers.get("Location", "")

    def test_pricing_page_for_free_type_renders(
        self,
        authenticated_client: FlaskClient,
    ) -> None:
        """Pricing page for a free type should render when prerequisites met."""
        authenticated_client.post("/BW/select-subscription/media")
        authenticated_client.post(
            "/BW/submit-contacts",
            data={
                "owner_first_name": "Jean",
                "owner_last_name": "Dupont",
                "owner_email": "jean@example.com",
                "owner_phone": "+33612345678",
                "same_as_owner": "on",
            },
        )

        response = authenticated_client.get("/BW/pricing/media")

        assert response.status_code == 200

    def test_set_pricing_free_type_without_cgv_returns_to_pricing(
        self,
        authenticated_client: FlaskClient,
    ) -> None:
        """Not accepting CGV should return to pricing page for free types."""
        authenticated_client.post("/BW/select-subscription/media")
        authenticated_client.post(
            "/BW/submit-contacts",
            data={
                "owner_first_name": "Jean",
                "owner_last_name": "Dupont",
                "owner_email": "jean@example.com",
                "owner_phone": "+33612345678",
                "same_as_owner": "on",
            },
        )

        response = authenticated_client.post(
            "/BW/set_pricing/media",
            data={},
            follow_redirects=False,
        )

        assert response.status_code in (302, 303)
        assert "/BW/pricing/media" in response.headers.get("Location", "")

    def test_set_pricing_free_type_with_cgv_goes_to_payment(
        self,
        authenticated_client: FlaskClient,
    ) -> None:
        """Accepting CGV should proceed to payment for free types."""
        authenticated_client.post("/BW/select-subscription/media")
        authenticated_client.post(
            "/BW/submit-contacts",
            data={
                "owner_first_name": "Jean",
                "owner_last_name": "Dupont",
                "owner_email": "jean@example.com",
                "owner_phone": "+33612345678",
                "same_as_owner": "on",
            },
        )

        response = authenticated_client.post(
            "/BW/set_pricing/media",
            data={"cgv_accepted": "on"},
            follow_redirects=False,
        )

        assert response.status_code in (302, 303)
        assert "/BW/payment/media" in response.headers.get("Location", "")

    def test_payment_page_for_free_type_renders(
        self,
        authenticated_client: FlaskClient,
    ) -> None:
        """Payment page for a free type should render when pricing is set."""
        authenticated_client.post("/BW/select-subscription/media")
        authenticated_client.post(
            "/BW/submit-contacts",
            data={
                "owner_first_name": "Jean",
                "owner_last_name": "Dupont",
                "owner_email": "jean@example.com",
                "owner_phone": "+33612345678",
                "same_as_owner": "on",
            },
        )
        authenticated_client.post("/BW/set_pricing/media", data={"cgv_accepted": "on"})

        response = authenticated_client.get("/BW/payment/media")

        assert response.status_code == 200

    def test_simulate_payment_for_free_type_activates(
        self,
        authenticated_client: FlaskClient,
    ) -> None:
        """Simulation mode should activate a free BW after pricing is set."""
        authenticated_client.post("/BW/select-subscription/media")
        authenticated_client.post(
            "/BW/submit-contacts",
            data={
                "owner_first_name": "Jean",
                "owner_last_name": "Dupont",
                "owner_email": "jean@example.com",
                "owner_phone": "+33612345678",
                "same_as_owner": "on",
            },
        )
        authenticated_client.post("/BW/set_pricing/media", data={"cgv_accepted": "on"})

        response = authenticated_client.post(
            "/BW/simulate_payment/media",
            follow_redirects=False,
        )

        assert response.status_code in (302, 303)
        assert "/BW/confirmation/paid" in response.headers.get("Location", "")


class TestStage3RefusesASkippedStep:
    """Each stage-3 route needs the eligibility, contacts and CGV steps."""

    def test_set_pricing_needs_eligibility(
        self, authenticated_client: FlaskClient, test_user_media: User
    ) -> None:
        response = authenticated_client.post(
            "/BW/set_pricing/media", data={"cgv_accepted": "on"}
        )

        assert "/BW/confirm-subscription" in response.headers["Location"]
        assert test_user_media.cgv_accepted_at is None

    @pytest.mark.parametrize(
        ("method", "path"),
        [
            ("get", "/BW/payment/media"),
            ("post", "/BW/checkout/media"),
            ("post", "/BW/simulate_payment/media"),
        ],
    )
    def test_payment_needs_the_cgv(
        self,
        authenticated_client: FlaskClient,
        db_session: Session,
        test_org: Organisation,
        monkeypatch: pytest.MonkeyPatch,
        method: str,
        path: str,
    ) -> None:
        monkeypatch.setattr(
            "app.modules.bw.bw_activation.routes.stage3.load_stripe_api_key",
            lambda: True,
        )
        with authenticated_client.session_transaction() as sess:
            sess["pricing_value"] = 1

        response = getattr(authenticated_client, method)(path)

        assert "/BW/confirm-subscription" in response.headers["Location"]
        assert (
            db_session.query(BusinessWall).filter_by(organisation_id=test_org.id).all()
            == []
        )


# =============================================================================
# Stage 3: Activation Routes (Paid)
# =============================================================================


class TestStage3PaidRoutes:
    """Tests for Stage 3 routes (paid activation)."""

    def test_pricing_page_requires_contacts(
        self,
        authenticated_client: FlaskClient,
    ) -> None:
        """Pricing page should redirect if contacts not confirmed."""
        authenticated_client.post("/BW/select-subscription/pr")

        response = authenticated_client.get("/BW/pricing/pr")

        assert response.status_code in (302, 303)
        assert "nominate-contacts" in response.headers.get("Location", "")

    def test_pricing_page_renders_for_paid_type(
        self,
        authenticated_client: FlaskClient,
    ) -> None:
        """Pricing page should render for paid BW types."""
        # Complete steps 1 and 2 for PR type
        authenticated_client.post("/BW/select-subscription/pr")
        authenticated_client.post(
            "/BW/submit-contacts",
            data={
                "owner_first_name": "Jean",
                "owner_last_name": "Dupont",
                "owner_email": "jean@example.com",
                "owner_phone": "+33612345678",
                "same_as_owner": "on",
            },
        )

        response = authenticated_client.get("/BW/pricing/pr")

        assert response.status_code == 200

    def test_pricing_page_renders_for_free_type(
        self,
        authenticated_client: FlaskClient,
    ) -> None:
        """Pricing page should also render for free types (unified funnel)."""
        authenticated_client.post("/BW/select-subscription/media")
        authenticated_client.post(
            "/BW/submit-contacts",
            data={
                "owner_first_name": "Jean",
                "owner_last_name": "Dupont",
                "owner_email": "jean@example.com",
                "owner_phone": "+33612345678",
                "same_as_owner": "on",
            },
        )

        response = authenticated_client.get("/BW/pricing/media")

        assert response.status_code == 200

    def test_confirmation_paid_finalises_draft_bw(
        self,
        authenticated_client: FlaskClient,
        db_session: Session,
        test_org: Organisation,
        test_user_media: User,
    ) -> None:
        """#0071/2 — a DRAFT BW (Stripe webhook never fired, or recette
        no-webhook mode) must flip to ACTIVE when its manager revisits
        /BW/confirmation/paid, and the org must be linked to it, so the
        opportunity gate (ACTIVE-only) stops blocking. Both the free and
        paid funnels now converge here, so this single route is the whole
        finalisation surface — hence the source-grep guard that expected
        the branch in two places was retired for this state assertion."""
        draft = BusinessWall(
            name="Draft Wall",
            bw_type="media",
            status=BWStatus.DRAFT.value,
            is_free=True,
            owner_id=test_user_media.id,
            payer_id=test_user_media.id,
            organisation_id=test_org.id,
        )
        db_session.add(draft)
        db_session.flush()
        db_session.add(
            RoleAssignment(
                business_wall_id=draft.id,
                user_id=test_user_media.id,
                role_type=BWRoleType.BW_OWNER.value,
                invitation_status=InvitationStatus.ACCEPTED.value,
            )
        )
        db_session.commit()

        # Shape the session the way the funnel leaves it before the
        # confirmation revisit: activated flag + type + the pinned BW.
        with authenticated_client.session_transaction() as sess:
            sess["bw_activated"] = True
            sess["bw_type"] = "media"
            sess["bw_id"] = str(draft.id)

        response = authenticated_client.get("/BW/confirmation/paid")

        assert response.status_code == 200
        db_session.expire_all()
        refreshed = db_session.get(BusinessWall, draft.id)
        assert refreshed.status == BWStatus.ACTIVE.value
        db_session.refresh(test_org)
        assert test_org.bw_id == draft.id
        assert test_org.bw_name == "Draft Wall"

    def test_set_pricing_without_cgv_redirects(
        self,
        authenticated_client: FlaskClient,
    ) -> None:
        """Set pricing without CGV should redirect back."""
        authenticated_client.post("/BW/select-subscription/pr")
        authenticated_client.post(
            "/BW/submit-contacts",
            data={
                "owner_first_name": "Jean",
                "owner_last_name": "Dupont",
                "owner_email": "jean@example.com",
                "owner_phone": "+33612345678",
                "same_as_owner": "on",
            },
        )

        response = authenticated_client.post(
            "/BW/set_pricing/pr",
            data={"client_count": "5"},
            follow_redirects=False,
        )

        assert response.status_code in (302, 303)
        assert "pricing" in response.headers.get("Location", "")

    def test_set_pricing_with_cgv_proceeds_to_payment(
        self,
        authenticated_client: FlaskClient,
    ) -> None:
        """Set pricing with CGV should proceed to payment."""
        authenticated_client.post("/BW/select-subscription/pr")
        authenticated_client.post(
            "/BW/submit-contacts",
            data={
                "owner_first_name": "Jean",
                "owner_last_name": "Dupont",
                "owner_email": "jean@example.com",
                "owner_phone": "+33612345678",
                "same_as_owner": "on",
            },
        )

        response = authenticated_client.post(
            "/BW/set_pricing/pr",
            data={"client_count": "5", "cgv_accepted": "on"},
            follow_redirects=False,
        )

        assert response.status_code in (302, 303)
        assert "payment" in response.headers.get("Location", "")

    def test_checkout_tells_the_member_to_wait_for_stripe(
        self,
        authenticated_client: FlaskClient,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Stripe can take 20 seconds or more to send the member back."""
        created: list[dict] = []

        def create_session(**kwargs):
            created.append(kwargs)
            return SimpleNamespace(url="https://checkout.stripe.com/c/pay/x")

        stage3 = "app.modules.bw.bw_activation.routes.stage3"
        product = {"id": "prod_x", "default_price": {"id": "price_x"}}
        monkeypatch.setattr(f"{stage3}.load_stripe_api_key", lambda: True)
        monkeypatch.setattr(
            f"{stage3}.allowed_bw_product_list", lambda _bw_type: [product]
        )
        monkeypatch.setattr(stripe.checkout.Session, "create", create_session)
        authenticated_client.post("/BW/select-subscription/pr")
        authenticated_client.post(
            "/BW/submit-contacts",
            data={
                "owner_first_name": "Jean",
                "owner_last_name": "Dupont",
                "owner_email": "jean@example.com",
                "owner_phone": "+33612345678",
                "same_as_owner": "on",
            },
        )
        authenticated_client.post(
            "/BW/set_pricing/pr", data={"client_count": "5", "cgv_accepted": "on"}
        )

        response = authenticated_client.post("/BW/checkout/pr")

        assert response.headers["Location"].startswith("https://checkout.stripe.com")
        [kwargs] = created
        notice = kwargs["custom_text"]["after_submit"]["message"]
        assert "30 secondes" in notice

    def test_set_pricing_employee_count_persists_for_taille_orga_prefill(
        self,
        authenticated_client: FlaskClient,
    ) -> None:
        """Ticket #0182 — POSTing an employee-count-based pricing
        must persist the value in `session["bw_employee_count"]` so
        stage B01 can pre-select the « Taille de l'organisation »
        dropdown later. The companion key survives `fill_session`,
        unlike the consumed `pricing_value`."""
        authenticated_client.post("/BW/select-subscription/leaders_experts")
        authenticated_client.post(
            "/BW/submit-contacts",
            data={
                "owner_first_name": "Jean",
                "owner_last_name": "Dupont",
                "owner_email": "jean@example.com",
                "owner_phone": "+33612345678",
                "same_as_owner": "on",
            },
        )

        authenticated_client.post(
            "/BW/set_pricing/leaders_experts",
            data={"employee_count": "50", "cgv_accepted": "on"},
            follow_redirects=False,
        )

        with authenticated_client.session_transaction() as sess:
            assert sess.get("bw_employee_count") == 50, (
                "set_pricing must persist the employee count to "
                "session['bw_employee_count'] (#0182)"
            )


class TestStage3CgvAcceptedAtStorage:
    """CGV acceptance must be persisted on the User model, not only on Subscription."""

    def test_set_pricing_free_type_stores_cgv_accepted_at_on_user(
        self,
        authenticated_client: FlaskClient,
        db_session: Session,
        test_user_media: User,
    ) -> None:
        """Accepting CGV on a free BW type writes User.cgv_accepted_at."""
        authenticated_client.post("/BW/select-subscription/media")
        authenticated_client.post(
            "/BW/submit-contacts",
            data={
                "owner_first_name": "Jean",
                "owner_last_name": "Dupont",
                "owner_email": "jean@example.com",
                "owner_phone": "+33612345678",
                "same_as_owner": "on",
            },
        )
        assert test_user_media.cgv_accepted_at is None

        authenticated_client.post(
            "/BW/set_pricing/media",
            data={"cgv_accepted": "on"},
            follow_redirects=False,
        )

        db_session.refresh(test_user_media)
        assert test_user_media.cgv_accepted_at is not None

    def test_set_pricing_paid_type_stores_cgv_accepted_at_on_user(
        self,
        authenticated_client: FlaskClient,
        db_session: Session,
        test_user_media: User,
    ) -> None:
        """Accepting CGV on a paid BW type writes User.cgv_accepted_at."""
        authenticated_client.post("/BW/select-subscription/pr")
        authenticated_client.post(
            "/BW/submit-contacts",
            data={
                "owner_first_name": "Jean",
                "owner_last_name": "Dupont",
                "owner_email": "jean@example.com",
                "owner_phone": "+33612345678",
                "same_as_owner": "on",
            },
        )
        assert test_user_media.cgv_accepted_at is None

        authenticated_client.post(
            "/BW/set_pricing/pr",
            data={"client_count": "5", "cgv_accepted": "on"},
            follow_redirects=False,
        )

        db_session.refresh(test_user_media)
        assert test_user_media.cgv_accepted_at is not None

    def test_set_pricing_without_cgv_does_not_store_cgv_accepted_at(
        self,
        authenticated_client: FlaskClient,
        db_session: Session,
        test_user_media: User,
    ) -> None:
        """Not accepting CGV must leave User.cgv_accepted_at empty."""
        authenticated_client.post("/BW/select-subscription/media")
        authenticated_client.post(
            "/BW/submit-contacts",
            data={
                "owner_first_name": "Jean",
                "owner_last_name": "Dupont",
                "owner_email": "jean@example.com",
                "owner_phone": "+33612345678",
                "same_as_owner": "on",
            },
        )

        authenticated_client.post(
            "/BW/set_pricing/media",
            data={},
            follow_redirects=False,
        )

        db_session.refresh(test_user_media)
        assert test_user_media.cgv_accepted_at is None


# =============================================================================
# Dashboard and Post-Activation Routes
# =============================================================================


class TestDashboardRoutes:
    """Tests for dashboard routes."""

    def test_dashboard_requires_activation(
        self,
        authenticated_client: FlaskClient,
    ) -> None:
        """Dashboard should redirect if BW not activated."""
        response = authenticated_client.get("/BW/dashboard")

        assert response.status_code in (302, 303)

    def test_reset_clears_session(
        self,
        authenticated_client: FlaskClient,
    ) -> None:
        """Reset should clear all session data."""
        # Set some session data
        with authenticated_client.session_transaction() as sess:
            sess["bw_type"] = "media"
            sess["bw_activated"] = True

        response = authenticated_client.post(
            "/BW/reset",
            follow_redirects=False,
        )

        assert response.status_code in (302, 303)

    def test_cancel_subscription_deactivates_bw(
        self,
        authenticated_client: FlaskClient,
        db_session: Session,
        test_business_wall: BusinessWall,
        test_user_media: User,
        test_org: Organisation,
    ) -> None:
        """POST /BW/cancel-subscription mirrors admin deactivate_bw action."""
        # Link org to BW and add a Stripe-like subscription so the BW
        # looks like a paid one.
        test_org.bw_id = test_business_wall.id
        test_org.bw_active = True
        subscription = Subscription(
            business_wall_id=test_business_wall.id,
            status=SubscriptionStatus.ACTIVE.value,
            pricing_field="stripe",
            pricing_tier="test",
            monthly_price=0,
            annual_price=0,
            stripe_customer_id="cus_test",
            stripe_subscription_id="sub_test",
        )
        db_session.add(subscription)
        db_session.flush()

        with authenticated_client.session_transaction() as sess:
            sess["bw_type"] = test_business_wall.bw_type
            sess["bw_activated"] = True
            sess["bw_id"] = str(test_business_wall.id)

        response = authenticated_client.post(
            "/BW/cancel-subscription",
            follow_redirects=False,
        )

        assert response.status_code in (302, 303)
        assert response.headers.get("Location", "") == "/wire/tab/wall"
        db_session.expire_all()
        refreshed = db_session.get(BusinessWall, test_business_wall.id)
        assert refreshed.status == BWStatus.CANCELLED.value
        db_session.refresh(test_org)
        assert test_org.bw_id is None


class TestNotAuthorizedRoute:
    """Tests for not authorized route."""

    def test_not_authorized_renders(
        self,
        authenticated_client: FlaskClient,
    ) -> None:
        """Not authorized page should render."""
        # Set an error message first
        with authenticated_client.session_transaction() as sess:
            sess["error"] = "Test error message"

        response = authenticated_client.get("/BW/not-authorized")

        assert response.status_code == 200
