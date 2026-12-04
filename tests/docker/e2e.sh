#!/bin/sh
# Entry point of the `e2e` service (see compose.yaml and README.md).
#
# The test accounts arrive on stdin, which works with a remote Docker
# context and keeps them out of the image; CI sends nothing.
# E2E_FRESH_DB means no dump was loaded: the schema is built from the
# models, with the taxonomies the KYC forms offer (from the versioned
# workbook). Otherwise the dump may lag behind the code, and is upgraded.
set -e

mkdir -p local-notes
cat > local-notes/00-ListeDesProfilsDeTests-7.2.csv

if [ -n "$E2E_FRESH_DB" ]; then
    flask db2 create
    flask db stamp head
    flask reload-taxonomies
else
    flask db upgrade
fi

exec python tests/d_playwright/run_e2e.py
