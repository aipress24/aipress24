# Copyright (c) 2021-2026, Abilian SAS & TCA
#
# SPDX-License-Identifier: AGPL-3.0-only

"""Shared fixtures for the pre-launch e2e suite.

Reads test credentials from the project CSV and exposes :

- `base_url`         the target host (from `--base-url`).
- `profiles`         every CSV row as a dict.
- `profile(section)` first known-good profile for a given community.
- `login(page, p)`   helper that logs `page` in as profile `p`.

Markers :

- `slow` — tests that take more than a few seconds, e.g. the
  169-profile smoke. Run with `-m "not slow"` to skip.

Parametrized fixtures :

- `profile_smoke` — every CSV profile (one per row), used by the
  smoke suite. Generated via `pytest_generate_tests` so the CSV is
  read once at collection time.
"""

from __future__ import annotations

import csv
import os
import re
from collections.abc import Callable
from pathlib import Path

import pytest
from playwright.sync_api import Page, Response, expect

ROOT = Path(__file__).resolve().parents[2]
CSV_PATH = ROOT / "local-notes" / "00-ListeDesProfilsDeTests-7.2.csv"
CATEGORY_RE = re.compile(
    r"^(Journalistes|PR Agency|Academics|Transformers|Leaders & Experts)"
)

# Accounts whose stored credentials don't match the CSV — we don't
# want to remove them from the smoke (it's how we'd notice a fix),
# but they're skipped from any test that needs a working login.
KNOWN_BROKEN: frozenset[str] = frozenset(
    {
        "erick+AichaBenMahfoud@agencetca.info",
        "eliane+HermineDeLaRoya3@agencetca.info",
        "eliane+FrancineParaquelo@agencetca.info",
    }
)

# Mailbox addresses (bare local-part, no `+suffix`) that hold the
# ADMIN role in the local dev DB. The CSV uses `+TestName` aliases
# (e.g. `eliane+ElianeKan@…`) that all route to the same mailbox /
# same human; we match at the mailbox level via `_mailbox()` so every
# alias of an admin gets filtered out of `non_admin_profile`. Without
# this, a non-admin authorization test would pick an aliased admin
# account and the gate would (correctly) let it through, masking the
# real signal.
KNOWN_ADMIN_MAILBOXES: frozenset[str] = frozenset(
    {
        "erick@agencetca.info",
        "eliane@agencetca.info",
    }
)


def _mailbox(email: str) -> str:
    """Normalise an email to its mailbox form by stripping a `+suffix`
    from the local-part. `alice+test@x.com` → `alice@x.com`."""
    local, sep, domain = email.partition("@")
    if not sep:
        return email
    base = local.split("+", 1)[0]
    return f"{base}@{domain}"


# CSV section name → community label used in tests.
SECTION_TO_COMMUNITY = {
    "Journalistes": "PRESS_MEDIA",
    "PR Agency": "PRESS_RELATIONS",
    "Leaders & Experts": "EXPERT",
    "Transformers": "TRANSFORMER",
    "Academics": "ACADEMIC",
}


def _load_profiles_from_csv() -> list[dict]:
    """Parse the test-profiles CSV. Module-level so both the
    `profiles` fixture and `pytest_generate_tests` can call it
    (fixtures aren't usable from generation hooks)."""
    rows: list[dict] = []
    section = "?"
    # CI has no CSV: the tests that need an account skip there.
    if not CSV_PATH.exists():
        return rows
    with CSV_PATH.open(encoding="utf-8") as f:
        for row in csv.reader(f):
            if not row:
                continue
            first = row[0].strip()
            m = CATEGORY_RE.match(first)
            if m:
                section = m.group(1)
                continue
            if first == "Prénom" or len(row) < 6:
                continue
            prenom, nom, fonction, org, mail = (c.strip() for c in row[:5])
            pw = row[5]  # raw — leading space matters for Aïcha
            if not mail or "@" not in mail:
                continue
            rows.append(
                {
                    "section": section,
                    "community": SECTION_TO_COMMUNITY.get(section, "?"),
                    "name": f"{prenom} {nom}",
                    "fonction": fonction,
                    "org": org,
                    "email": mail,
                    "password": pw,
                }
            )
    return rows


