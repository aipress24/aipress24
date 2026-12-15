# Copyright (c) 2021-2026, Abilian SAS & TCA
#
# SPDX-License-Identifier: AGPL-3.0-only

"""Checkout reuses the organisation's Stripe Customer whoever pays: a
second Customer would hold the subscription the billing portal, opened on
the organisation's Customer, cannot show."""

from __future__ import annotations

from types import SimpleNamespace

import stripe

from app.modules.bw.bw_activation.routes.stage3 import (
    _resolve_stripe_customer_kwargs_for_payer,
)


def test_a_payer_with_another_email_reuses_the_org_customer(monkeypatch) -> None:
    monkeypatch.setattr(
        stripe.Customer,
        "retrieve",
        lambda _id, **_kw: SimpleNamespace(email="first-payer@example.com"),
    )

    kwargs = _resolve_stripe_customer_kwargs_for_payer(
        "cus_org", "new-payer@example.com"
    )

    assert kwargs == {"customer": "cus_org"}


def test_without_a_customer_the_payer_email_is_prefilled() -> None:
    kwargs = _resolve_stripe_customer_kwargs_for_payer(None, "payer@example.com")

    assert kwargs == {"customer_email": "payer@example.com"}
