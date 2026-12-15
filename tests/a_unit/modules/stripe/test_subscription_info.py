# Copyright (c) 2021-2026, Abilian SAS & TCA
#
# SPDX-License-Identifier: AGPL-3.0-only

"""Unit tests for the `_EVENT_HANDLER_NAMES` dispatch table in
`app.modules.stripe.views.webhook`, which maps the events Stripe sends
us to the handler function name we run.
"""

from __future__ import annotations

import app.modules.stripe.views.webhook as wh
from app.modules.stripe.views.webhook import _EVENT_HANDLER_NAMES


class TestEventHandlerNames:
    """The dispatch table maps Stripe event types to handler function
    names. `on_received_event` does `globals()[handler_name]` —
    misspelling either side would crash with KeyError or NameError
    at the first matching event. These tests pin the contract on
    both sides."""

    def test_checkout_session_completed_dispatches(self):
        """Erick's #0192–0196 paid-content work relies on every
        successful Checkout firing `on_checkout_session_completed`.
        Critical to pin."""
        assert _EVENT_HANDLER_NAMES.get("checkout.session.completed") == (
            "on_checkout_session_completed"
        )

    def test_subscription_lifecycle_events_dispatch(self):
        """Deletion closes the BW and an update can suspend it; creation
        has no local effect (checkout activates the BW)."""
        assert _EVENT_HANDLER_NAMES.get("customer.subscription.created") == (
            "unmanaged_event"
        )
        assert _EVENT_HANDLER_NAMES.get("customer.subscription.deleted") == (
            "on_customer_subscription_deleted"
        )
        assert _EVENT_HANDLER_NAMES.get("customer.subscription.updated") == (
            "on_customer_subscription_updated"
        )

    def test_price_lifecycle_events_dispatch(self):
        """Price create / update / delete keep the local product
        catalogue in sync with Stripe's."""
        assert _EVENT_HANDLER_NAMES.get("price.created") == "on_price_created"
        assert _EVENT_HANDLER_NAMES.get("price.updated") == "on_price_updated"
        assert _EVENT_HANDLER_NAMES.get("price.deleted") == "on_price_deleted"

    def test_unknown_event_type_returns_no_handler(self):
        """The dispatch table is closed : Stripe events we don't
        recognise return None and fall through to `unmanaged_event`."""
        assert _EVENT_HANDLER_NAMES.get("invoice.paid") is None
        assert _EVENT_HANDLER_NAMES.get("totally.fake.event") is None

    def test_every_dispatched_handler_exists_in_module(self):
        """Source-level cross-check : every handler name in the
        dispatch table actually exists as a top-level function in
        `webhook.py`. Catches a typo in the table the moment it lands,
        not the first time the event fires in production."""
        missing = [
            name
            for name in _EVENT_HANDLER_NAMES.values()
            if not callable(getattr(wh, name, None))
        ]
        assert not missing, (
            f"_EVENT_HANDLER_NAMES references missing functions: {missing}"
        )