def pytest_configure(config):
    """Register custom markers."""
    config.addinivalue_line(
        "markers",
        "slow: long-running tests (e.g. 169-profile smoke). Skip with `-m 'not slow'`.",
    )
    config.addinivalue_line(
        "markers",
        "mutates_db: tests that write to the database — auto-skipped "
        "against the prod target.",
    )
    config.addinivalue_line(
        "markers",
        "parallel_unsafe: tests that contend on shared seed-user "
        "state (password, pending email change, in-flight Stripe "
        "subscription, …) and must run sequentially. With "
        "pytest-xdist : `pytest -n auto -m 'not parallel_unsafe'` "
        "for the parallel pass, then `pytest -m parallel_unsafe` "
        "for the serial pass. Until a multi-tenant fixture pool "
        "(Sprint 7 phase B) lands.",
    )


def pytest_generate_tests(metafunc):
    """Inject parametrized fixtures :

    - `profile_smoke` : one parametrize entry per CSV row, used by
      `test_all_profiles_smoke.py`. Loads the CSV once at collection
      time, so the parametrize ids include every test account.
    """
    if "profile_smoke" in metafunc.fixturenames:
        rows = _load_profiles_from_csv()
        metafunc.parametrize(
            "profile_smoke",
            rows,
            ids=[r["email"] for r in rows],
        )


#: Where the suite points when nothing says otherwise: the `make run`
#: dev server, which the Makefile already treats as the usual target.
DEFAULT_BASE_URL = "http://127.0.0.1:5000"


@pytest.fixture(scope="session")
def base_url(request) -> str:
    """The target host: `--base-url`, else `E2E_BASE_URL`, else the dev server.

    This overrides pytest-base-url's own fixture, whose default is empty.
    An empty value turns every `page.goto(f"{base_url}/…")` into a relative
    URL that Playwright rejects with "Cannot navigate to invalid URL",
    naming neither the missing flag nor the cause — so the suite is
    unusable without a flag nobody remembers. `run_e2e.py` boots a
    throwaway server on its own port and passes `--base-url`, which wins.
    """
    return (
        request.config.getoption("base_url", default=None)
        or os.environ.get("E2E_BASE_URL")
        or DEFAULT_BASE_URL
    )


@pytest.fixture(scope="session")
def profiles() -> list[dict]:
    rows = _load_profiles_from_csv()
    if not rows:
        pytest.skip(f"no test accounts: {CSV_PATH.name} is missing or empty")
    return rows


#: Servi par le blueprint KYC. Le gabarit ne le lie pas : la feuille
#: passe par le paquet Vite, et l'autouse `_abort_vite_dev_assets`
#: coupe le serveur Vite — sous Playwright, ces règles sont donc
#: toujours absentes.
_CHOICES_CSS_URL = "/kyc/static/css/choices.css"


@pytest.fixture
def ensure_choices_css(page: Page) -> Callable[[], None]:
    """Guarantee the Choices.js stylesheet is applied to the current page.

    Call it **after** navigating. Two tests assert a CSS contract on
    `.choices` — `wip/test_dropdown_zindex.py` (#0136/#0146) and
    `regressions/test_bugs_0133_0172.py` (#0133) — and neither could
    see the rules they check: the stylesheet reaches the browser
    through Vite, which `_abort_vite_dev_assets` blocks. They reported
    a CSS regression that never happened.

    Injecting the blueprint-served copy is not enough on its own :
    appending a `<link>` starts an *async* fetch, so a probe on the
    next line still reads an unstyled DOM. Hence the `await`. A
    moved or renamed stylesheet rejects, and fails the test for the
    real reason instead of the misleading one.
    """

    def _ensure() -> None:
        page.evaluate(
            """async (href) => {
              const loaded = Array.from(document.styleSheets).some(s => {
                if ((s.href || "").includes("choices.css")) return true;
                try {
                  return Array.from(s.cssRules || []).some(
                    r => (r.selectorText || "").includes(".choices")
                  );
                } catch (e) {
                  return false;  // feuille cross-origin
                }
              });
              if (loaded) return;
              const link = document.createElement("link");
              link.rel = "stylesheet";
              link.href = href;
              const applied = new Promise((resolve, reject) => {
                link.onload = resolve;
                link.onerror = () => reject(new Error(`cannot load ${href}`));
              });
              document.head.appendChild(link);
              await applied;
            }""",
            _CHOICES_CSS_URL,
        )

    return _ensure


