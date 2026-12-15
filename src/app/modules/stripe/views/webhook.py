# Copyright (c) 2021-2024, Abilian SAS & TCA
#
# SPDX-License-Identifier: AGPL-3.0-only

from __future__ import annotations

import sys
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

import stripe
from flask import request
from sqlalchemy import select as sa_select
from stripe import SignatureVerificationError

from app.actors.justificatif import generate_justificatif
from app.constants import WEBHOOK_TEST_CUSTOMER_EMAIL
from app.enums import BWStatus, PurchaseProduct, PurchaseStatus
from app.flask.extensions import db
from app.logging import report_failure
from app.models.organisation import Organisation
from app.modules.bw.bw_activation.activate_bw import (
    PAID_CHECKOUT_STATUSES,
    activate_bw_from_checkout,
)
from app.modules.bw.bw_activation.bw_cancellation import close_business_wall_locally
from app.modules.bw.bw_activation.models import (
    BusinessWall,
    Subscription,
    SubscriptionStatus,
)
from app.modules.bw.bw_activation.payment_notifications import (
    notify_bw_payment_failed,
    notify_bw_trial_ending,
)
from app.modules.bw.bw_activation.stripe_subs_cancellation import record_stripe_period
from app.modules.bw.bw_activation.subscription_lifecycle import (
    clear_past_due,
    is_recovery_needed,
    mark_past_due,
)
from app.modules.stripe import blueprint
from app.modules.wire.models import ArticlePurchase
from app.services.stripe.customers import mirror_customer_to_org
from app.services.stripe.prices import upsert_price_from_event
from app.services.stripe.product_mirror import upsert_product_from_event
from app.services.stripe.utils import get_stripe_webhook_secret, load_stripe_api_key
from app.settings.constants import STRIPE_RESPONSE_ALWAYS_200


def info(*args: Any) -> None:
    msg = " ".join(str(x) for x in args)
    print(f"Info (Stripe Webhook): {msg}", file=sys.stderr)


def warning(*args: Any) -> None:
    msg = " ".join(str(x) for x in args)
    print(f"Warning (Stripe Webhook): {msg}", file=sys.stderr)


# ── Pure helpers for the checkout-handling path ──────────────────────
#
# Extracted from `_record_article_purchase_from_checkout` so they're
# unit-testable without spinning up a Stripe webhook POST. See
# `tests/a_unit/modules/stripe/test_webhook_helpers.py`.


def event_data_getter(data_obj):
    """Return a `.get(key, default=None)` callable that works on either
    a Python dict (test fixtures) or a `stripe.Object` (Stripe SDK v15),
    so downstream extraction code doesn't have to branch."""
    if data_obj is None:
        return lambda k, d=None: d
    if isinstance(data_obj, dict):
        return data_obj.get

    def _get(key, default=None):
        try:
            return data_obj[key]
        except (KeyError, TypeError):
            return getattr(data_obj, key, default)

    return _get


def extract_purchase_id(data_obj) -> str | None:
    """Read `metadata.purchase_id` (the local ArticlePurchase id we
    stamp when creating the Stripe Checkout session). Returns None if
    missing or empty so the caller can short-circuit cleanly."""
    get = event_data_getter(data_obj)
    metadata = get("metadata") or {}
    metadata_get = event_data_getter(metadata)
    purchase_id = metadata_get("purchase_id")
    return purchase_id or None


def extract_amount_cents_ht(data_obj) -> int | None:
    """Stripe sends both `amount_subtotal` (pre-tax) and `amount_total`
    (tax-inclusive) when `automatic_tax={"enabled": True}` is on. The
    rest of the codebase labels `ArticlePurchase.amount_cents` as
    « € HT », so we store the subtotal. Fall back to `amount_total`
    for payloads that omit the subtotal (test fixtures, manual
    replays). Returns None when neither field is present."""
    get = event_data_getter(data_obj)
    return get("amount_subtotal") or get("amount_total")


def normalise_currency_or_eur(data_obj) -> str:
    """Return the uppercased currency code, defaulting to EUR when
    Stripe didn't carry one. Mirrors the existing call site which used
    `(get("currency") or "eur").upper()`."""
    get = event_data_getter(data_obj)
    return (get("currency") or "eur").upper()


