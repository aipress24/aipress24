# Copyright (c) 2021-2026, Abilian SAS & TCA
#
# SPDX-License-Identifier: AGPL-3.0-only

"""`is_missing_in_this_mode` tells a missing Stripe object from one that
lives in the other mode (test vs live)."""

from __future__ import annotations

import pytest
import stripe

from app.services.stripe.utils import is_missing_in_this_mode


def _error(message: str) -> stripe.InvalidRequestError:
    return stripe.InvalidRequestError(message, param="customer")


def test_a_missing_customer_is_missing() -> None:
    assert is_missing_in_this_mode(_error("No such customer: 'cus_x'"), "customer")


@pytest.mark.parametrize(
    "message",
    [
        (
            "No such customer: 'cus_x'; a similar object exists in live mode, "
            "but a test mode key was used to make this request."
        ),
        "Stripe Tax has not been activated on your account.",
        "No such subscription: 'sub_x'",
    ],
)
def test_other_refusals_are_not_a_missing_customer(message: str) -> None:
    assert not is_missing_in_this_mode(_error(message), "customer")