#: Champs `SelectField` obligatoires qu'un formulaire d'annonce a
#: gagnés après coup. La valeur est lue dans la page rendue : c'est
#: l'ontologie qui la peuple qui bouge, pas la liste des champs.
_LATE_REQUIRED_SELECTS: dict[str, tuple[str, ...]] = {
    # Ajouté le 2026-07-24 (ontologie `type_job_statut`). Les payloads
    # écrits à la main dans `biz/` et `cross_modules/` ne l'ont jamais
    # porté : depuis, `form.validate()` échoue et `jobs/new` se
    # re-rend au lieu de rediriger.
    "jobs": ("statut",),
}


@pytest.fixture
def offer_required_selects(page: Page) -> Callable[[str], dict[str, str]]:
    """First non-empty option of each late-added required select.

    Raises `pytest.skip` when the select has no option to pick : the
    ontology behind it is not loaded in this database, so the form
    cannot be submitted by a human either. Saying that is far more
    useful than the « expected a redirect » the caller would report.
    """

    def _values(resource: str) -> dict[str, str]:
        values = {}
        for name in _LATE_REQUIRED_SELECTS.get(resource, ()):
            value = page.eval_on_selector(
                f'select[name="{name}"]',
                "el => Array.from(el.options).map(o => o.value).find(v => v) || ''",
            )
            if not value:
                pytest.skip(
                    f"`{name}` on /biz/{resource}/new has no selectable option — "
                    f"its ontology is not loaded in this database, so the form "
                    f"cannot validate. Run `flask data upgrade-ontologies`."
                )
            values[name] = value
        return values

    return _values


@pytest.fixture
def scrape_form_values(page: Page) -> Callable[[], dict[str, str]]:
    """Every named <input>/<textarea>/<select> value on the rendered form.

    The WIP CRUD handlers rebuild the model with `populate_obj`, which
    writes `None` over any key the formdata omits — so a partial POST
    either 500s on a NOT NULL column or, worse, fails validation on a
    field the test never heard of. The browser returns the whole form ;
    a test that hand-writes a payload rots the day a field is added,
    which is how #0319's fixture and the eventroom tests both broke.

    Skips file and submit inputs. `RichSelectField` populates its real
    `<select>` through Choices.js after `domcontentloaded`, so when the
    element is still empty we read the Alpine `value:` slot instead.
    """

    def _scrape() -> dict[str, str]:
        return page.evaluate(
            """() => {
                    const out = {};
                    const skip_types = new Set(['file', 'submit', 'button']);
                    // <input> + <textarea>
                    for (const el of document.querySelectorAll(
                        'input[name], textarea[name]'
                    )) {
                        const name = el.getAttribute('name');
                        if (!name) continue;
                        if (skip_types.has(el.type)) continue;
                        if (el.type === 'checkbox' || el.type === 'radio') {
                            if (el.checked) out[name] = el.value || 'on';
                            continue;
                        }
                        out[name] = el.value || '';
                    }
                    // <select>
                    for (const sel of document.querySelectorAll('select[name]')) {
                        const name = sel.getAttribute('name');
                        if (!name) continue;
                        if (sel.value && sel.value !== '') {
                            out[name] = sel.value;
                            continue;
                        }
                        // Fall back to the Alpine `value:` slot when Choices.js
                        // hasn't populated the real <select> yet.
                        const wrapper = sel.closest('[x-data]');
                        if (wrapper) {
                            const xd = wrapper.getAttribute('x-data') || '';
                            const m = xd.match(/value:\\s*'([^']*)'/);
                            if (m) {
                                out[name] = m[1] === 'None' ? '' : m[1];
                                continue;
                            }
                        }
                        out[name] = '';
                    }
                    return out;
                }"""
        )

    return _scrape