@blueprint.route("/webhook", methods=["GET", "POST"])
def webhooks():
    load_stripe_api_key()
    webhook_secret = get_stripe_webhook_secret()
    if not webhook_secret:
        msg = "STRIPE_WEBHOOK_SECRET is null"
        raise ValueError(msg)
    payload = request.data.decode("utf-8")
    received_sig = request.headers.get("Stripe-Signature", None)
    try:
        event = stripe.Webhook.construct_event(payload, received_sig, webhook_secret)
    except ValueError:
        msg = "Error while decoding Stripe event"
        warning(msg)
        if STRIPE_RESPONSE_ALWAYS_200:
            return "", 200
        return msg, 400
    except SignatureVerificationError:
        msg = "Error SignatureVerificationError"
        warning(msg)
        if STRIPE_RESPONSE_ALWAYS_200:
            return "", 200
        return msg, 400

    info(f"Stripe event received: id={event.id}, type={event.type}")
    on_received_event(event)
    return "", 200


# Event type to handler function name mapping
# Changes in june 2026, 15 events followed (no more subscription? only paiement)
_EVENT_HANDLER_NAMES = {
    "checkout.session.completed": "on_checkout_session_completed",  # suivi juin 2026
    "checkout.session.async_payment_succeeded": "on_checkout_session_completed",
    "subscription_schedule.aborted": "unmanaged_event",
    "subscription_schedule.canceled": "unmanaged_event",
    "subscription_schedule.completed": "unmanaged_event",
    "subscription_schedule.created": "unmanaged_event",
    "subscription_schedule.expiring": "unmanaged_event",
    "subscription_schedule.released": "unmanaged_event",
    "subscription_schedule.updated": "unmanaged_event",
    "customer.subscription.created": "unmanaged_event",  # suivi juin 2026
    "customer.subscription.deleted": "on_customer_subscription_deleted",  # suivi juin 2026
    "customer.subscription.paused": "unmanaged_event",  # suivi juin 2026
    "customer.subscription.pending_update_applied": "unmanaged_event",
    "customer.subscription.pending_update_expired": "unmanaged_event",
    "customer.subscription.resumed": "unmanaged_event",  # suivi juin 2026
    "customer.subscription.trial_will_end": "on_customer_subscription_trial_will_end",
    "customer.subscription.updated": "on_customer_subscription_updated",  # suivi juin 2026
    # Price mirror — local cache kept in sync with Stripe by these 3 events.
    # Spec: local-notes/specs/finances.md §4.
    "price.created": "on_price_created",  # suivi juin 2026
    "price.updated": "on_price_updated",  # suivi juin 2026
    "price.deleted": "on_price_deleted",  # suivi juin 2026
    # Product mirror — same three events, same rules. The product's
    # metadata carries the taxonomy that decides which product serves a
    # purchase, so this is what keeps price resolution off the request
    # path (2026-09-02).
    "product.created": "on_product_created",
    "product.updated": "on_product_updated",
    "product.deleted": "on_product_deleted",
    # Subscription dunning — auto-suspend / reactivate on payment.
    # Spec: local-notes/specs/finances-02.md §B.
    "invoice.payment_failed": "on_invoice_payment_failed",
    "invoice.payment_succeeded": "on_invoice_payment_succeeded",
    "invoice_payment.paid": "unmanaged_event",  # suivi juin 2026
    # Refunds — mirror a Stripe refund onto the ArticlePurchase (finances-02 §D).
    "charge.refunded": "on_charge_refunded",
    # customer — mirror billing identity onto the Organisation (finances-02 §C).
    "customer.created": "on_customer_created",  # ajout juillet 2026
    "customer.deleted": "on_customer_deleted",  # ajout juillet 2026
    "customer.updated": "on_customer_updated",  # ajout juillet 2026
    "customer.source.updated": "unmanaged_event",  # suivi juin 2026
}


def resolve_handler(
    event_type: str, registry: dict[str, str] | None = None
) -> str | None:
    """Pure lookup. Return the handler-function-name string or None.

    Extracted from `on_received_event` so the dispatch table can be
    unit-tested without patching globals(). The imperative shell
    (`on_received_event`) keeps the 1-line `globals()[name](event)`
    invocation, which belongs to integration coverage.
    """
    table = registry if registry is not None else _EVENT_HANDLER_NAMES
    return table.get(event_type)


