#!/usr/bin/env bash
# Production entrypoint (Render). Free instances have no pre-deploy hook or shell,
# so migrations, catalog refresh and admin bootstrap run on every boot — all idempotent.
set -euo pipefail

python manage.py migrate --noinput
python manage.py seed_real_data
python manage.py seed_stays
python manage.py seed_nepali_names
# Names added in the admin or by a new seed have no Devanagari form yet: say so in the log (add them in the admin or catalog/nepali_names.py).
python manage.py seed_nepali_names --check || echo "Some names have no Nepali form; Nepali replies will say them in English."
# Cold starts are frequent on the free plan: use one to settle payments whose browser-return never reached us.
python manage.py reconcile_payments --limit 30 || echo "Payment reconcile skipped."
if [[ -n "${OPENFGA_API_URL:-}" ]]; then
  python manage.py openfga_setup || echo "OpenFGA setup failed: staff and admin checks will be denied until it succeeds."
else
  echo "OPENFGA_API_URL is not set: every admin and staff check will be denied."
fi
if [[ -n "${ADMIN_IDENTIFIER:-}" ]]; then
  # Non-fatal: a new admin needs ADMIN_PASSWORD; without it this only promotes an existing account.
  python manage.py create_admin --identifier "$ADMIN_IDENTIFIER" ${ADMIN_PASSWORD:+--password "$ADMIN_PASSWORD"}     || echo "Admin bootstrap skipped (set ADMIN_PASSWORD to create $ADMIN_IDENTIFIER)."
fi

# ASGI, not WSGI: live-update streams (SSE) hold a connection open, which would exhaust threaded workers.
exec uvicorn swiftpass.asgi:application --host 0.0.0.0 --port "${PORT:-8000}" --workers 2 --proxy-headers --forwarded-allow-ips="*"