@pytest.fixture
def first_rich_select_option(page: Page) -> Callable[[str], str]:
    """First non-empty option offered by a `RichSelectField`.

    The widget renders an empty `<select>` plus a wrapper
    `<div x-data="{ ..., options: [['v','l'], ...] }">` that Choices.js
    fills after `domcontentloaded`. Reading `select.options` races that
    init, so the pair is pulled straight out of the `x-data` literal.

    `scrape_form_values` cannot supply these : on a *new* form there is
    no selected value to scrape, and the field is required. A caller
    building a create payload has to pick one.
    """

    def _first(select_name: str) -> str:
        return page.evaluate(
            """(name) => {
                    const sel = document.querySelector(`select[name="${name}"]`);
                    if (!sel) return '';
                    const wrapper = sel.closest('[x-data]');
                    if (!wrapper) return '';
                    const xdata = wrapper.getAttribute('x-data') || '';
                    // Find the first ['<value>', '<label>'] pair in the
                    // options literal. Skips empty placeholders.
                    const rx = /\\[\\s*'([^']*)'\\s*,\\s*'[^']*'\\s*\\]/g;
                    let m;
                    while ((m = rx.exec(xdata)) !== null) {
                        if (m[1] && m[1].trim() !== '') return m[1];
                    }
                    return '';
                }""",
            select_name,
        )

    return _first


#: Champs obligatoires du formulaire d'événement qu'un scrape ne peut
#: pas remplir : `RichSelectField` rend un `<select>` vide que
#: Choices.js peuple, et il n'y a rien à recopier sur un formulaire
#: neuf. La valeur est prise dans l'ontologie affichée, jamais écrite
#: en dur.
_EVENT_RICH_SELECTS = ("sector", "event_type")


@pytest.fixture
def event_create_payload(
    scrape_form_values, first_rich_select_option
) -> Callable[..., dict[str, str]]:
    """The whole rendered event form, ready to POST, with `overrides`.

    Call it on `/wip/events/new`. Three groups of fields come from
    three places, and all three are needed for `form.validate()` to
    pass :

    - what the form already holds — `mode` (MOD-01) and `pricing`
      (PRX-01), required since August 2026, carry their defaults ;
    - the required `RichSelectField`s, which a scrape reads as empty ;
    - `contenu`, a rich-text field with no value on a new form.

    Callers override the rest. Hand-writing the payload instead is
    what rotted the eventroom tests and #0319's fixture alike.
    """

    def _payload(**overrides: str) -> dict[str, str]:
        payload = scrape_form_values()
        payload["_action"] = "save"
        for name in _EVENT_RICH_SELECTS:
            if not payload.get(name):
                payload[name] = first_rich_select_option(name)
        if not payload.get("contenu"):
            payload["contenu"] = "<p>Contenu e2e</p>"
        payload.update(overrides)
        return payload

    return _payload


@pytest.fixture
def pin_manageable_bw(page: Page, base_url: str, authed_post) -> Callable[[], bool]:
    """Pin an ACTIVE Business Wall the logged-in user can manage.

    Returns False when the account owns none — callers skip on that,
    rather than reporting a permissions regression.

    Three files used to hardcode the same UUID, « discovered via direct
    DB ». That row was later put through the suspension flow
    (`bw_cancellation.suspend`), which flips the status to SUSPENDED,
    clears `Organisation.bw_id` and every user's `selected_bw_id`.
    `select_bw_post` accepts an ACTIVE BW only, so all three began
    landing on `/BW/not-authorized` — and their helper could not tell,
    because it checked `status < 400` and a redirect to not-authorized
    is a 200.

    Asking `/BW/select-bw` which BWs the user may actually manage keeps
    no UUID in the suite, and survives the next reseed.
    """

    def _pin() -> bool:
        page.goto(f"{base_url}/BW/select-bw", wait_until="domcontentloaded")
        # Exactly one active BW : `select_bw` pins it and redirects.
        if "/BW/dashboard" in page.url:
            return True
        # Several : a picker, one POST form per BW. None : the route
        # bounced to /BW/ and there is no form to find.
        actions = page.eval_on_selector_all(
            'form[action*="/BW/select-bw/"]',
            "els => els.map(e => e.getAttribute('action'))",
        )
        for action in actions:
            url = action if action.startswith("http") else f"{base_url}{action}"
            resp = authed_post(url, {})
            if resp["status"] < 400 and "not-authorized" not in resp["url"]:
                return True
        return False

    return _pin