def on_received_event(event: stripe.Event) -> None:
    handler_name = resolve_handler(event.type, _EVENT_HANDLER_NAMES)
    if handler_name is None:
        return unmanaged_event(event)
    handler = globals()[handler_name]
    return handler(event)


def _get_event_object(event: stripe.Event) -> object:
    info(f"on event:{event.id}, type={event.type}")
    data = event.data
    return data.object


def _obj_get(obj: Any, key: str, default: Any = None) -> Any:
    """Read `key` from a Stripe object, supporting both dict-like access
    (mapping payloads, test stubs) and attribute access (Stripe CLI)."""
    if hasattr(obj, "get"):
        return obj.get(key, default)
    return getattr(obj, key, default)


def unmanaged_event(event: stripe.Event) -> None:
    warning(f"Stripe event not managed: event: id={event.id}, type={event.type}")


def on_customer_subscription_deleted(event: stripe.Event) -> None:
    """Occurs whenever a customer’s subscription ends.

    data.object is a subscription. We close the BW locally so the cleanup
    matches an admin-side deactivation (roles, partnerships, org link,
    selected_bw_id, etc.).
    """
    sub = _local_subscription(_get_event_object(event))
    if sub is not None and sub.business_wall is not None:
        bw = sub.business_wall
        close_business_wall_locally(bw, commit=True)
        info(
            f"BW {bw.id} closed locally after Stripe subscription "
            f"{sub.stripe_subscription_id} was deleted."
        )


def _local_subscription(data_obj: Any) -> Subscription | None:
    """The local subscription matching a Stripe subscription payload."""
    sub_id = _obj_get(data_obj, "id")
    if not sub_id:
        return None
    return db.session.execute(
        sa_select(Subscription).where(Subscription.stripe_subscription_id == sub_id)
    ).scalar_one_or_none()


def on_price_created(event: stripe.Event) -> None:
    """Mirror a newly-created Stripe Price into the local cache."""
    _handle_price_event(event)


def on_price_updated(event: stripe.Event) -> None:
    """Reflect a Stripe Price update into the local cache."""
    _handle_price_event(event)


def on_price_deleted(event: stripe.Event) -> None:
    """Mark a deleted Stripe Price as inactive locally (never DELETE)."""
    # `price.deleted` carries `active=true` in the payload despite the
    # price being deleted Stripe-side, so force the local row inactive.
    _handle_price_event(event, force_inactive=True)


def _handle_price_event(event: stripe.Event, *, force_inactive: bool = False) -> None:
    data_obj = _get_event_object(event)
    price = upsert_price_from_event(data_obj)
    if force_inactive:
        price.active = False
    db.session.commit()


def on_product_created(event: stripe.Event) -> None:
    """Mirror a newly-created Stripe Product into the local cache."""
    _handle_product_event(event)


def on_product_updated(event: stripe.Event) -> None:
    """Reflect a Stripe Product update into the local cache.

    Metadata changes arrive here: the taxonomy an admin edits in the
    Stripe dashboard is what selects the product at buy time.
    """
    _handle_product_event(event)


def on_product_deleted(event: stripe.Event) -> None:
    """Mark a deleted Stripe Product as inactive locally (never DELETE)."""
    # As with `price.deleted`, the payload can still report `active=true`
    # for an object Stripe has deleted; force the local row inactive.
    _handle_product_event(event, force_inactive=True)


def _handle_product_event(event: stripe.Event, *, force_inactive: bool = False) -> None:
    data_obj = _get_event_object(event)
    product = upsert_product_from_event(data_obj)
    if force_inactive:
        product.active = False
    db.session.commit()


def _subscription_for_invoice_event(event: stripe.Event) -> Subscription | None:
    """Resolve the local Subscription referenced by an invoice event.

    The pinned API version carries the subscription id under
    `invoice.parent.subscription_details.subscription`.
    """
    data_obj = _get_event_object(event)
    parent = event_data_getter(data_obj)("parent")
    details = event_data_getter(parent)("subscription_details")
    sub_id = event_data_getter(details)("subscription")
    if not sub_id:
        return None
    return db.session.execute(
        sa_select(Subscription).where(Subscription.stripe_subscription_id == sub_id)
    ).scalar_one_or_none()


