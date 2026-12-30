#!/bin/sh
set -e

# Wait for Postgres when DATABASE_URL points at postgres.
# Migrate / gunicorn / celery commands are owned by docker-compose `command:`.
case "${DATABASE_URL:-}" in
  postgres*://*)
    echo "Waiting for Postgres..."
    DB_HOST=$(python - <<'PY'
import os
from urllib.parse import urlparse
u = urlparse(os.environ.get("DATABASE_URL", ""))
print(u.hostname or "db")
PY
)
    DB_PORT=$(python - <<'PY'
import os
from urllib.parse import urlparse
u = urlparse(os.environ.get("DATABASE_URL", ""))
print(u.port or 5432)
PY
)
    DB_USER=$(python - <<'PY'
import os
from urllib.parse import urlparse
u = urlparse(os.environ.get("DATABASE_URL", ""))
print(u.username or "telemed")
PY
)
    i=0
    until pg_isready -h "$DB_HOST" -p "$DB_PORT" -U "$DB_USER" >/dev/null 2>&1; do
      i=$((i + 1))
      if [ "$i" -gt 60 ]; then
        echo "Postgres not ready after 60s" >&2
        exit 1
      fi
      sleep 1
    done
    echo "Postgres is ready."
    ;;
esac

# Apply pending migrations before starting the backend (set RUN_MIGRATIONS=0 to skip).
if [ "${RUN_MIGRATIONS:-1}" != "0" ]; then
  echo "Applying database migrations..."
  python manage.py migrate --noinput
fi

exec "$@"