@pytest.fixture
def authed_post(page: Page) -> Callable[[str, dict[str, str]], dict]:
    """Returns ``post(url, form)`` that POSTs ``form`` (as
    application/x-www-form-urlencoded) to ``url`` from inside the
    page's JS context, so its session cookies travel with the
    request.

    ``page.request.post`` looks tempting but is a footgun : it runs
    in a *separate* cookie jar (authenticated endpoints redirect to
    /auth/login → status 200 with the login form, AND its response
    cookies overwrite the real session in the BrowserContext,
    logging the user out for the rest of the test). Use this
    fixture instead.

    Returns ``{"status": int, "url": str, "len": int,
    "redirected": bool}``.

    ``redirected`` is the only reliable "the POST was accepted" signal
    for the WIP CRUD handlers : they redirect to the index on success
    and **re-render the form at the same URL** on a validation error.
    Comparing ``url`` cannot tell those apart when the POST target is
    already the index URL.
    """
    js = """async (args) => {
        const body = new URLSearchParams(args.form).toString();
        const r = await fetch(args.url, {
            method: 'POST',
            credentials: 'same-origin',
            headers: {
                'Content-Type': 'application/x-www-form-urlencoded',
            },
            body: body,
        });
        const text = await r.text();
        return {status: r.status, url: r.url, len: text.length,
                redirected: r.redirected};
    }"""

    def _post(url: str, form: dict[str, str]) -> dict:
        return page.evaluate(js, {"url": url, "form": form})

    return _post


def _worker_id() -> str:
    """Return the pytest-xdist worker id (``gw0``, ``gw1``, ...) or
    ``"default"`` for sequential runs.

    The buffer in ``app.flask.mail_debug`` is keyed on this so
    parallel workers don't cross-pollute. The same id rides on
    every page request via the ``X-Mail-Worker`` header (set on the
    BrowserContext via ``context_args``)."""
    return os.environ.get("PYTEST_XDIST_WORKER", "") or "default"


class MailOutbox:
    """Helper for the ``mail_outbox`` fixture. Wraps the
    ``/debug/mail/*`` HTTP surface.

    The endpoints are gated only on debug mode (no login required),
    so we can use ``page.request`` here — its quirky separate cookie
    jar that bites authenticated routes elsewhere is irrelevant for
    /debug/mail.

    Per-worker isolation : each request carries the ``X-Mail-Worker``
    header so the server's ``EmailBackend`` and the
    ``/debug/mail/{messages,reset}`` endpoints route to a per-worker
    bucket. Required for ``pytest-xdist -n auto`` parallel runs."""

    def __init__(self, page: Page, base_url: str) -> None:
        self._page = page
        self._base = base_url
        self._headers = {
            "Accept": "application/json",
            "X-Mail-Worker": _worker_id(),
        }

    def reset(self) -> None:
        """Clear the captured-mail buffer for this worker."""
        self._page.request.post(
            f"{self._base}/debug/mail/reset",
            headers=self._headers,
        )

    def messages(self) -> list[dict]:
        """Return the current list of captured messages for this
        worker."""
        resp = self._page.request.get(
            f"{self._base}/debug/mail/messages",
            headers={"X-Mail-Worker": _worker_id()},
        )
        return resp.json()

    def __len__(self) -> int:
        return len(self.messages())


@pytest.fixture
def mail_outbox(page: Page, base_url: str) -> MailOutbox:
    """Per-test mail capture. Resets the in-process buffer before
    the test runs ; tests assert on ``mail_outbox.messages()``.

    Requires the dev server to have ``MailDebug`` mounted (which it
    does whenever ``app.debug`` is on — see
    ``app.flask.main.register_mail_debug``)."""
    box = MailOutbox(page, base_url)
    box.reset()
    return box


@pytest.fixture
def authed_get(page: Page) -> Callable[[str], dict]:
    """Returns ``get(url)`` — same cookie-aware behaviour as
    `authed_post` but for GET. Useful when the route returns a file
    download (``page.goto`` would error with « Download is starting »
    in headed mode)."""
    js = """async (url) => {
        const r = await fetch(url, {credentials: 'same-origin'});
        const text = await r.text();
        return {status: r.status, url: r.url, len: text.length};
    }"""

    def _get(url: str) -> dict:
        return page.evaluate(js, url)

    return _get