def on_invoice_payment_failed(event: stripe.Event) -> None:
    """A subscription invoice failed → mark PAST_DUE, start the grace clock,
    and send a dunning reminder once. The BW stays ACTIVE during the grace
    window ; the nightly `flask bw suspend-overdue` job suspends it after the
    window elapses. Spec: finances-02 §B. Idempotent."""
    sub = _subscription_for_invoice_event(event)
    if sub is None:
        unmanaged_event(event)
        return
    was_past_due = sub.status == SubscriptionStatus.PAST_DUE.value
    sub.status, sub.past_due_since = mark_past_due(
        sub.status, sub.past_due_since, datetime.now(UTC)
    )
    db.session.commit()
    if not was_past_due:
        # A mail failure must never break webhook processing.
        try:
            notify_bw_payment_failed(sub)
        except Exception as exc:
            report_failure(f"dunning mail failed for subscription {sub.id}", exc)


def on_invoice_payment_succeeded(event: stripe.Event) -> None:
    """A subscription invoice was paid → clear PAST_DUE and reactivate a BW
    suspended for non-payment. No-op on a normal renewal. Spec: finances-02 §B."""
    sub = _subscription_for_invoice_event(event)
    if sub is None:
        unmanaged_event(event)
        return
    if not is_recovery_needed(sub.status, sub.past_due_since):
        return
    bw = sub.business_wall
    bw_status = bw.status if bw is not None else BWStatus.ACTIVE.value
    sub.status, new_bw_status = clear_past_due(sub.status, bw_status)
    sub.past_due_since = None
    if bw is not None:
        bw.status = new_bw_status
        bw.mirror_on_organisation()
    db.session.commit()


def on_customer_subscription_trial_will_end(event: stripe.Event) -> None:
    """Stripe sends this three days before a trial ends: remind the BW
    owner that the first invoice follows. Spec: finances §5.5.

    data.object is a subscription."""
    data_obj = _get_event_object(event)
    sub = _local_subscription(data_obj)
    trial_end = _obj_get(data_obj, "trial_end")
    if sub is None or not trial_end:
        unmanaged_event(event)
        return
    # A mail failure must never break webhook processing.
    try:
        notify_bw_trial_ending(sub, datetime.fromtimestamp(trial_end, UTC))
    except Exception as exc:
        report_failure(f"trial reminder failed for subscription {sub.id}", exc)


def _maybe_suspend_on_unpaid(data_obj) -> None:
    """Safety net: if Stripe reports the subscription as `unpaid` (dunning
    retries exhausted), suspend the BW immediately instead of waiting for the
    nightly job. Spec: finances-02 §B."""
    if _obj_get(data_obj, "status") != "unpaid":
        return
    sub = _local_subscription(data_obj)
    if sub is None:
        return
    sub.status = SubscriptionStatus.PAST_DUE.value
    if sub.past_due_since is None:
        sub.past_due_since = datetime.now(UTC)
    bw = sub.business_wall
    if bw is not None and bw.status == BWStatus.ACTIVE.value:
        bw.status = BWStatus.SUSPENDED.value
        bw.mirror_on_organisation()
    db.session.commit()


def on_charge_refunded(event: stripe.Event) -> None:
    """A charge was refunded in Stripe → mark the matching ArticlePurchase
    REFUNDED. The purchase aggregates already exclude REFUNDED, so the Vues /
    Ventes counters update automatically. Spec: finances-02 §D."""
    data_obj = _get_event_object(event)
    payment_intent_id = _obj_get(data_obj, "payment_intent")
    if not payment_intent_id:
        return
    purchase = db.session.execute(
        sa_select(ArticlePurchase).where(
            ArticlePurchase.stripe_payment_intent_id == payment_intent_id
        )
    ).scalar_one_or_none()
    if purchase is None:
        return
    purchase.status = PurchaseStatus.REFUNDED
    db.session.commit()


