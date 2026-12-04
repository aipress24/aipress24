# Tests

- `a_unit`, `b_integration`, `c_e2e`: the pytest suite, run by `make test` (SQLite) and `make test-postgres-docker`.
- `d_playwright`: the browser suite, run by `make test-e2e` or `make test-e2e-docker`. Plain `pytest tests` skips it (`norecursedirs`), as it needs a running server; see its README.
- `docker`: the containers for `make test-docker`.

## Warning

There are still potential issues with DB setup.

For this reason, tests in "c_e2e" must be run after "b_integration".