@pytest.fixture(scope="session")
def tiny_jpeg_bytes() -> bytes:
    """A 4×4 red JPEG, generated once per session via PIL.

    Used as upload payload by tests that drive image-upload routes
    (BW configure-content / configure-gallery, KYC logo upload, etc.).
    Tiny enough to keep request bodies small ; valid enough that
    the server-side `extract_image_from_request` round-trip + S3
    save succeeds."""
    import io

    from PIL import Image

    img = Image.new("RGB", (4, 4), color=(255, 0, 0))
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=80)
    return buf.getvalue()


@pytest.fixture(scope="session")
def tiny_jpeg_data_url(tiny_jpeg_bytes: bytes) -> str:
    """Base64 data-URL form of `tiny_jpeg_bytes`.

    Routes that mount cropper.js widgets accept the cropped image as
    `request.form.get(<name>)` with content `data:image/jpeg;base64,…`
    — see `app.lib.image_utils.extract_image_from_request`. Sending a
    data-URL avoids juggling multipart in `fetch` and works through
    `authed_post` directly."""
    import base64

    return f"data:image/jpeg;base64,{base64.b64encode(tiny_jpeg_bytes).decode('ascii')}"


@pytest.fixture(scope="session")
def known_broken() -> frozenset[str]:
    """Emails whose stored credentials don't match the CSV. Tests
    that need a working login should skip these."""
    return KNOWN_BROKEN


@pytest.fixture(scope="session")
def profile(profiles) -> Callable[[str], dict]:
    """Return a function `(community) -> profile dict` picking the first
    non-broken account in that community."""

    def _pick(community: str) -> dict:
        candidates = [p for p in profiles if p["community"] == community]
        good = [p for p in candidates if p["email"] not in KNOWN_BROKEN]
        if not good:
            raise RuntimeError(f"no usable profile for {community}")
        return good[0]

    return _pick


@pytest.fixture(scope="session")
def non_admin_profile(profiles) -> Callable[[str], dict]:
    """Like `profile()` but also skips accounts that hold ADMIN.
    Use for authorization-negative tests where admin grants would
    bypass the gate under test."""

    def _pick(community: str) -> dict:
        candidates = [p for p in profiles if p["community"] == community]
        good = [
            p
            for p in candidates
            if p["email"] not in KNOWN_BROKEN
            and _mailbox(p["email"]) not in KNOWN_ADMIN_MAILBOXES
        ]
        if not good:
            # Configuration gap (test data has no non-admin in this
            # community), not an authorization defect — skip rather
            # than fail so the matrix stays meaningful for the other
            # communities and CI dashboards don't show a false red.
            pytest.skip(f"no non-admin profile available for {community}")
        return good[0]

    return _pick


@pytest.fixture(scope="session")
def admin_profile(profiles) -> Callable[[], dict]:
    """Return one of the `KNOWN_ADMIN_MAILBOXES` accounts (project
    owners holding ADMIN locally). Used by admin-positive coverage
    tests."""

    def _pick() -> dict:
        good = [
            p
            for p in profiles
            if _mailbox(p["email"]) in KNOWN_ADMIN_MAILBOXES
            and p["email"] not in KNOWN_BROKEN
        ]
        if not good:
            raise RuntimeError(
                "no usable admin profile — KNOWN_ADMIN_MAILBOXES not present in CSV"
            )
        return good[0]

    return _pick


@pytest.fixture(autouse=True)
def _bump_navigation_timeout(page: Page) -> None:
    """Don't block on third-party assets (Stripe, Sentry, fonts).

    `wait_until="load"` (the Playwright default) waits for every
    sub-resource ; under `--headed` mode and slow CDN cache misses
    that easily blows past 30 s. We default to `domcontentloaded`
    everywhere so the navigation completes as soon as the HTML is
    parsed.
    """
    page.set_default_navigation_timeout(45_000)
    page.set_default_timeout(15_000)


