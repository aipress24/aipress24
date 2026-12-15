# Copyright (c) 2025, Abilian SAS & TCA
#
# SPDX-License-Identifier: AGPL-3.0-only

"""Cancel a Stripe subscription, now or at the end of the paid period, and
record its dates on the local subscription."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

import stripe

from app.logging import warn
from app.services.stripe.utils import (
    attr_or_item_getter,
    is_missing_in_this_mode,
    load_stripe_api_key,
)

if TYPE_CHECKING:
    from app.modules.bw.bw_activation.models import Subscription


def cancel_stripe_subscription(stripe_subscription_id: str) -> bool:
    """Cancel a Stripe subscription immediately.

    Args:
        stripe_subscription_id: The Stripe subscription identifier.

    Returns:
        True when Stripe has cancelled the subscription, when it reports
        no such subscription, or when this deployment has no Stripe at
        all. **False whenever we asked Stripe and did not get an
        answer** — a network failure, a refused call.

    A `retrieve` used to run first and *any* failure of it was read as
    "nothing to cancel", so a transient outage had the caller record a
    successful cancellation while Stripe kept billing. The pre-flight
    is gone: the `cancel` call below already reports an unknown
    subscription, and that is the only failure that means the
    subscription is not running.

    An unconfigured API key stays a `True`, deliberately. It is a static
    fact about the deployment, not a call that failed — there is no
    Stripe here to bill anyone, and refusing would wedge every
    cancellation on an installation that never used Stripe.
    """
    if not load_stripe_api_key():
        warn(
            f"Not cancelling Stripe subscription {stripe_subscription_id!r}: "
            "no Stripe API key configured on this deployment"
        )
        return True

    try:
        stripe.Subscription.cancel(stripe_subscription_id)
    except stripe.InvalidRequestError as e:
        if is_missing_in_this_mode(e, "subscription"):
            warn(
                f"Stripe subscription {stripe_subscription_id!r} already removed "
                "or unknown; treating as cancelled"
            )
            return True
        warn(f"Stripe error cancelling subscription {stripe_subscription_id!r}: {e}")
        return False
    except stripe.StripeError as e:
        warn(f"Failed to cancel Stripe subscription {stripe_subscription_id!r}: {e}")
        return False
    return True


def schedule_stripe_cancellation(sub: Subscription) -> None:
    """Ask Stripe to stop `sub` at the end of the paid period, and record
    that end date. The BW stays active until Stripe ends the subscription
    and sends `customer.subscription.deleted`.

    Raises `stripe.StripeError` when Stripe refuses or cannot be reached.
    """
    assert sub.stripe_subscription_id
    stripe_sub = stripe.Subscription.modify(
        sub.stripe_subscription_id, cancel_at_period_end=True
    )
    record_stripe_period(sub, stripe_sub)


def record_stripe_period(sub: Subscription, stripe_sub: Any) -> None:
    """Copy from a Stripe subscription the date the paid period ends and,
    when a cancellation is scheduled, the date it was requested.

    `expires_at` is the next renewal, or the end of the subscription when
    it is cancelled; `cancelled_at` is None unless a cancellation is
    scheduled (resuming in the Stripe portal clears it).
    """
    get = attr_or_item_getter(stripe_sub)
    ends_at = get("cancel_at") or get("current_period_end") or _item_period_end(get)
    sub.expires_at = _from_timestamp(ends_at)
    if get("cancel_at_period_end") or get("cancel_at"):
        sub.cancelled_at = _from_timestamp(get("canceled_at")) or datetime.now(UTC)
    else:
        sub.cancelled_at = None


def _item_period_end(get) -> int | None:
    """The period end of the first item: where Stripe puts it since the
    API stopped carrying it on the subscription itself."""
    items = attr_or_item_getter(get("items"))("data") or []
    return attr_or_item_getter(items[0])("current_period_end") if items else None


def _from_timestamp(value: int | None) -> datetime | None:
    return datetime.fromtimestamp(value, UTC) if value else None
