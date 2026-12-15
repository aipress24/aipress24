# Copyright (c) 2021-2026, Abilian SAS & TCA
#
# SPDX-License-Identifier: AGPL-3.0-only

"""Verify that every search signal is wired to its receiver.

What each receiver queues, and when, is covered in
``tests/c_e2e/modules/search/test_full_loop.py``: the job is queued once
the transaction commits, which needs a database that really commits.
"""

from __future__ import annotations

import pytest

from app.modules.search import receivers
from app.signals import (
    article_published,
    article_unpublished,
    article_updated,
    communique_published,
    communique_unpublished,
    communique_updated,
    event_published,
    event_unpublished,
    event_updated,
    marketplace_published,
    marketplace_unpublished,
    org_activated,
    org_deactivated,
    user_activated,
    user_deactivated,
    wall_post_deleted,
    wall_post_published,
)


@pytest.mark.parametrize(
    ("signal", "receiver"),
    [
        (article_published, receivers._reindex_article),
        (article_unpublished, receivers._reindex_article),
        (article_updated, receivers._reindex_article),
        (communique_published, receivers._reindex_press_release),
        (communique_unpublished, receivers._reindex_press_release),
        (communique_updated, receivers._reindex_press_release),
        (event_published, receivers._reindex_event),
        (event_unpublished, receivers._reindex_event),
        (event_updated, receivers._reindex_event),
        (marketplace_published, receivers._reindex_marketplace),
        (marketplace_unpublished, receivers._reindex_marketplace),
        (wall_post_published, receivers._reindex_wall_post),
        (wall_post_deleted, receivers._reindex_wall_post),
        (user_activated, receivers._reindex_user),
        (user_deactivated, receivers._reindex_user),
        (org_activated, receivers._reindex_organisation),
        (org_deactivated, receivers._reindex_organisation),
    ],
)
def test_every_signal_reaches_its_receiver(signal, receiver):
    """Stacked `connect` decorators are easy to drop one of by accident.

    Inspecting `signal.receivers` fires nothing, so this stays safe for
    the reason the module docstring gives.
    """
    connected = [
        target
        for ref in signal.receivers.values()
        if (target := ref() if callable(ref) and not hasattr(ref, "__func__") else ref)
        is not None
    ]

    assert receiver in connected, (
        f"{receiver.__name__} not connected to the signal; "
        f"connected: {[getattr(fn, '__name__', fn) for fn in connected]}"
    )
