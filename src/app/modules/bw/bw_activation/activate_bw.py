# Copyright (c) 2021-2026, Abilian SAS & TCA
#
# SPDX-License-Identifier: AGPL-3.0-only

"""Business Wall activation helpers shared between Stripe webhooks and checkout."""

from __future__ import annotations

from datetime import UTC, datetime

from loguru import logger

from app.enums import BWStatus
from app.flask.extensions import db
from app.models.organisation import Organisation
from app.modules.bw.bw_activation.bw_creation import ensure_bw_owner_role
from app.modules.bw.bw_activation.models import (
    BusinessWall,
    Subscription,
    SubscriptionStatus,
)
from app.modules.bw.bw_activation.user_utils import (
    get_active_business_wall_for_organisation,
)

#: `checkout.Session.payment_status` values under which a subscription
#: Checkout may activate its BW. A session completed with an async payment
#: method still pending reports "unpaid".
PAID_CHECKOUT_STATUSES = frozenset({"paid", "no_payment_required"})


def activate_bw_from_checkout(
    *,
    bw: BusinessWall,
    customer_id: str,
    subscription_id: str,
    checkout_session_id: str,
) -> None:
    """Wire a Stripe Checkout success into the local BW / Subscription.

    A checkout that would give the organisation a second paid subscription
    (another active BW, or this BW already bound to another Stripe
    subscription) changes nothing locally and is logged as an error: the
    extra Stripe subscription is left for an operator to cancel and refund.

    Caller is responsible for committing. Kept side-effect-free at the DB
    transaction level so tests can call this helper directly inside their
    transaction wrapper without leaking state into the next test.
    """
    if duplicate := _duplicate_subscription_reason(bw, subscription_id):
        logger.error(
            f"Checkout {checkout_session_id} not applied to BW {bw.id}: {duplicate}. "
            f"Stripe subscription {subscription_id} (customer {customer_id}) "
            "needs cancelling and refunding."
        )
        return

    sub = bw.subscription
    if sub is None:
        sub = Subscription(
            business_wall_id=bw.id,
            pricing_field="stripe",
            pricing_tier="via_pricing_table",
            monthly_price=0,
            annual_price=0,
        )
        db.session.add(sub)

    sub.stripe_customer_id = customer_id
    sub.stripe_subscription_id = subscription_id
    sub.stripe_checkout_session_id = checkout_session_id
    sub.status = SubscriptionStatus.ACTIVE.value
    sub.started_at = datetime.now(UTC)

    _bind_customer_to_organisation(bw, customer_id)

    bw.status = BWStatus.ACTIVE.value
    bw.mirror_on_organisation()
    ensure_bw_owner_role(bw)
    logger.info(
        f"BW {bw.id} activated via Stripe Checkout "
        f"(customer={customer_id}, subscription={subscription_id})"
    )


def _duplicate_subscription_reason(bw: BusinessWall, subscription_id: str) -> str:
    """Why applying `subscription_id` to `bw` would duplicate a paid
    subscription, or "" when it would not."""
    sub = bw.subscription
    if (
        sub is not None
        and sub.status == SubscriptionStatus.ACTIVE.value
        and sub.stripe_subscription_id
        and sub.stripe_subscription_id != subscription_id
    ):
        return f"BW already bound to subscription {sub.stripe_subscription_id}"
    org = bw.get_organisation()
    active_bw = get_active_business_wall_for_organisation(org) if org else None
    if active_bw is not None and active_bw.id != bw.id:
        return f"organisation {org.id} already has active BW {active_bw.id}"
    return ""


def _bind_customer_to_organisation(bw: BusinessWall, customer_id: str) -> None:
    """Pin the Stripe customer to the BW's organisation, first time only.

    A previous binding is never overwritten — silent reassignment would
    detach the org from its existing Stripe history.
    """
    if not (bw.organisation_id and customer_id):
        return
    org = db.session.get(Organisation, bw.organisation_id)
    if org is None or org.stripe_customer_id:
        return
    org.stripe_customer_id = customer_id
