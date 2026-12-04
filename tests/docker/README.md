# Docker-based tests

Runs the pytest suite against PostgreSQL, and the Playwright suite (`tests/d_playwright`), with the database and the tests in containers. Both suites run from one image, `aipress24-tests`.

```bash
make test-docker            # both suites
make test-postgres-docker   # the pytest suite only
make test-e2e-docker        # the Playwright suite only
```

The code is copied into the image (not bind-mounted), so both suites also work with a remote Docker context.

Each run gets its own Compose project (`aipress24-tests-<pid>`), so concurrent runs on one Docker host don't share a database. A run interrupted before its `down` leaves its project behind: `docker compose ls -a` lists it, and `docker compose -p <name> down -v` removes it.

To run a subset of the tests:

```bash
docker compose -f tests/docker/compose.yaml run --rm --build tests-postgres pytest tests/b_integration
docker compose -f tests/docker/compose.yaml down -v
```

The database URL reaches pytest through `PYTEST_ADDOPTS`, so it applies to any `pytest` command run in the container.

On builds.sr.ht (`.builds/alpine.yml`), creating a Docker network hangs, so CI adds `compose.host-network.yaml`, which puts every container on the host network:

```bash
make test-docker DOCKER_TESTS_EXTRA="-f tests/docker/compose.host-network.yaml"
```

## The Playwright suite

```bash
make test-e2e-docker                      # whole suite
make test-e2e-docker MOD=wip E2E_ALL=1    # one module, writes included
```

The suite signs in with the accounts of `local-notes/00-ListeDesProfilsDeTests-7.2.csv`, which it does not create. The rule therefore dumps the dev database (`FLASK_SQLALCHEMY_DATABASE_URI`, or `E2E_SOURCE_DB`) into the container's PostgreSQL, then `e2e.sh` runs `flask db upgrade` on that copy and `tests/d_playwright/run_e2e.py`, which starts the app server and Chromium alongside it. `mutates_db` tests write to the copy, which `down -v` throws away.

In CI there is neither a dev database nor the CSV: `e2e.sh` builds an empty schema from the models, and the tests that need an account skip. What runs there is what needs no data: public pages, and the regression tests that read the code.

It needs `pg_dump` on the host. The CSV (`E2E_PROFILES_CSV`) reaches the container on stdin, so its passwords stay out of the image; the dump and the CSV go wherever the Docker context points.