@pytest.fixture(autouse=True)
def _abort_vite_dev_assets(page: Page) -> None:
    """Block ``http://localhost:3000`` (the Vite dev server) at the
    Playwright network layer.

    The app templates emit ``<script src="http://localhost:3000/
    @vite/client">`` and ``<script src="http://localhost:3000/main.js">``
    in dev mode. Vite serves a recursive ES-module graph (each
    `import` is a separate HTTP request, plus an HMR websocket per
    page). After 20+ Playwright contexts in a single run, Firefox's
    resource scheduler ends up serializing scripts behind older
    HMR sockets, blocking ``domcontentloaded`` indefinitely on heavy
    pages — verified by direct curl returning the same HTML in
    130 ms while the browser hangs past 180 s.

    Aborting these requests fail-fast lets DCL fire as soon as the
    HTML is parsed. Still worth doing now that chromium is the default
    browser: the harness starts no Vite dev server, so those requests
    have nothing to answer them either way. Tests don't need hot-module-reload ; they only
    need the rendered DOM, the inline ``<style>`` block, and the
    non-Vite scripts (htmx, alpine, choices.js, tom-select) which
    are already inlined or served by the Flask blueprint.
    """
    page.route("**://localhost:3000/**", lambda route: route.abort())


_LOGIN_URL_RE = re.compile(r".*/auth/login.*")


def _try_submit_login(page: Page, base_url: str, p: dict) -> bool:
    """Single login attempt. Returns True iff URL leaves /auth/login.

    If we land off /auth/login on the first goto, an earlier session
    is still active (it redirected to the dashboard) — bounce through
    /auth/logout, drop cookies, and retry the goto. Keeps the fixture
    usable in tests that switch users mid-flow (e.g. profile
    scanning in test_deep_navigation).

    Click + assert use 30 s (vs the 15 s page default) because the
    dev server occasionally takes >15 s on the post-login landing
    (Wire wall query for users with a lot of activity).
    """
    page.goto(f"{base_url}/auth/login", wait_until="domcontentloaded")
    if "/auth/login" not in page.url:
        try:
            page.goto(f"{base_url}/auth/logout", wait_until="domcontentloaded")
        except Exception:
            pass
        page.context.clear_cookies()
        page.goto(f"{base_url}/auth/login", wait_until="domcontentloaded")
    page.fill('input[name="email"]', p["email"])
    page.fill('input[name="password"]', p["password"])
    page.click('button[type="submit"], input[type="submit"]', timeout=30_000)
    try:
        expect(page).not_to_have_url(_LOGIN_URL_RE, timeout=30_000)
    except AssertionError:
        return False
    return True


@pytest.fixture
def login(page: Page, base_url: str) -> Callable[[dict], None]:
    """Returns a function `login(profile)` that authenticates `page`.

    Retries once on failure : observed flake rate ~0.4 % from
    sporadic JS interception on the form submit (URL stays at
    ``/auth/login#`` with no navigation). A genuine bad credential
    fails twice, so retry doesn't mask real bugs.
    """

    def _login(p: dict) -> None:
        if _try_submit_login(page, base_url, p):
            return
        # One retry — wait briefly for any in-flight JS to settle.
        page.wait_for_timeout(500)
        if not _try_submit_login(page, base_url, p):
            msg = f"login failed twice for {p['email']} (URL still {page.url})"
            raise AssertionError(msg)

    return _login


#: Stamped by `handle_forbidden_error` on the redirect it serves.
_DENIED_HEADER = "x-access-denied"

#: Still the shape for `/api/`, and for anything that aborts before the
#: error handler runs.
FORBIDDEN_STATUSES = {401, 403}


def was_denied_response(response: Response) -> bool:
    """True when the app refused the page, however it said so.

    A `Forbidden` raised by a UI page does not reach the browser as 403 :
    `app/flask/hooks.py::handle_forbidden_error` flashes it and redirects
    to `/`, which lands on the wall. So `response.status < 400` holds for
    a refusal, and any assertion on the page's content then fails as if
    the feature had regressed. The marker header sits on the 302, not on
    the page we finally land on, so walk back up the redirect chain.
    """
    if response.status in FORBIDDEN_STATUSES:
        return True
    request = response.request
    while request is not None:
        hop = request.response()
        if hop is not None and hop.headers.get(_DENIED_HEADER) == "true":
            return True
        request = request.redirected_from
    return False