def _set_webhook_test_flag(email: str) -> None:
    """Persist a DB flag for the admin Stripe webhook test."""
    from app.models.admin import WebhookTestFlag

    flag = db.session.get(WebhookTestFlag, email)
    if flag is None:
        flag = WebhookTestFlag(customer_email=email)
        db.session.add(flag)


def _clear_webhook_test_flag(email: str) -> None:
    """Remove the DB flag for the admin Stripe webhook test."""
    from app.models.admin import WebhookTestFlag

    flag = db.session.get(WebhookTestFlag, email)
    if flag is not None:
        db.session.delete(flag)


def on_customer_created(event: stripe.Event) -> None:
    """Customer created in Stripe.

    Currently only used for the webhook test.
    """
    data_obj = _get_event_object(event)
    email = _obj_get(data_obj, "email")
    if email == WEBHOOK_TEST_CUSTOMER_EMAIL:
        _set_webhook_test_flag(email)
        db.session.commit()


def on_customer_deleted(event: stripe.Event) -> None:
    """Customer deleted in Stripe.

    Currently only used for the webhook test.
    """
    data_obj = _get_event_object(event)
    email = _obj_get(data_obj, "email")
    if email == WEBHOOK_TEST_CUSTOMER_EMAIL:
        _clear_webhook_test_flag(email)
        db.session.commit()


def on_customer_updated(event: stripe.Event) -> None:
    """Mirror the Stripe Customer billing identity (VAT, address, email)
    onto its Organisation. No-op if the customer isn't bound to an org.
    Spec: finances-02 §C."""
    data_obj = _get_event_object(event)
    customer_id = _obj_get(data_obj, "id")
    if not customer_id:
        return
    org = db.session.execute(
        sa_select(Organisation).where(Organisation.stripe_customer_id == customer_id)
    ).scalar_one_or_none()
    if org is None:
        return
    mirror_customer_to_org(org, data_obj)
    db.session.commit()


def on_customer_subscription_updated(event: stripe.Event) -> None:
    """Occurs whenever a subscription changes (e.g., switching from one
    plan to another, or changing the status from trial to active).

    data.object is a subscription. Records the end of the paid period and
    a cancellation scheduled from the app or the Stripe portal, and
    suspends the BW on the `unpaid` status. The payment status itself
    follows the invoice events."""
    data_obj = _get_event_object(event)
    sub = _local_subscription(data_obj)
    if sub is None:
        unmanaged_event(event)
        return
    record_stripe_period(sub, data_obj)
    db.session.commit()
    _maybe_suspend_on_unpaid(data_obj)


def on_checkout_session_completed(event: stripe.Event) -> None:
    """Activate a BW when a Stripe Checkout Session is paid.

    Also handles `checkout.session.async_payment_succeeded`. The session
    created by `/BW/checkout` carries `client_reference_id=<bw_id>`, which
    links the Stripe subscription to the local BW + Subscription.

    Idempotent : subsequent calls for the same session id are no-ops.
    """

    data_obj = _get_event_object(event)
    # `data_obj` is a stripe.api_resources.checkout.Session; support both
    # dict-like access (test fixtures) and attribute/bracket access (SDK v15).
    get = event_data_getter(data_obj)

    mode = get("mode")
    if mode == "payment":
        _record_article_purchase_from_checkout(data_obj)
        return

    if mode != "subscription":
        warning(f"checkout.session.completed with unexpected mode={mode!r}")
        return

    session_id = get("id")
    if get("payment_status") not in PAID_CHECKOUT_STATUSES:
        info(f"checkout session {session_id} not paid yet; waiting for payment")
        return
    metadata = get("metadata") or {}
    bw_id = get("client_reference_id") or event_data_getter(metadata)("bw_id")
    if not bw_id:
        warning(f"checkout.session.completed without bw_id: {session_id}")
        return

    try:
        bw_uuid = UUID(str(bw_id))
    except (ValueError, TypeError):
        warning(f"invalid bw_id on checkout session {session_id}: {bw_id!r}")
        return

    # Idempotency: if we've already processed this session, stop here.
    existing = db.session.execute(
        sa_select(Subscription).where(
            Subscription.stripe_checkout_session_id == session_id
        )
    ).scalar_one_or_none()
    if existing is not None:
        info(f"checkout session {session_id} already recorded; skip")
        return

    bw = db.session.execute(
        sa_select(BusinessWall).where(BusinessWall.id == bw_uuid)
    ).scalar_one_or_none()
    if bw is None:
        warning(f"checkout.session.completed for unknown BW {bw_uuid}")
        return

    activate_bw_from_checkout(
        bw=bw,
        customer_id=get("customer"),
        subscription_id=get("subscription"),
        checkout_session_id=session_id,
    )
    db.session.commit()


