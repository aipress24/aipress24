# Copyright (c) 2021-2024, Abilian SAS & TCA
#
# SPDX-License-Identifier: AGPL-3.0-only

"""End-to-end search indexing loop: signal → broker → actor → engine.

The other integration tests in this directory call the actor function
directly via ``reindex_from_source.fn(...)``, bypassing the Dramatiq
broker. These tests instead exercise the *real* ``.send()`` path:

1. A domain receiver enqueues a message into the StubBroker.
2. We pull the encoded message off the queue.
3. We decode it and dispatch to the registered actor.
4. We assert the side effect (engine state) is what we expect.

This catches anything that would break the actor registration, the
message encoding, or the source_type/id arg dispatch — none of which
the ``.fn()``-based tests touch.
"""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace
from typing import TYPE_CHECKING
from uuid import uuid4

import dramatiq
import pytest
import svcs.flask
from dramatiq.brokers.stub import StubBroker
from dramatiq.message import Message
from wesh.backends.filedb.filestore import RamStorage

from app.models.auth import User
from app.models.lifecycle import PublicationStatus
from app.modules.search import receivers
from app.modules.search.engine import SearchEngine
from app.modules.search.receivers import _reindex_article
from app.modules.wire.models import ArticlePost
from app.signals import article_published

if TYPE_CHECKING:
    from collections.abc import Iterator


@pytest.fixture
def test_engine(app) -> Iterator[SearchEngine]:
    engine = SearchEngine(RamStorage(), indexname=f"test_{uuid4().hex[:12]}")
    previous = svcs.flask.overwrite_value(SearchEngine, engine)
    try:
        yield engine
    finally:
        if previous is not None:
            svcs.flask.overwrite_value(SearchEngine, previous)


@pytest.fixture
def stub_broker() -> StubBroker:
    """The app's broker should already be a StubBroker under TESTING.
    We just flush it before each test so prior messages don't leak.
    """
    broker = dramatiq.get_broker()
    assert isinstance(broker, StubBroker), (
        "tests must run with the StubBroker; "
        "init_dramatiq() should pick it up via TESTING=True"
    )
    broker.flush_all()
    return broker


def _drain_one(broker: StubBroker, queue_name: str = "default") -> Message:
    """Pop one message off ``queue_name`` and decode it. Fails the
    test if the queue is empty."""
    queue = broker.queues[queue_name]
    raw = queue.get_nowait()
    queue.task_done()
    return Message.decode(raw)


def _dispatch(broker: StubBroker, message: Message) -> None:
    """Invoke the actor function for ``message`` synchronously. Skips
    the worker thread machinery to keep tests in the request's SQLA
    session — equivalent to what a real worker would do once the
    request transaction has committed.
    """
    actor = broker.get_actor(message.actor_name)
    actor.fn(*message.args, **message.kwargs)


class TestSignalToEngineLoop:
    def test_article_signal_enqueues_and_indexes(
        self, app, db_session, stub_broker, test_engine
    ):
        """The full chain: domain signal fires → search receiver
        enqueues → message is on the broker → dispatching it indexes
        the post in the engine.
        """
        with app.test_request_context():
            # Set up the wire-side mirror that the actor will look up.
            owner = User(email="loop_owner@example.com")
            db_session.add(owner)
            db_session.flush()
            post = ArticlePost(
                owner=owner,
                title="Full loop article",
                content="Body about distributed systems.",
                status=PublicationStatus.PUBLIC,
                published_at=datetime(2026, 1, 1, tzinfo=UTC),
            )
            post.newsroom_id = 12345
            db_session.add(post)
            db_session.flush()

            # Fire the *search* receiver directly: firing the actual
            # blinker signal would also invoke wire/receivers.py which
            # expects a real wip Article model — that's not what we're
            # testing here.
            _reindex_article(SimpleNamespace(id=12345))
            db_session.commit()

            # Message should now be on the broker.
            message = _drain_one(stub_broker)
            assert message.actor_name == "reindex_from_source"
            assert tuple(message.args) == ("article", 12345)
            assert message.kwargs == {}

            # Dispatch the message: this should reach the engine.
            _dispatch(stub_broker, message)

            hits = test_engine.search("distributed systems")
            assert len(hits) == 1
            assert hits[0]["title"] == "Full loop article"

    @pytest.mark.parametrize(
        ("receiver", "source_type"),
        [
            (receivers._reindex_article, "article"),
            (receivers._reindex_press_release, "press_release"),
            (receivers._reindex_event, "event"),
            (receivers._reindex_marketplace, "marketplace"),
            (receivers._reindex_wall_post, "wall_post"),
            (receivers._reindex_user, "user"),
            (receivers._reindex_organisation, "organisation"),
        ],
    )
    def test_the_job_is_queued_once_the_transaction_commits(
        self, app, db_session, stub_broker, receiver, source_type
    ):
        """The broker writes on its own connection: a job queued before the
        commit can read the rows as they were before the change."""
        with app.test_request_context():
            db_session.add(User(email="pending@example.com"))
            db_session.flush()
            receiver(SimpleNamespace(id=42))
            assert stub_broker.queues["default"].qsize() == 0

            db_session.commit()

            message = _drain_one(stub_broker)
            assert tuple(message.args) == (source_type, 42)
            assert stub_broker.queues["default"].qsize() == 0

    def test_the_job_is_queued_at_once_when_nothing_awaits_a_commit(
        self, app, db_session, stub_broker
    ):
        """Some views emit the signal after their own commit."""
        with app.test_request_context():
            db_session.add(User(email="committed@example.com"))
            db_session.commit()

            receivers._reindex_wall_post(SimpleNamespace(id=7))

            assert tuple(_drain_one(stub_broker).args) == ("wall_post", 7)

    def test_search_receiver_is_connected_to_article_published(self):
        """The search receiver must be subscribed to the domain signal
        — otherwise publishing an article would never enqueue a job.

        We inspect blinker's receiver registry rather than firing the
        signal: firing it would also invoke ``wire/receivers.py`` and
        ``events/event_receiver.py``, which expect richer payloads,
        and disconnecting them temporarily is fragile (test ordering
        becomes load-bearing).
        """
        # blinker stores either a strong ref or a weakref to each
        # connected callable; resolving both forms gives us the
        # underlying function objects.
        connected = []
        for r in article_published.receivers.values():
            target = r() if callable(r) and not hasattr(r, "__func__") else r
            if target is not None:
                connected.append(target)

        names = {getattr(fn, "__name__", "") for fn in connected}
        assert "_reindex_article" in names, (
            f"search receiver not connected to article_published; "
            f"connected receivers: {names}"
        )