@pytest.fixture
def was_denied() -> Callable[[Response], bool]:
    """`was_denied(response)` — see `was_denied_response`."""
    return was_denied_response


@pytest.fixture(autouse=True)
def _block_db_writes_on_prod(request, base_url):
    """Skip tests marked `mutates_db` when pointed at production."""
    if "mutates_db" not in request.keywords:
        return
    if "aipress24.com" in (base_url or ""):
        pytest.skip("mutates_db test skipped on production target")


@pytest.fixture(scope="session", autouse=True)
def _profiles_loaded_on_target(base_url, browser):
    """Skip the whole suite when the target DB doesn't know the test
    profiles.

    Background : `local-notes/cards/attachments/00-…` lists prod-seeded
    accounts. A fresh dev DB or a randomly-faked DB will not have
    them, so every login would fail with the same opaque assertion.

    The probe drives a real browser (Playwright) rather than httpx so
    its success condition matches what individual tests will see.
    Earlier httpx attempts failed where Playwright succeeded — likely
    a Flask-Security CSRF / cookie subtlety we don't need to debug
    when we can just use the same engine the real tests use.

    It reuses pytest-playwright's session `browser` fixture : opening a
    second `sync_playwright()` here raises "Sync API inside the asyncio
    loop" (the plugin's greenlet loop is already running), which used to
    get swallowed as a bogus "Cannot reach" skip for the entire suite.
    """
    # Not the `profiles` fixture: without accounts it skips, and this
    # autouse fixture would take every test down with it.
    profiles = _load_profiles_from_csv()
    probe = next((p for p in profiles if p["email"] not in KNOWN_BROKEN), None)
    if probe is None:
        return
    page = browser.new_page()
    try:
        page.set_default_timeout(15_000)
        try:
            page.goto(f"{base_url}/auth/login", wait_until="domcontentloaded")
        except Exception as e:
            pytest.skip(
                f"Cannot reach {base_url} : {e}\n"
                "This suite drives a running app. Either `make test-e2e`, "
                "which boots its own server and needs nothing up, or start "
                "one with `make run` and point at it. A hand-started server "
                "also needs FLASK_UNSECURE=1 FLASK_ACCEPT_ANY_PASSWORD=1 to "
                "accept the CSV passwords, which `make test-e2e` sets itself."
            )
        page.fill('input[name="email"]', probe["email"])
        page.fill('input[name="password"]', probe["password"])
        page.click('button[type="submit"], input[type="submit"]')
        page.wait_for_load_state("domcontentloaded")
        if "/auth/login" in page.url:
            pytest.skip(
                f"Login failed for first CSV profile "
                f"{probe['email']} on {base_url}. Three ways out: point "
                "`--base-url` at a target where the CSV accounts exist "
                "(production); check your local DB has them with the "
                "original passwords (no recent --update with a different "
                "FLASK_SECURITY_PASSWORD_SALT); or boot the server with "
                "FLASK_UNSECURE=1 FLASK_ACCEPT_ANY_PASSWORD=1, which "
                "accepts any password for any account and exists for "
                "exactly this case."
            )
    finally:
        page.close()


@pytest.fixture(scope="session")
def context_args() -> dict:
    """Per-context options for the BrowserContext.

    Adds ``X-Mail-Worker`` to every HTTP request the page makes so
    the server-side mail buffer is namespaced per pytest-xdist
    worker (cf. `app/flask/mail_debug.py`). Without this, parallel
    workers would cross-pollute the shared in-process buffer."""
    return {
        "java_script_enabled": True,
        "ignore_https_errors": False,
        "extra_http_headers": {"X-Mail-Worker": _worker_id()},
    }


# `tests/conftest.py` wraps every test in an in-process app and a rolled-back
# database transaction. These tests drive a separate server instead, so its
# autouse fixtures are replaced here by fixtures that do nothing.


@pytest.fixture
def db_session() -> None:
    """The server under test has its own database."""


@pytest.fixture
def _restore_stripe_config() -> None:
    """No in-process app config to restore."""


@pytest.fixture
def _mail_arguments_go_through_json() -> None:
    """Mail goes out from the server under test."""