def _record_article_purchase_from_checkout(data_obj) -> None:
    """Persist an ArticlePurchase on successful one-off checkout.

    Reads `purchase_id` from the session `metadata` (set when we created
    the session) and flips the local row to PAID. Idempotent via unique
    `stripe_checkout_session_id`.
    """
    get = event_data_getter(data_obj)
    session_id = get("id")
    purchase_id = extract_purchase_id(data_obj)
    if not purchase_id:
        warning(f"payment checkout without purchase_id metadata: {session_id}")
        return

    existing = db.session.execute(
        sa_select(ArticlePurchase).where(
            ArticlePurchase.stripe_checkout_session_id == session_id
        )
    ).scalar_one_or_none()
    if existing is not None:
        info(f"article purchase checkout {session_id} already recorded; skip")
        return

    try:
        purchase = db.session.execute(
            sa_select(ArticlePurchase).where(ArticlePurchase.id == int(purchase_id))
        ).scalar_one_or_none()
    except (ValueError, TypeError):
        warning(
            f"invalid purchase_id metadata on session {session_id}: {purchase_id!r}"
        )
        return

    if purchase is None:
        warning(f"payment checkout for unknown purchase {purchase_id}")
        return

    purchase.stripe_checkout_session_id = session_id
    purchase.stripe_payment_intent_id = get("payment_intent")
    # HT vs TTC and currency normalisation are unit-tested separately ;
    # see `tests/a_unit/modules/stripe/test_webhook_helpers.py`.
    purchase.amount_cents = extract_amount_cents_ht(data_obj)
    purchase.currency = normalise_currency_or_eur(data_obj)
    purchase.status = PurchaseStatus.PAID
    purchase.paid_at = datetime.now(UTC)
    db.session.commit()
    info(
        f"ArticlePurchase {purchase.id} PAID "
        f"(post={purchase.post_id}, product={purchase.product_type})"
    )

    # Trigger downstream effects per product type.

    if purchase.product_type == PurchaseProduct.JUSTIFICATIF:
        # Wrap the Dramatiq enqueue. If Redis is transiently down, an
        # unwrapped `.send()` would raise → the webhook 500s → Stripe
        # retries → the upstream idempotency guard short-circuits →
        # `generate_justificatif.send()` is never re-attempted. Buyer
        # paid, no PDF ever produced.
        try:
            generate_justificatif.send(purchase.id)
        except Exception as exc:
            report_failure(
                f"justificatif: generate_justificatif.send failed "
                f"(purchase {purchase.id})",
                exc,
            )
    elif purchase.product_type == PurchaseProduct.CONSULTATION_GIFT:
        # Ticket #0194 — notify each beneficiary of the gift now that
        # the parent purchase is PAID. Inline + best-effort : a notif
        # glitch must not poison the webhook ack and trigger a Stripe
        # retry.
        from app.modules.wire.services.gift_notification import (
            notify_gift_beneficiaries,
        )

        try:
            notify_gift_beneficiaries(purchase.id)
        except Exception as exc:
            report_failure(
                f"consultation_gift: notify_gift_beneficiaries failed "
                f"(purchase {purchase.id})",
                exc,
            )
    elif purchase.product_type == PurchaseProduct.CESSION:
        # Ticket #0196 — cloche + email acknowledgment to the buyer.
        # Inline call (cheap, idempotent upstream) ; wrapped in
        # try/except so a notification glitch doesn't poison the
        # webhook response and trigger a Stripe retry.
        from app.modules.wire.services.cession_notification import (
            notify_cession_purchase,
        )

        try:
            notify_cession_purchase(purchase.id)
        except Exception as exc:
            report_failure(
                f"cession_purchase: notify_cession_purchase failed "
                f"(purchase {purchase.id})",
                exc,
            )
