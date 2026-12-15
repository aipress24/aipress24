"""Domain-signal receivers that keep the search index up to date.

We piggyback on the existing publish/unpublish/update signals for
articles, press releases, and events. Each receiver queues a Dramatiq job
once the current transaction commits; the job reads the mirror Post from
a fresh session and syncs its state to the index. The broker writes the
message on its own connection, so a job queued before the commit could
run first and read the rows as they were before the change.

The receivers are intentionally trivial — all the indexing logic lives
in ``jobs.reindex_from_source``. Publish, unpublish and update stay
separate *signals* because each has obvious semantics, but they feed one
receiver per source type: the three bodies were identical, and stacking
the ``connect`` decorators says so outright.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import sqlalchemy as sa
import sqlalchemy.event
import sqlalchemy.orm

from app.flask.extensions import db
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

from .jobs import reindex_from_source

if TYPE_CHECKING:
    from app.models.auth import User
    from app.models.organisation import Organisation
    from app.models.short_post import ShortPost
    from app.modules.biz.models import MarketplaceContent
    from app.modules.wip.models import Article, Communique
    from app.modules.wip.models.eventroom import Event


@article_published.connect
@article_unpublished.connect
@article_updated.connect
def _reindex_article(article: Article) -> None:
    _reindex_after_commit("article", article.id)


@communique_published.connect
@communique_unpublished.connect
@communique_updated.connect
def _reindex_press_release(communique: Communique) -> None:
    _reindex_after_commit("press_release", communique.id)


@event_published.connect
@event_unpublished.connect
@event_updated.connect
def _reindex_event(event: Event) -> None:
    _reindex_after_commit("event", event.id)


@wall_post_published.connect
@wall_post_deleted.connect
def _reindex_wall_post(post: ShortPost) -> None:
    _reindex_after_commit("wall_post", post.id)


@marketplace_published.connect
@marketplace_unpublished.connect
def _reindex_marketplace(offer: MarketplaceContent) -> None:
    _reindex_after_commit("marketplace", offer.id)


@user_activated.connect
@user_deactivated.connect
def _reindex_user(user: User) -> None:
    _reindex_after_commit("user", user.id)


@org_activated.connect
@org_deactivated.connect
def _reindex_organisation(org: Organisation) -> None:
    _reindex_after_commit("organisation", org.id)


def _reindex_after_commit(source_type: str, source_id: int) -> None:
    """Queue the reindex job once the session's changes are committed.

    Some views emit the signal after their commit: with nothing left to
    commit, the job is queued at once.
    """

    def send(*_args: object) -> None:
        reindex_from_source.send(source_type, source_id)

    session = db.session()
    if session.info.get(_FLUSHED) or session.new or session.dirty or session.deleted:
        sa.event.listen(session, "after_commit", send, once=True)
    else:
        send()


#: Set in `Session.info` while the session holds flushed, uncommitted writes.
_FLUSHED = "search:flushed"


@sa.event.listens_for(sa.orm.Session, "after_flush")
def _note_flush(session: sa.orm.Session, _context: object) -> None:
    session.info[_FLUSHED] = True


@sa.event.listens_for(sa.orm.Session, "after_commit")
@sa.event.listens_for(sa.orm.Session, "after_rollback")
def _forget_flush(session: sa.orm.Session) -> None:
    session.info.pop(_FLUSHED, None)
