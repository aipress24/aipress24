# Copyright (c) 2026, Abilian SAS & TCA
#
# SPDX-License-Identifier: AGPL-3.0-only

"""`absolute_url_for` builds every link that leaves the site in a mail
or a bell notification from the WIP rooms."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from app.modules.wip.services.pr_notifications import absolute_url_for

if TYPE_CHECKING:
    from flask import Flask


def _url(app: Flask, server_name: str | None, monkeypatch) -> str:
    monkeypatch.setitem(app.config, "SERVER_NAME", server_name)
    with app.test_request_context():
        return absolute_url_for("wip.media_opportunity", id=42)


def test_falls_back_to_the_site_domain(app: Flask, monkeypatch) -> None:
    assert _url(app, None, monkeypatch) == (
        "https://aipress24.com/wip/opportunities/42"
    )


@pytest.mark.parametrize("server_name", ["", None])
def test_never_names_a_missing_host(app: Flask, monkeypatch, server_name) -> None:
    url = _url(app, server_name, monkeypatch)

    assert "None" not in url
    assert ":///" not in url


def test_loopback_gets_http(app: Flask, monkeypatch) -> None:
    assert _url(app, "127.0.0.1:5000", monkeypatch) == (
        "http://127.0.0.1:5000/wip/opportunities/42"
    )


def test_public_domain_gets_https(app: Flask, monkeypatch) -> None:
    assert _url(app, "staging.aipress24.com", monkeypatch) == (
        "https://staging.aipress24.com/wip/opportunities/42"
    )
